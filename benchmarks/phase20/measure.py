"""Optional paired Blender benchmark; see benchmarks/phase20/README.md."""

import argparse
from array import array
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import signal
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import wave

FIXTURE = Path(__file__).with_name('blender_fixture.py').resolve()
FPS, RATE = 12, 48_000
MIN_GATE_PAIRS = 5
POLL_SECONDS, PS_TIMEOUT = .1, 2
COLORS = ((.7, .1, .05), (.08, .5, .12), (.04, .15, .8), (.65, .45, .06), (.12, .5, .7))
EDIT_COLOR = (.65, .05, .5)


def group_rss(table, group):
    r"""Sum the resident KiB of matching process-group members.

    >>> table = ' 41 100\n\t41 200\n 42 999\n\n 141 888\n'
    >>> group_rss(table, 41)
    300
    >>> group_rss(table, 43) is None
    True
    """
    values = [int(rss) for pgid, rss in map(str.split, filter(str.strip, table.splitlines()))
              if int(pgid) == group]
    return sum(values) if values else None


def elapsed_summary(pairs):
    """Compare the two mode medians, not the median of pairwise reductions.

    >>> pairs = [{'full': {'elapsed_ns': full}, 'selective': {'elapsed_ns': selective}}
    ...          for full, selective in [(10, 8), (20, 7), (30, 14)]]
    >>> summary = elapsed_summary(pairs)
    >>> summary['median_ns'], summary['threshold_met']
    ({'full': 20, 'selective': 8}, True)
    >>> elapsed_summary(pairs[:1])['threshold_met']
    False
    >>> boundary = [{'full': {'elapsed_ns': 10}, 'selective': {'elapsed_ns': 7}}]
    >>> elapsed_summary(boundary)['threshold_met']
    True
    """
    medians = {mode: statistics.median(pair[mode]['elapsed_ns'] for pair in pairs)
               for mode in ('full', 'selective')}
    full, selective = medians['full'], medians['selective']
    return {'median_ns': medians, 'reduction_percent': 100 * (full - selective) / full,
            'threshold_met': selective * 10 <= full * 7}


def command(*args, timeout=120, **kwargs):
    result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, errors='replace', timeout=timeout, **kwargs)
    if result.returncode:
        raise RuntimeError(f'{args[0]} exited {result.returncode}: {result.stdout[-3000:]}')
    return result.stdout.strip()


class RssSampler:
    def __init__(self):
        self.group = os.getpgrp()
        self.stop = threading.Event()
        self.samples = []
        self.error = None
        self.thread = threading.Thread(target=self.sample)

    def sample(self):
        while not self.stop.is_set():
            try:
                # Keep the measurement helper outside the measured process group.
                table = command('ps', '-axo', 'pgid=,rss=', timeout=PS_TIMEOUT,
                                start_new_session=True)
                rss = group_rss(table, self.group)
                if rss is not None and not self.stop.is_set():
                    self.samples.append((time.perf_counter_ns() - self.start, rss))
            except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
                self.error = str(exc)
                break
            self.stop.wait(POLL_SECONDS)

    def __enter__(self):
        self.start = time.perf_counter_ns()
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join()

    def report(self):
        return {'peak_sampled_rss_kib': max((rss for _, rss in self.samples), default=None),
                'rss_samples_ns_kib': self.samples, 'rss_error': self.error}


def write_audio(path, frames_per_shot):
    # A zero-origin PCM master, exactly as long as the five-shot timeline.
    length = frames_per_shot * RATE // FPS
    pcm = array('h')
    for index in range(len(COLORS)):
        frequency = 330 + 55 * index
        pcm.extend(round(3500 * math.sin(math.pi * i / length) ** 2
                         * math.sin(2 * math.pi * frequency * i / RATE)) for i in range(length))
    if sys.byteorder != 'little':
        pcm.byteswap()
    with wave.open(str(path), 'wb') as audio:
        audio.setparams((1, 2, RATE, 0, 'NONE', 'not compressed'))
        audio.writeframes(pcm.tobytes())


def dispatch(args, engine, shots, audio, cache, output, renderer_id, *, clean=False, measured=False):
    callbacks = []

    def render_shot(shot, frame_dir):
        start, end = shot.start_frame, shot.end_frame
        call = {'start_frame': start, 'end_frame': end}
        callbacks.append(call)
        began = time.perf_counter_ns()
        command(args.blender, '--background', '--factory-startup', '--threads', '4',
                '--python-exit-code', '1', '--python', FIXTURE, '--', str(start), str(end),
                frame_dir, str(FPS), *map(str, shot.inputs['color']))
        call['elapsed_ns'] = time.perf_counter_ns() - began

    def render():
        began = time.perf_counter_ns()
        result = engine.render_sequence(shots, fps=FPS, renderer_id=renderer_id,
                                        render_shot=render_shot, output=output, audio=audio,
                                        cache=cache, force_clean=clean)
        elapsed = time.perf_counter_ns() - began
        return {'elapsed_ns': elapsed, 'callbacks': callbacks, 'decisions': list(result.decisions)}

    if measured:
        with RssSampler() as sampler:
            record = render()
        record.update(sampler.report())
    else:
        record = render()
    if not output.is_file() or not output.stat().st_size:
        raise RuntimeError(f'render_sequence returned without a nonempty {output.name}')
    return record


def expected(record, shots, rendered):
    decisions = ['rendered' if i in rendered else 'hit' for i in range(len(shots))]
    ranges = [(shot.start_frame, shot.end_frame) for i, shot in enumerate(shots) if i in rendered]
    actual = [(call['start_frame'], call['end_frame']) for call in record['callbacks']]
    return record['decisions'] == decisions and sorted(actual) == ranges


def fingerprint(args, output):
    streams = command(args.ffprobe, '-v', 'error', '-show_entries',
                      'stream=codec_type,start_time,duration,width,height,avg_frame_rate,nb_frames,'
                      'sample_rate,channels', '-of', 'json', output)
    hashes = command(args.ffmpeg, '-nostdin', '-v', 'error', '-xerror', '-threads', '1',
                     '-i', output, '-map', '0:v:0', '-map', '0:a:0', '-c:v', 'rawvideo',
                     '-threads:v', '1', '-pix_fmt', 'rgb24', '-fps_mode', 'passthrough',
                     '-c:a', 'pcm_s16le', '-f', 'streamhash', '-hash', 'sha256', '-')
    return {'streams': json.loads(streams)['streams'], 'decoded_streamhash': hashes.splitlines()}


def run_pair(args, engine, index, base, revision, renderer_id):
    with tempfile.TemporaryDirectory(prefix='phase20-pair-') as directory:
        root = Path(directory).resolve(strict=True)
        cache, audio = root / 'cache', root / 'timeline.wav'
        cache.mkdir()
        write_audio(audio, args.frames_per_shot)
        seed = dispatch(args, engine, base, audio, cache, root / 'seed.mp4', renderer_id)
        if not expected(seed, base, range(5)):
            raise RuntimeError(f'unexpected fresh-cache seed decisions or callbacks: {seed}')

        order = ('full', 'selective') if index % 2 == 1 else ('selective', 'full')
        pair = {'pair': index, 'order': order, 'seed': seed}
        for mode in order:
            pair[mode] = dispatch(args, engine, revision, audio, cache, root / f'{mode}.mp4',
                                  renderer_id, clean=(mode == 'full'), measured=True)
        for mode in order:
            pair[mode]['fingerprint'] = fingerprint(args, root / f'{mode}.mp4')
        pair['checks'] = {
            'full_five': expected(pair['full'], revision, range(5)),
            'selective_middle_only': expected(pair['selective'], revision, (2,)),
            'decoded_and_stream_metadata_match': (pair['full']['fingerprint'] ==
                                                  pair['selective']['fingerprint']),
        }
    return pair


def run(args, engine):
    versions = {name: command(path, option, timeout=15).splitlines()[0]
                for name, path, option in (('blender', args.blender, '--version'),
                                           ('ffmpeg', args.ffmpeg, '-version'),
                                           ('ffprobe', args.ffprobe, '-version'))}
    renderer_id = 'phase20-blender-' + hashlib.sha256(versions['blender'].encode()).hexdigest()[:16]
    repo = FIXTURE.parents[2]
    cpu = (command('sysctl', '-n', 'machdep.cpu.brand_string', timeout=5)
           if sys.platform == 'darwin' else platform.processor())
    fixture_hash = hashlib.sha256(FIXTURE.read_bytes()).hexdigest()
    count = args.frames_per_shot
    base = [engine.Shot(i * count + 1, (i + 1) * count, {'color': list(color)},
                        {'fixture': fixture_hash}) for i, color in enumerate(COLORS)]
    revision = list(base)
    revision[2] = engine.Shot(2 * count + 1, 3 * count, {'color': list(EDIT_COLOR)},
                              {'fixture': fixture_hash})
    pairs = []
    report = {
        'git_head': command('git', '-C', repo, 'rev-parse', 'HEAD', timeout=5),
        'tracked_changes': command('git', '-C', repo, 'status', '--short', '-uno',
                                   timeout=5).splitlines(),
        'platform': platform.platform(), 'machine': platform.machine(), 'cpu': cpu,
        'logical_cpus': os.cpu_count(), 'python': platform.python_version(), 'versions': versions,
        'renderer_id': renderer_id, 'fixture_sha256': fixture_hash, 'fps': FPS,
        'frames_per_shot': count, 'pairs_requested': args.pairs, 'pairs': pairs,
        'performance_gate_passed': None,
    }
    for index in range(1, args.pairs + 1):
        print(f'Running pair {index}/{args.pairs}', file=sys.stderr, flush=True)
        try:
            pair = run_pair(args, engine, index, base, revision, renderer_id)
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
            report['error'] = f'pair {index}: {exc}'
            break
        pairs.append(pair)
        if not all(pair['checks'].values()):
            report['error'] = f'pair {index}: fixture checks failed'
            break
    if 'error' not in report:
        report['elapsed'] = elapsed_summary(pairs)
        if args.pairs >= MIN_GATE_PAIRS:
            report['performance_gate_passed'] = report['elapsed']['threshold_met']
    print(json.dumps(report, indent=2))
    return int('error' in report or report['performance_gate_passed'] is False)


def bounded_int(maximum):
    def parse(value):
        value = int(value)
        if not 1 <= value <= maximum:
            raise argparse.ArgumentTypeError(f'expected an integer from 1 to {maximum}')
        return value
    return parse


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--blender', required=True, help='Blender executable (path or PATH name)')
    parser.add_argument('--ffmpeg', default='ffmpeg', help='FFmpeg for post-run decode (default: ffmpeg)')
    parser.add_argument('--ffprobe', default='ffprobe', help='FFprobe for post-run metadata (default: ffprobe)')
    parser.add_argument('--pairs', type=bounded_int(20), default=5, help='measured pairs, 1–20 (default: 5)')
    parser.add_argument('--frames-per-shot', type=bounded_int(24), default=4,
                        help='frames per shot, 1–24 (default: 4)')
    parser.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        from production_engine import selective_render
    except ImportError as exc:
        parser.error(f'requires a candidate providing production_engine.selective_render ({exc})')
    if args.worker:
        if os.getpgrp() != os.getpid():
            parser.error('measurement worker must be a separate process-group leader')
        try:
            return run(args, selective_render)
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
            parser.exit(1, f'{parser.prog}: {exc}\n')

    with subprocess.Popen([sys.executable, '-B', '-m', 'benchmarks.phase20.measure',
                           *sys.argv[1:], '--worker'], start_new_session=True) as worker:
        try:
            return worker.wait()
        except KeyboardInterrupt:
            try:
                os.killpg(worker.pid, signal.SIGINT)
            except ProcessLookupError:
                pass
            worker.wait()
            return 130


if __name__ == '__main__':
    raise SystemExit(main())
