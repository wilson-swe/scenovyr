"""Offline Signal Bench demo. Preview and explicit approval precede production."""
import argparse
import sys

from cinematic_audio.__main__ import json_text, write_json
from . import pipeline
from .config import procedural_settings, procedural_tone


def prepare(draft):
    target = pipeline.run_path(draft, new=True)
    config = procedural_settings()
    target.mkdir()
    write_json(target / 'request.json', config)
    with (target / 'tone.wav').open('xb') as tone:
        tone.write(procedural_tone())
    return {'status': 'prepared', 'draft': str(target), 'duration': config['duration'],
            'fps': config['fps'], 'resolution': config['resolution'],
            'frames': config['duration'] * config['fps']}


def main(argv=None, *, prog=None, blender_options=None):
    parser = argparse.ArgumentParser(prog=prog, description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for name, help_text in (
            ('prepare', 'Create a new draft with fixed settings and deterministic synthetic tone'),
            ('build', 'Build the static Blender scene in a new run; do not render'),
            ('preview', 'Render one preview and return its SHA-256; no retry'),
            ('approve-preview', 'Record explicit approval after inspecting the exact preview'),
            ('produce', 'Render once and strictly decode the MP4; approval required')):
        command = commands.add_parser(name, help=help_text)
        if name in ('prepare', 'build'):
            command.add_argument('--draft', required=True, help='Non-hidden child directory; prepare requires a new directory')
        if name != 'prepare':
            command.add_argument('--run', required=True, help='Non-hidden child directory; build requires a new directory')
        if name == 'build':
            command.add_argument('--blender', **(blender_options or {'help': pipeline.BLENDER_HELP}))
        if name == 'approve-preview':
            command.add_argument('--sha256', required=True, help='SHA-256 returned by preview, after visual inspection')
    args = parser.parse_args(argv)
    try:
        if args.command == 'prepare':
            result = prepare(args.draft)
        elif args.command == 'build':
            draft = pipeline.run_path(args.draft)
            result = pipeline.build(draft / 'request.json', args.run, args.blender, procedural=True)
        elif args.command == 'preview':
            result = pipeline.preview(args.run, procedural=True)
        elif args.command == 'approve-preview':
            result = pipeline.approve_preview(args.run, args.sha256, procedural=True)
        else:
            result = pipeline.produce(args.run, procedural=True)
        sys.stdout.write(json_text(result))
        return 0
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
        print(f'error: {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
