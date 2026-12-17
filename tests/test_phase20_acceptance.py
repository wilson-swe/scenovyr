"""Phase 20 black-box acceptance. Run on the candidate with FFmpeg and ffprobe.

The same-revision force_clean oracle has zero decoded RGB/PCM tolerance (not
container byte equality). Independent source checks allow 8 RGB levels/channel
for lossy encoding, 1 ms for video timestamps, and 25 ms for audio endpoints
and pulse edges (AAC padding, lossy envelope and 10 ms observation bins).
"""

from fractions import Fraction
from itertools import groupby
import json
from pathlib import Path
import struct
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import wave
import zlib

from benchmarks.phase20 import fixtures as f


class FixtureTests(unittest.TestCase):
    def test_source_edits_and_fingerprints(self):
        self.assertGreaterEqual(len(f.EDITS), 10)
        self.assertEqual(len({case.label for case in f.EDITS}), len(f.EDITS))
        with tempfile.TemporaryDirectory() as tmp:
            author = f.Authoring(Path(tmp).resolve(strict=True))
            self.assertEqual({i for i in range(f.SHOT_COUNT) if 'grade-source' in author.dependencies(i)},
                             set(f.SHARED_SHOTS))
            self.assertEqual(len({author.dependencies(i)['grade-source'] for i in f.SHARED_SHOTS}), 1)
            for case in f.EDITS:
                with self.subTest(case=case.label):
                    colors = author.colors()
                    prior = [author.dependencies(i) for i in range(f.SHOT_COUNT)]
                    author.edit(case)
                    start, end = f.bounds(case.shot)
                    self.assertEqual([i for i, pair in enumerate(zip(colors, author.colors()), 1)
                                      if pair[0] != pair[1]], list(range(start, end + 1)))
                    self.assertEqual([i for i, before in enumerate(prior)
                                      if before != author.dependencies(i)],
                                     [case.shot] if case.field == 'palette' else [])

    def test_png_and_zero_origin_master(self):
        data = f.png(1, 48, 64)
        self.assertEqual(data, f.png(1, 48, 64))
        self.assertEqual(data[:8], b'\x89PNG\r\n\x1a\n')
        pos, chunks = 8, {}
        while pos < len(data):
            length, tag = struct.unpack_from('>I4s', data, pos)
            payload = data[pos + 8:pos + 8 + length]
            crc, = struct.unpack_from('>I', data, pos + 8 + length)
            self.assertEqual(crc, zlib.crc32(tag + payload))
            chunks[tag] = payload
            pos += length + 12
        self.assertEqual(list(chunks), [b'IHDR', b'IDAT', b'IEND'])
        self.assertEqual(struct.unpack('>IIBBBBB', chunks[b'IHDR']), (f.SIZE, f.SIZE, 8, 2, 0, 0, 0))
        self.assertEqual(zlib.decompress(chunks[b'IDAT']), (b'\0' + bytes((32, 48, 64)) * f.SIZE) * f.SIZE)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp).resolve(strict=True) / 'master.wav'
            f.write_master(path)
            first = path.read_bytes()
            f.write_master(path)
            self.assertEqual(path.read_bytes(), first)
            with wave.open(str(path), 'rb') as master:
                self.assertEqual((master.getnchannels(), master.getsampwidth(), master.getframerate()),
                                 (1, 2, f.SAMPLE_RATE))
                self.assertEqual(master.getnframes(), (f.FRAME_COUNT + 2) * f.SAMPLES_PER_FRAME)
                blocks = [master.readframes(f.SAMPLES_PER_FRAME) for _ in range(f.FRAME_COUNT + 2)]
            self.assertEqual([i for i, block in enumerate(blocks) if any(block)],
                             [*f.marker_frames(), f.FRAME_COUNT + 1])


class TemporaryRootTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve(strict=True)
        self.physical = root / 'physical'
        self.physical.mkdir()
        alias = root / 'alias'
        alias.symlink_to(self.physical, target_is_directory=True)
        self.enterContext(patch.object(tempfile, 'tempdir', str(alias)))

    def test_acceptance_uses_physical_temporary_root(self):
        case = SelectiveAcceptance()
        try:
            case.setUp()
            self.assertEqual(case.cache.parent.parent, self.physical)
        finally:
            case.doCleanups()
        self.assertEqual(list(self.physical.iterdir()), [])

    def test_benchmark_uses_physical_temporary_root(self):
        from benchmarks.phase20 import measure

        class StopBeforeRender(Exception):
            pass

        def check_audio_path(path, _frames_per_shot):
            self.assertEqual(path.parent.parent, self.physical)
            raise StopBeforeRender

        with patch.object(measure, 'write_audio', side_effect=check_audio_path):
            with self.assertRaises(StopBeforeRender):
                measure.run_pair(SimpleNamespace(frames_per_shot=1), None, 1, (), (), 'unused')
        self.assertEqual(list(self.physical.iterdir()), [])


def media_command(*args):
    run = subprocess.run(args, capture_output=True, timeout=30)
    if run.returncode:
        raise AssertionError(f'{args[0]} exited {run.returncode}: {run.stderr.decode(errors="replace")}')
    return run.stdout


class SelectiveAcceptance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Keep the fixture-only checks runnable before the candidate API exists.
        from production_engine import selective_render
        cls.api = selective_render

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve(strict=True)
        self.cache = self.root / 'cache'
        self.cache.mkdir()
        self.master = self.root / 'master.wav'
        f.write_master(self.master)
        self.author = f.Authoring(self.root)
        self.hits = ('hit',) * f.SHOT_COUNT
        self.renders = ('rendered',) * f.SHOT_COUNT

    def revision(self, unknown=None):
        # Inputs are opaque JSON-like authoring metadata; dependencies are canonical role -> SHA256 hex.
        return [self.api.Shot(*f.bounds(i), inputs={'style': self.author.styles[i]},
                              dependencies=None if i == unknown else self.author.dependencies(i))
                for i in range(f.SHOT_COUNT)]

    def runner(self, name, shots, calls, *, force_clean=False, fault=None):
        def render_shot(shot, frame_dir):
            folder = Path(frame_dir)
            self.assertEqual(list(folder.iterdir()), [], 'callback directory must be empty')
            index = (shot.start_frame - 1) // f.FRAMES_PER_SHOT
            calls.append((shot.start_frame, shot.end_frame))
            palette = self.author.palette(index)  # Read asset content, never its declared digest.
            for frame in range(shot.start_frame, shot.end_frame + 1):
                (folder / f'{frame:06d}.png').write_bytes(f.png(frame, shot.inputs['style'], palette))
            if fault == 'callback':
                raise RuntimeError('QA callback failure after writing frames')
            if fault == 'assembly-input':
                (folder / f'{shot.end_frame:06d}.png').write_bytes(b'QA undecodable PNG')

        return self.api.render_sequence(shots, fps=f.FPS, renderer_id='phase20-qa-rgb-v1',
                                        render_shot=render_shot, output=self.root / name,
                                        audio=self.master, cache=self.cache, force_clean=force_clean)

    def render(self, name, shots, *, expected=None, must_render=(), force_clean=False):
        calls = []
        result = self.runner(name, shots, calls, force_clean=force_clean)
        decisions = tuple(result.decisions)
        self.assertEqual(len(decisions), f.SHOT_COUNT)
        self.assertLessEqual(set(decisions), {'hit', 'rendered'})
        if expected is not None:
            self.assertEqual(decisions, expected)
        for index in must_render:
            self.assertEqual(decisions[index], 'rendered')
        self.assertCountEqual(calls, [f.bounds(i) for i, d in enumerate(decisions) if d == 'rendered'])
        output = self.root / name
        self.assertTrue(output.is_file())
        return output

    def observe(self, output):
        metadata = json.loads(media_command(
            'ffprobe', '-v', 'error', '-show_streams', '-show_frames', '-show_entries',
            'stream=codec_type,codec_name,avg_frame_rate,width,height,pix_fmt,sample_rate,channels,'
            'channel_layout,time_base,start_time,duration:'
            'frame=media_type,best_effort_timestamp_time,nb_samples', '-of', 'json', str(output)))
        streams = metadata['streams']
        self.assertCountEqual([stream['codec_type'] for stream in streams], ['video', 'audio'])
        by_type = {stream['codec_type']: stream for stream in streams}
        video, audio = by_type['video'], by_type['audio']
        self.assertEqual((video['width'], video['height']), (f.SIZE, f.SIZE))
        self.assertEqual(Fraction(video['avg_frame_rate']), f.FPS)
        duration = Fraction(f.FRAME_COUNT, f.FPS)
        for stream, tolerance in ((video, Fraction(1, 1000)), (audio, Fraction(25, 1000))):
            self.assertLessEqual(abs(Fraction(stream['start_time'])), tolerance)
            self.assertLessEqual(abs(Fraction(stream['duration']) - duration), tolerance)
        frames = metadata['frames']
        picture_times = [Fraction(frame['best_effort_timestamp_time']) for frame in frames
                         if frame['media_type'] == 'video']
        self.assertEqual(len(picture_times), f.FRAME_COUNT)
        for i, pts in enumerate(picture_times):
            self.assertLessEqual(abs(pts - Fraction(i, f.FPS)), Fraction(1, 1000))
        audio_frames = [frame for frame in frames if frame['media_type'] == 'audio']
        self.assertTrue(audio_frames)
        rate, channels = int(audio['sample_rate']), audio['channels']
        next_pts = Fraction(audio_frames[0]['best_effort_timestamp_time'])
        self.assertLessEqual(abs(next_pts), Fraction(25, 1000))
        for frame in audio_frames:
            pts = Fraction(frame['best_effort_timestamp_time'])
            self.assertLessEqual(abs(pts - next_pts), Fraction(1, 1000))
            next_pts += Fraction(frame['nb_samples'], rate)

        decode = ('ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-threads', '1', '-i', str(output))
        rgb = media_command(*decode, '-map', '0:v:0', '-fps_mode', 'passthrough', '-pix_fmt', 'rgb24',
                            '-threads', '1', '-f', 'rawvideo', 'pipe:1')
        pcm = media_command(*decode, '-map', '0:a:0', '-c:a', 'pcm_s16le', '-f', 's16le', 'pipe:1')
        stride = f.SIZE * f.SIZE * 3
        self.assertEqual(len(rgb), f.FRAME_COUNT * stride)
        for i, color in enumerate(self.author.colors()):
            pixels = rgb[i * stride:(i + 1) * stride]
            self.assertLessEqual(max(abs(a - b) for a, b in zip(pixels, bytes(color) * (stride // 3))),
                                 8, f'source color mismatch at global frame {i + 1}')
        self.check_pulses(pcm, rate, channels, duration, audio_frames[0])
        return (video, audio), (picture_times, audio_frames), rgb, pcm

    def check_pulses(self, pcm, rate, channels, duration, first_frame):
        tolerance = Fraction(25, 1000)
        self.assertEqual(len(pcm) % (2 * channels), 0)
        self.assertLessEqual(abs(Fraction(len(pcm), 2 * channels * rate) - duration), tolerance)
        samples = struct.unpack(f'<{len(pcm) // 2}h', pcm)
        # Group consecutive active 10 ms bins, leaving room for codec ringing at edges.
        width = rate // 100
        step = width * channels
        active = [max(map(abs, samples[i:i + step])) > 1500 for i in range(0, len(samples), step)]
        spans = []
        first_pts = Fraction(first_frame['best_effort_timestamp_time'])
        for audible, group in groupby(enumerate(active), key=lambda item: item[1]):
            bins = [i for i, _ in group]
            if audible:
                spans.append((first_pts + Fraction(bins[0] * width, rate),
                              first_pts + Fraction((bins[-1] + 1) * width, rate)))
        self.assertEqual(len(spans), f.SHOT_COUNT, 'missing/extra timeline pulses')
        for (start, end), frame, period in zip(spans, f.marker_frames(), f.CUE_PERIODS):
            self.assertLessEqual(abs(start - Fraction(frame, f.FPS)), tolerance)
            self.assertLessEqual(abs(end - Fraction(frame + 1, f.FPS)), tolerance)
            center = int(((start + end) / 2 - first_pts) * rate)
            half = rate // 50  # 40 ms centered inside the audible cue.
            cue = samples[(center - half) * channels:(center + half) * channels:channels]
            rises = sum(a < 0 <= b for a, b in zip(cue, cue[1:]))
            expected_rises = Fraction(2 * half * f.SAMPLE_RATE, rate * period)
            self.assertLessEqual(abs(rises - expected_rises), 2, f'wrong cue at frame {frame + 1}')

    def assert_media_equal(self, actual, reference):
        for region, observed, expected in zip(('streams', 'timestamps', 'RGB', 'PCM'), actual, reference):
            self.assertTrue(observed == expected, f'{region} differs from same-revision clean render')

    def cache_inventory(self):
        # This is a disposable caller-owned tree. Do not assume filenames, keys or a file format.
        return {path.relative_to(self.cache): (path.stat().st_mtime_ns, path.read_bytes())
                for path in self.cache.rglob('*') if not path.is_symlink() and path.is_file()}

    def compare_clean(self, name, shots, **options):
        selective = self.render(f'{name}.mp4', shots, **options)
        clean = self.render(f'{name}-clean.mp4', shots, expected=self.renders, force_clean=True)
        self.assert_media_equal(self.observe(selective), self.observe(clean))
        return selective

    def test_cold_warm_and_force_clean_cache_bypass(self):
        shots = self.revision()
        reference = self.render('clean.mp4', shots, expected=self.renders, force_clean=True)
        self.assertEqual(list(self.cache.iterdir()), [])
        cold = self.render('cold.mp4', shots, expected=self.renders)
        warm = self.render('warm.mp4', shots, expected=self.hits)
        expected = self.observe(reference)
        for path in (cold, warm):
            self.assert_media_equal(self.observe(path), expected)
        inventory = self.cache_inventory()
        self.assertTrue(inventory)
        warm_clean = self.render('warm-clean.mp4', shots, expected=self.renders, force_clean=True)
        self.assertEqual(self.cache_inventory(), inventory)
        self.assert_media_equal(self.observe(warm_clean), expected)

    def test_ten_actual_one_of_five_edits_and_fingerprint_only_control(self):
        self.render('seed.mp4', self.revision(), expected=self.renders)
        for i, case in enumerate(f.EDITS):
            with self.subTest(edit=case.label):
                self.author.edit(case)
                expected = tuple('rendered' if j == case.shot else 'hit' for j in range(f.SHOT_COUNT))
                self.compare_clean(f'edit-{i}', self.revision(), expected=expected)
        with self.subTest(edit='caller fingerprint changes, pixels do not'):
            colors = self.author.colors()
            self.author.notes[0].write_bytes(b'revised but not consumed by the callback')
            self.assertEqual(self.author.colors(), colors)
            self.compare_clean('fingerprint-only', self.revision(), expected=('rendered', *self.hits[1:]))

    def test_shared_transitive_digest_invalidates_only_declared_dependents(self):
        self.render('seed.mp4', self.revision(), expected=self.renders)
        self.author.grade_source.write_bytes(b'\x28')
        expected = tuple('rendered' if i in f.SHARED_SHOTS else 'hit' for i in range(f.SHOT_COUNT))
        self.compare_clean('shared-source', self.revision(), expected=expected)

    def test_unknown_dependencies_never_reuse_the_changed_asset(self):
        self.render('known.mp4', self.revision(), expected=self.renders)
        self.compare_clean('unknown-first', self.revision(unknown=2), must_render=(2,))
        self.author.palettes[2].write_bytes(b'\xdc')
        self.compare_clean('unknown-changed', self.revision(unknown=2), must_render=(2,))

    def test_corrupted_cache_recovers_without_replacing_prior_output(self):
        shots = self.revision()
        prior = self.render('prior.mp4', shots, expected=self.renders)
        snapshot = (prior.read_bytes(), prior.stat().st_mtime_ns)
        files = self.cache_inventory()
        self.assertTrue(files, 'no observable cache file to corrupt')
        # Corrupt the persisted inventory, not only a guessed PNG or index.
        for relative, (_, data) in files.items():
            (self.cache / relative).write_bytes(b'QA damaged cache' if data != b'QA damaged cache' else b'!')
        self.compare_clean('recovered', shots, expected=self.renders)
        self.assertEqual((prior.read_bytes(), prior.stat().st_mtime_ns), snapshot)

    def test_callback_and_invalid_assembly_input_preserve_output_and_allow_retry(self):
        prior = self.render('prior.mp4', self.revision(), expected=self.renders)
        snapshot = (prior.read_bytes(), prior.stat().st_mtime_ns)
        for fault, edit in zip(('callback', 'assembly-input'), f.EDITS):
            with self.subTest(fault=fault):
                self.author.edit(edit)
                shots, calls = self.revision(), []
                failed = f'{fault}-failed.mp4'
                with self.assertRaises(Exception):  # Failure type/wrapping is not specified.
                    self.runner(failed, shots, calls, fault=fault)
                self.assertIn(f.bounds(edit.shot), calls, 'fault did not reach changed shot callback')
                self.assertFalse((self.root / failed).exists(), 'failed run published an output')
                self.assertEqual((prior.read_bytes(), prior.stat().st_mtime_ns), snapshot)
                self.compare_clean(f'{fault}-retry', shots)

    def test_existing_destination_is_not_overwritten(self):
        prior = self.render('prior.mp4', self.revision(), expected=self.renders)
        snapshot = (prior.read_bytes(), prior.stat().st_mtime_ns)
        self.author.edit(f.EDITS[0])
        shots = self.revision()
        try:
            self.runner(prior.name, shots, [])
        except Exception:
            # The public contract doesn't prescribe the refusal signal. The same
            # revision must still succeed with a fresh destination below.
            pass
        self.assertEqual((prior.read_bytes(), prior.stat().st_mtime_ns), snapshot)
        fresh = self.compare_clean('fresh', shots)
        self.assertNotEqual(fresh.read_bytes(), snapshot[0])
