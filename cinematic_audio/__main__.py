"""JSON-in/JSON-out local CLI. Never downloads or overwrites files."""
import argparse
import json
from pathlib import Path
import sys
import wave

from . import AssetLibrary, UsePolicy, build_timeline, load_narration, mix
from .mixer import LAYERS


def json_text(value):
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n'


def read_json(path):
    def reject_constant(value):
        raise ValueError('nonfinite JSON number')
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'), parse_constant=reject_constant)
    except (json.JSONDecodeError, UnicodeError, ValueError) as error:
        raise ValueError(f'invalid JSON: {path}') from error


def new_outputs(paths, inputs=()):
    """Preflight every destination before any output is created."""
    resolved = []
    sources = {Path(p).resolve() for p in inputs}
    for value in paths:
        path = Path(value)
        if path.exists() or path.is_symlink():
            raise ValueError(f'output already exists: {path}')
        if not path.parent.is_dir():
            raise ValueError(f'output parent must exist: {path.parent}')
        target = path.resolve()
        if target in sources or target in resolved:
            raise ValueError(f'output conflicts with input or another output: {path}')
        resolved.append(target)


def write_json(path, value):
    text = json_text(value)  # Validate serialization before opening a destination.
    with Path(path).open('x', encoding='utf-8') as handle:
        handle.write(text)


def library_at(path):
    try:
        return AssetLibrary.from_manifest(path)
    except (json.JSONDecodeError, UnicodeError) as error:
        raise ValueError(f'invalid JSON: {path}') from error


def schedule_scene(scene, base_dir, library, policy, *, extra_narration=()):
    """Adapt file-relative narration and preserve explicit utterance activity."""
    if not isinstance(scene, dict):
        raise ValueError('scene must be an object')
    allowed = {'duration', 'format', 'events', 'narration'}
    if set(scene) - allowed:
        raise ValueError('unknown scene fields: ' + ', '.join(sorted(set(scene) - allowed)))
    if 'duration' not in scene:
        raise ValueError('scene requires duration')
    entries = scene.get('narration', [])
    if not isinstance(entries, list):
        raise ValueError('scene narration must be a list')
    narration, intervals, inputs = [], [], []
    for item in [*entries, *extra_narration]:
        if not isinstance(item, dict) or not isinstance(item.get('path'), str):
            raise ValueError('narration item requires path')
        wav = (Path(base_dir) / item['path']).resolve()
        metadata = item.get('metadata')
        if metadata is not None:
            metadata = (Path(base_dir) / metadata).resolve()
            inputs.append(metadata)
        info = load_narration(wav, metadata, segments=item.get('segments'))
        start = item.get('start', 0)
        # Scheduler validates start and all clip options before interval arithmetic.
        entry = {key: item[key] for key in ('gain_db', 'fade_in', 'fade_out') if key in item}
        entry.update(path=info['path'], start=start, duration=info['duration'])
        if 'duration' in item and item['duration'] != info['duration']:
            raise ValueError('narration duration disagrees with WAV')
        narration.append(entry)
        inputs.append(wav)
        intervals.append((start, info['intervals']))
    timeline = build_timeline(library, duration=scene['duration'], format=scene.get('format', 'shorts'),
                              events=scene.get('events', []), narration=narration,
                              policy=policy)
    timeline['narration_intervals'] = sorted([start + a, start + b]
                                            for start, pairs in intervals for a, b in pairs)
    return timeline, inputs


def parser():
    root = argparse.ArgumentParser(description='Offline cinematic audio; local files only. Never overwrites outputs.')
    commands = root.add_subparsers(dest='command', required=True)
    search = commands.add_parser('search', help='search usable local manifest assets; JSON array on stdout')
    schedule = commands.add_parser('schedule', help='scene JSON + existing narration WAV to NEW timeline JSON')
    for cmd in (search, schedule):
        cmd.add_argument('--manifest', required=True, help='local library JSON; asset paths relative to this file')
        cmd.add_argument('--approve-license', action='append', help='approved license identifier; repeat; replaces defaults CC0-1.0, CC-BY-4.0')
        cmd.add_argument('--approve-restriction', action='append', default=[], help='explicit restriction approval; repeat; default none')
    search.add_argument('--category', help='exact category')
    search.add_argument('--tag', action='append', default=[], help='required exact tag; repeat for AND')
    search.add_argument('--query', default='', help='case-insensitive text substring')
    schedule.add_argument('--scene', required=True, help='scene JSON; narration paths relative to this file; see docs/CINEMATIC_AUDIO.md')
    schedule.add_argument('--output', required=True, help='new timeline JSON; existing parent required')
    schedule.add_argument('--narration', help='additional existing WAV (CLI path relative to cwd)')
    schedule.add_argument('--narration-metadata', help='optional narration bundle JSON with segments')
    schedule.add_argument('--narration-start', type=float, default=0, help='additional WAV start seconds (default 0)')
    master = commands.add_parser('mix', help='timeline JSON to NEW AAC .m4a and NEW measured report JSON')
    master.add_argument('--timeline', required=True, help='timeline JSON; clip paths relative to this file')
    master.add_argument('--output', required=True, help='new .m4a; existing parent required')
    master.add_argument('--report', required=True, help='new validation report JSON; existing parent required')
    master.add_argument('--layer-gain', action='append', default=[], metavar='LAYER=DB', help='additive layer gain; repeat unique narration/ambience/effects/foley/transition')
    master.add_argument('--duck-db', type=float, default=-14, help='ambience cut during narration, -60..0 (default -14)')
    master.add_argument('--target-lufs', type=float, default=-16, help='integrated target -24..-14 (default -16)')
    master.add_argument('--true-peak-db', type=float, default=-2, help='ceiling -9..-2 dBTP (default -2)')
    demo = commands.add_parser('demo', help='6-second technical demo; SYNTHETIC fixtures, NOT real Foley/ambience')
    demo.add_argument('--narration', required=True, help='existing WAV copied read-only; no TTS')
    demo.add_argument('--narration-metadata', help='optional existing narration metadata JSON')
    demo.add_argument('--output-dir', required=True, help='NEW unique directory; parent must exist; never force overwrites')
    return root


def run(args):
    if args.command in ('search', 'schedule'):
        policy = UsePolicy(tuple(args.approve_license) if args.approve_license is not None else UsePolicy().approved_licenses,
                           tuple(args.approve_restriction))
        if args.command == 'search':
            return library_at(args.manifest).search(category=args.category, tags=args.tag, query=args.query, policy=policy)
        new_outputs([args.output], [args.scene, args.manifest])
        if args.narration_metadata and not args.narration:
            raise ValueError('--narration-metadata requires --narration')
        extras = []
        if args.narration:
            extras.append(dict(path=str(Path(args.narration).resolve()), start=args.narration_start))
            if args.narration_metadata:
                extras[-1]['metadata'] = str(Path(args.narration_metadata).resolve())
        timeline, inputs = schedule_scene(read_json(args.scene), Path(args.scene).resolve().parent,
                                          library_at(args.manifest), policy, extra_narration=extras)
        new_outputs([args.output], [args.scene, args.manifest, *inputs,
                                   *(clip['path'] for clip in timeline['clips'])])
        write_json(args.output, timeline)
        return timeline
    if args.command == 'mix':
        new_outputs([args.output, args.report], [args.timeline])
        if Path(args.output).suffix.lower() != '.m4a':
            raise ValueError('Output must be .m4a')
        timeline = read_json(args.timeline)
        base = Path(args.timeline).resolve().parent
        if not isinstance(timeline, dict) or not isinstance(timeline.get('clips'), list):
            raise ValueError('timeline requires a clips list')
        inputs = [base / clip['path'] for clip in timeline['clips']]
        new_outputs([args.output, args.report], [args.timeline, *inputs])
        gains = {}
        for item in args.layer_gain:
            layer, separator, value = item.partition('=')
            if not separator or layer not in LAYERS or layer in gains:
                raise ValueError('--layer-gain requires unique LAYER=DB')
            gains[layer] = float(value)
        report = mix(timeline, args.output, base_dir=base, layer_gains=gains, duck_db=args.duck_db,
                     target_lufs=args.target_lufs, true_peak_db=args.true_peak_db)
        write_json(args.report, report)
        return report
    from .demo import create_demo
    return create_demo(args.narration, args.output_dir, args.narration_metadata)


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        result = run(args)
        sys.stdout.write(json_text(result))
        return 0
    except EOFError:
        print('error: invalid or truncated narration WAV', file=sys.stderr)
        return 2
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, wave.Error) as error:
        print(f'error: {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
