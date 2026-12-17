import errno
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import wave
import zlib

from production_engine.render_cache import RenderCache


def png(level):
    def chunk(kind, data):
        return (struct.pack('>I', len(data)) + kind + data
                + struct.pack('>I', zlib.crc32(kind + data)))

    return (b'\x89PNG\r\n\x1a\n'
            + chunk(b'IHDR', struct.pack('>IIBBBBB', 16, 16, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress((b'\0' + bytes([level]) * 48) * 16))
            + chunk(b'IEND', b''))


class ObservedCache(RenderCache):
    def __init__(self, root):
        super().__init__(root)
        self.reads = []
        self.writes = []

    def restore(self, fingerprint, destination):
        self.reads.append(fingerprint)
        return super().restore(fingerprint, destination)

    def store(self, fingerprint, source):
        self.writes.append(fingerprint)
        return super().store(fingerprint, source)


class SelectiveRenderTests(unittest.TestCase):
    def setUp(self):
        # Import at the public seam so RED runs every test even before the module exists.
        from production_engine.selective_render import Shot, render_sequence

        self.shot = Shot
        self.render_sequence = render_sequence
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.cache = ObservedCache(self.root / 'cache')
        self.calls = []
        self.shots = [Shot(1, 2, {'level': 45}, {}), Shot(3, 3, {'level': 175}, {})]

    def adapter(self, shot, frame_dir):
        self.calls.append(shot.start_frame)
        self.assertEqual(list(frame_dir.iterdir()), [])
        for index in range(shot.start_frame, shot.end_frame + 1):
            (frame_dir / f'{index:06d}.png').write_bytes(png(shot.inputs['level']))

    def run_render(self, name, **overrides):
        options = dict(shots=self.shots, fps=12, renderer_id='tiny-png-v1',
                       render_shot=self.adapter, output=self.root / name, cache=self.cache)
        self.calls.clear()
        return self.render_sequence(**(options | overrides)).decisions

    def probe(self, path, *arguments):
        return json.loads(subprocess.check_output(
            ['ffprobe', '-v', 'error', *arguments, '-of', 'json', path]))

    def levels(self, path):
        data = subprocess.check_output(['ffmpeg', '-nostdin', '-v', 'error', '-threads', '1',
                                        '-i', path, '-filter_threads', '1', '-threads', '1',
                                        '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-'])
        return list(data[::16 * 16 * 3])

    def assert_levels(self, path, expected):
        actual = self.levels(path)
        self.assertEqual(len(actual), len(expected))
        for value, reference in zip(actual, expected):
            self.assertAlmostEqual(value, reference, delta=3)

    def ffmpeg_proxy(self, body):
        tool = self.root / 'ffmpeg'
        ffmpeg = shutil.which('ffmpeg')
        self.assertIsNotNone(ffmpeg)
        tool.write_text(f'#!{sys.executable}\nimport os, sys\nargs = sys.argv[1:]\n'
                        + body + f'\nos.execv({ffmpeg!r}, [{ffmpeg!r}, *args])\n')
        tool.chmod(0o700)
        return patch.dict(os.environ, {'PATH': str(self.root) + os.pathsep + os.environ['PATH']})

    def test_selective_order_and_exact_clean_equivalence(self):
        self.assertEqual(tuple(self.run_render('cold.mp4')), ('rendered', 'rendered'))
        self.assertEqual(self.calls, [1, 3])
        cold_path = self.root / 'cold.mp4'
        before = cold_path.read_bytes()
        self.assert_levels(cold_path, [45, 45, 175])
        self.assertEqual(tuple(self.run_render('warm.mp4')), ('hit', 'hit'))
        self.assertEqual(self.calls, [])
        self.shots[0] = self.shot(1, 2, {'level': 100}, {})
        self.assertEqual(tuple(self.run_render('edit.mp4')), ('rendered', 'hit'))
        self.assertEqual(self.calls, [1])
        counts = len(self.cache.reads), len(self.cache.writes)
        self.assertEqual(tuple(self.run_render('clean.mp4', force_clean=True)), ('rendered', 'rendered'))
        self.assertEqual(self.calls, [1, 3])
        self.assertEqual((len(self.cache.reads), len(self.cache.writes)), counts)
        self.assert_levels(self.root / 'edit.mp4', [100, 100, 175])
        self.assertEqual(self.levels(self.root / 'edit.mp4'), self.levels(self.root / 'clean.mp4'))
        self.assertEqual(cold_path.read_bytes(), before)

    def test_cache_root_path_reuses_existing_render_cache(self):
        root = self.root / 'cache'
        self.assertEqual(self.run_render('path-cold.mp4', cache=root), ('rendered', 'rendered'))
        self.assertEqual(self.calls, [1, 3])
        self.assertEqual(self.run_render('object-warm.mp4'), ('hit', 'hit'))
        self.assertEqual(self.calls, [])
        self.assertEqual(self.run_render('string-warm.mp4', cache=str(root)), ('hit', 'hit'))
        self.assertEqual(self.calls, [])
        self.assert_levels(self.root / 'string-warm.mp4', [45, 45, 175])

    def test_invalid_explicit_cache_root_is_not_silently_ignored(self):
        invalid = self.root / 'not-a-directory'
        invalid.write_bytes(b'caller data')
        alias = self.root / 'cache-link'
        alias.symlink_to(self.root, target_is_directory=True)
        for root in (invalid, invalid / 'nested', alias):
            for cache in (str(root), RenderCache(root)):
                with self.subTest(root=root.name, cache_type=type(cache).__name__):
                    output = f'{root.name}-{type(cache).__name__}.mp4'
                    try:
                        with self.assertRaisesRegex(ValueError, 'not a non-symlink directory'):
                            self.run_render(output, cache=cache)
                        self.assertEqual(self.calls, [])
                        self.assertEqual(set(self.root.iterdir()), {invalid, alias})
                        self.assertEqual(invalid.read_bytes(), b'caller data')
                        self.assertTrue(alias.is_symlink())
                    finally:
                        (self.root / output).unlink(missing_ok=True)

    def test_dependency_unknown_and_renderer_timebase_invalidation(self):
        for deps in (None, {'local': None}):
            self.shots[0] = self.shot(1, 2, {'level': 45}, deps)
            before_reads, before_writes = len(self.cache.reads), len(self.cache.writes)
            expected = ('rendered', 'rendered' if deps is None else 'hit')
            self.assertEqual(tuple(self.run_render(f'unknown-{before_reads}.mp4')), expected)
            self.assertEqual(self.calls, [1, 3] if deps is None else [1])
            self.assertEqual(len(self.cache.reads), before_reads + 1)
            self.assertEqual(len(self.cache.writes), before_writes + (deps is None))
        for name, options in (('fps', {'fps': 24}), ('renderer', {'renderer_id': 'v2'})):
            self.assertEqual(tuple(self.run_render(name + '.mp4', **options)), ('rendered', 'rendered'))
            self.assertEqual(self.calls, [1, 3])
        self.shots[1] = self.shot(3, 3, {'level': 175}, {'local': hashlib.sha256(b'edit').hexdigest()})
        self.assertEqual(tuple(self.run_render('dependency.mp4')), ('rendered', 'rendered'))
        self.assertEqual(self.calls, [1, 3])

    def test_verified_but_invalid_cached_package_falls_back_and_repairs(self):
        self.assertEqual(tuple(self.run_render('first.mp4')), ('rendered', 'rendered'))
        fingerprint = self.cache.writes[0]
        valid = self.root / 'valid.pack'
        self.assertTrue(self.cache.restore(fingerprint, valid))
        malformed = self.root / 'malformed.pack'
        with tarfile.open(malformed, 'w') as archive:
            archive.add(valid, arcname='../../escaped.png')
        payload = valid.read_bytes()
        image = png(45)
        invalid_png = payload.replace(image, image[:33] + b'\0' * (len(image) - 33), 1)
        self.assertNotEqual(invalid_png, payload)
        for i, data in enumerate((malformed.read_bytes(), payload[:-1], payload + b'junk', invalid_png)):
            with self.subTest(i=i):
                malformed.write_bytes(data)
                self.cache.store(fingerprint, malformed)
                self.assertEqual(tuple(self.run_render(f'repair-{i}.mp4')), ('rendered', 'hit'))
                self.assertEqual(self.calls, [1])
                self.assert_levels(self.root / f'repair-{i}.mp4', [45, 45, 175])
        self.assertFalse((self.root / 'escaped.png').exists())
        self.assertEqual(tuple(self.run_render('repaired.mp4')), ('hit', 'hit'))
        self.assertEqual(self.calls, [])

    def test_cache_copy_disk_pressure_attempts_clean_render(self):
        class PressuredCache(ObservedCache):
            def restore(self, fingerprint, destination):
                if not self.reads:
                    self.reads.append(fingerprint)
                    raise OSError(errno.ENOSPC, 'cache copy ran out of space')
                return super().restore(fingerprint, destination)

        self.cache = PressuredCache(self.root / 'cache')
        self.assertEqual(tuple(self.run_render('fresh.mp4')), ('rendered', 'rendered'))
        self.assertEqual(self.calls, [1, 3])
        self.assertEqual(self.cache.writes, self.cache.reads)
        self.assertEqual(tuple(self.run_render('warm.mp4')), ('hit', 'hit'))
        self.assertEqual(self.calls, [])
        self.assert_levels(self.root / 'warm.mp4', [45, 45, 175])

    def test_preflight_no_callback_cache_access_or_output(self):
        broken = self.root / 'not-audio.wav'
        broken.write_bytes(b'invalid master')
        no_audio = self.root / 'video.mp4'
        self.run_render(no_audio.name, cache=None)
        prior = no_audio.read_bytes()
        dangling = self.root / 'dangling.mp4'
        dangling.symlink_to(self.root / 'absent.mp4')
        for name, options, error, message in (
                ('empty.mp4', {'shots': []}, ValueError, 'at least one shot'),
                ('gap.mp4', {'shots': [self.shots[0], self.shot(4, 4, {}, {})]}, ValueError, 'contiguous'),
                ('overlap.mp4', {'shots': [self.shots[0], self.shot(2, 3, {}, {})]}, ValueError, 'contiguous'),
                ('start.mp4', {'shots': [self.shot(2, 3, {}, {})]}, ValueError, 'contiguous'),
                ('large.mp4', {'shots': [self.shot(1, 1000000, {}, {})]}, ValueError, 'six-digit'),
                ('bool.mp4', {'shots': [self.shot(True, 1, {}, {})]}, ValueError, 'integer'),
                ('later.mp4', {'shots': [self.shots[0], self.shot(3, 3, {}, {'bad': '?'})]}, ValueError, 'SHA-256'),
                ('fps.mp4', {'fps': True}, ValueError, 'fps'),
                ('id.mp4', {'renderer_id': ''}, ValueError, 'renderer_id'),
                ('bad-cache.mp4', {'cache': object()}, TypeError, 'RenderCache'),
                ('bad-audio.mp4', {'audio': broken}, RuntimeError, 'audio master'),
                ('no-audio.mp4', {'audio': no_audio}, RuntimeError, 'audio master'),
                ('missing-audio.mp4', {'audio': self.root / 'missing.wav'}, FileNotFoundError, 'missing.wav'),
                ('missing-parent/output.mp4', {}, FileNotFoundError, 'missing-parent'),
                ('dangling.mp4', {}, FileExistsError, 'dangling.mp4'),
                ('video.mp4', {}, FileExistsError, 'video.mp4')):
            with self.subTest(name=name), self.assertRaisesRegex(error, message):
                self.run_render(name, **options)
            self.assertEqual((self.calls, self.cache.reads, self.cache.writes), ([], [], []))
            if name not in ('dangling.mp4', 'video.mp4'):
                self.assertFalse((self.root / name).exists())
        with patch.dict(os.environ, {'PATH': str(self.root)}), self.assertRaisesRegex(RuntimeError, 'FFmpeg'):
            self.run_render('missing-tool.mp4')
        self.assertEqual((self.calls, self.cache.reads, self.cache.writes), ([], [], []))
        self.assertEqual(no_audio.read_bytes(), prior)
        self.assertTrue(dangling.is_symlink())
        self.assertEqual(sorted(p.name for p in self.root.iterdir()),
                         ['dangling.mp4', 'not-audio.wav', 'video.mp4'])

    def test_invalid_output_names_fail_in_preflight(self):
        for filename, error in (('bad\0name.mp4', ValueError), ('x' * 300 + '.mp4', OSError)):
            with self.subTest(filename=filename), self.assertRaises(error):
                self.run_render(filename)
            self.assertEqual((self.calls, self.cache.reads, self.cache.writes), ([], [], []))
            self.assertEqual(list(self.root.iterdir()), [])

    def test_replaced_callback_directory_cannot_move_other_files(self):
        external = self.root / 'external'
        external.mkdir()
        frame_bytes = png(45)
        originals = [external / '000001.png', external / '000002.png']
        for frame in originals:
            frame.write_bytes(frame_bytes)

        def replace_directory(shot, frame_dir):
            self.calls.append(shot.start_frame)
            frame_dir.rmdir()
            frame_dir.symlink_to(external, target_is_directory=True)

        with self.assertRaisesRegex(ValueError, 'shot frames directory'):
            self.run_render('unsafe.mp4', render_shot=replace_directory)
        self.assertEqual(self.calls, [1])
        self.assertEqual(self.cache.writes, [])
        self.assertEqual(list(self.root.iterdir()), [external])
        self.assertEqual([frame.read_bytes() for frame in originals], [frame_bytes, frame_bytes])

    def test_encoder_preflight_failure_never_calls_renderer(self):
        with self.ffmpeg_proxy("if 'libx264' in args:\n    sys.stderr.write('encoder unavailable')\n    sys.exit(19)"), \
                self.assertRaisesRegex(RuntimeError, 'encoder preflight: FFmpeg exit 19: encoder unavailable'):
            self.run_render('no-encoder.mp4')
        self.assertEqual((self.calls, self.cache.reads, self.cache.writes), ([], [], []))
        self.assertEqual([p.name for p in self.root.iterdir()], ['ffmpeg'])

    def test_wrong_frame_count_from_mux_is_never_published(self):
        # Create a genuinely decodable but incomplete MP4 behind FFmpeg's public binary seam.
        shorten = "if '%06d.png' in args and 'libx264' in args:\n    args[-1:-1] = ['-frames:v', '2']"
        with self.ffmpeg_proxy(shorten), \
                self.assertRaisesRegex(RuntimeError, 'final MP4 decode: expected 3 decoded frames, got 2'):
            self.run_render('short.mp4')
        self.assertEqual(self.calls, [1, 3])
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ['cache', 'ffmpeg'])
        self.assertEqual(tuple(self.run_render('complete.mp4')), ('hit', 'hit'))
        self.assertEqual(self.calls, [])
        self.assert_levels(self.root / 'complete.mp4', [45, 45, 175])

    def test_invalid_adapter_frames_leave_no_output_or_cache_record(self):
        def bad_adapter(shot, frame_dir):
            self.adapter(shot, frame_dir)
            first = frame_dir / '000001.png'
            if mode == 'missing':
                first.unlink()
            elif mode == 'extra':
                (frame_dir / '000003.png').write_bytes(png(100))
            elif mode == 'noncanonical':
                first.rename(frame_dir / '1.png')
            elif mode == 'symlink':
                first.unlink()
                first.symlink_to(safe)
            else:
                first.write_bytes(b'not PNG')

        safe = self.root / 'safe.png'
        safe.write_bytes(png(125))
        for mode in ('missing', 'extra', 'noncanonical', 'symlink', 'corrupt'):
            with self.subTest(mode=mode), self.assertRaisesRegex(ValueError, 'shot frames'):
                self.run_render('bad.mp4', render_shot=bad_adapter)
            self.assertEqual(self.calls, [1])
            self.assertEqual(self.cache.writes, [])
            self.assertEqual(list(self.root.iterdir()), [safe])
            self.assertEqual(safe.read_bytes(), png(125))

    def test_failure_retry_and_publication_race_never_overwrite(self):
        def fail_later(shot, frame_dir):
            if shot.start_frame == 3:
                raise RuntimeError('callback stopped')
            self.adapter(shot, frame_dir)

        with self.assertRaisesRegex(RuntimeError, 'callback stopped'):
            self.run_render('failed.mp4', render_shot=fail_later)
        self.assertEqual(self.calls, [1])
        self.assertEqual(len(self.cache.writes), 1)
        self.assertEqual([p.name for p in self.root.iterdir()], ['cache'])

        rival = self.root / 'rival.mp4'

        def race(shot, frame_dir):
            self.adapter(shot, frame_dir)
            rival.write_bytes(b'other writer')

        with self.assertRaisesRegex(FileExistsError, 'rival.mp4'):
            self.run_render(rival.name, render_shot=race)
        self.assertEqual(self.calls, [3])
        self.assertEqual(rival.read_bytes(), b'other writer')
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ['cache', 'rival.mp4'])
        self.assertEqual(tuple(self.run_render('retry.mp4')), ('hit', 'hit'))
        self.assertEqual(self.calls, [])
        self.assert_levels(self.root / 'retry.mp4', [45, 45, 175])
        self.assertEqual(rival.read_bytes(), b'other writer')

    def test_audio_master_is_ordered_zero_origin_padded_and_trimmed(self):
        for length in (4800, 19200):
            with self.subTest(samples=length):
                master = self.root / f'{length}.wav'
                with wave.open(str(master), 'wb') as stream:
                    stream.setparams((1, 2, 48000, length, 'NONE', 'not compressed'))
                    # Silence then a distinct square-wave cue. Short case needs padding.
                    stream.writeframes(b'\0' * 4800 + b''.join(
                        struct.pack('<h', 10000 if n % 96 < 48 else -10000)
                        for n in range(length - 2400)))
                output = self.root / f'{length}.mp4'
                expected = ('rendered', 'rendered') if length == 4800 else ('hit', 'hit')
                self.assertEqual(tuple(self.run_render(output.name, audio=master)), expected)
                self.assertEqual(self.calls, [1, 3] if length == 4800 else [])
                self.assert_levels(output, [45, 45, 175])
                streams = self.probe(output, '-show_streams')['streams']
                self.assertEqual([s['codec_name'] for s in streams], ['h264', 'aac'])
                for stream in streams:
                    self.assertEqual(float(stream['start_time']), 0)
                    self.assertAlmostEqual(float(stream['duration']), 0.25, places=5)
                frames = self.probe(output, '-select_streams', 'v', '-show_frames',
                                    '-show_entries', 'frame=pts_time')['frames']
                self.assertEqual([float(f['pts_time']) for f in frames], [0, 0.083333, 0.166667])
                pcm = subprocess.check_output(['ffmpeg', '-nostdin', '-v', 'error', '-threads', '1',
                                               '-i', output, '-map', '0:a:0', '-ac', '1', '-f', 's16le', '-'])
                samples = [v for (v,) in struct.iter_unpack('<h', pcm)]
                self.assertLess(max(map(abs, samples[:1500])), 100)
                self.assertGreater(max(map(abs, samples[2900:4000])), 5000)
                if length == 4800:
                    self.assertLess(max(map(abs, samples[6500:11000])), 100)
                else:
                    self.assertGreater(max(map(abs, samples[8500:11000])), 5000)


if __name__ == '__main__':
    unittest.main()
