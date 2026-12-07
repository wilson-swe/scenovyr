"""JSON-out CLI. Render operations require explicit, separate commands."""
import argparse
import json
import os
import sys
import wave

from . import pipeline


def parser(*, audio_commands=True, resource_commands=True, prog=None,
           blender_options=None, contact_options=None, demo_module='production_engine.procedural'):
    root = argparse.ArgumentParser(prog=prog, description='Local production engine v1; only explicit audio-discover/audio-download use network; no implicit renders, retries or overwrites.')
    commands = root.add_subparsers(dest='command', required=True)
    for name in ('validate', 'build'):
        cmd = commands.add_parser(name, help='Validate without writes' if name == 'validate' else 'Construct static scene only; NEW run directory')
        cmd.add_argument('--config', required=True, help=f'Version-1 generic user-asset request JSON; narrative and station_story are unavailable in this alpha. For the standalone demo use python -m {demo_module}.')
        if name == 'build':
            cmd.add_argument('--run', required=True, help='Exclusive new directory below integration cwd; existing parent required')
            cmd.add_argument('--blender', **(blender_options or {'help': pipeline.BLENDER_HELP}))
    for name, help_text in (
        ('preview', 'One still preview attempt; no retry'),
        ('approve-preview', 'Explicit human inspection gate; requires exact preview hash'),
        ('produce', 'Exactly one animation attempt, then frame sequence + FFmpeg MP4; approval required'),
        ('evaluate', 'Measure produced MP4 and record quality/history; no cinematic approval')):
        cmd = commands.add_parser(name, help=help_text)
        cmd.add_argument('--run', required=True)
        if name == 'approve-preview':
            cmd.add_argument('--sha256', required=True, help='SHA-256 returned by preview, after visual inspection')
    cmd = commands.add_parser('generate-narration', help='OPT-IN TTS via untouched root generator in isolated NEW run; never used by build/produce')
    for flag in ('asset-root', 'text', 'settings', 'run', 'python'):
        cmd.add_argument('--' + flag, required=True)
    if not audio_commands:
        return root
    if resource_commands:
        cmd = commands.add_parser('resource-plan', help='Offline catalog needs plan; trusted visuals run isolated Blender compatibility imports; no scene binding or acquisition')
        cmd.add_argument('--config', required=True, help='Resource options JSON; docs/PHASE15_PRODUCTION.md and docs/PHASE15_VISUAL_PRODUCTION.md')
    from scripts.free_audio_library import CATEGORIES
    if contact_options is None:
        contact_options = dict(default=os.environ.get('BLENDERAI_COMMONS_CONTACT'),
                               help='Operator contact; defaults to BLENDERAI_COMMONS_CONTACT; required for network access')
    for name in ('audio-discover', 'audio-download'):
        cmd = commands.add_parser(name, help='OPT-IN official Commons metadata discovery' if name == 'audio-discover'
                                  else 'OPT-IN reverified CC0-only Commons download/cache reuse')
        cmd.add_argument('query' if name == 'audio-discover' else 'page_id')
        cmd.add_argument('--contact', **contact_options)
        cmd.add_argument('--category', required=True, choices=sorted(CATEGORIES))
        if name == 'audio-download':
            cmd.add_argument('--root', default='audio-library', help='Local cache root')
            cmd.add_argument('--tag', action='append', default=[], help='Exact semantic tag/mood; repeatable')
    return root


def main(argv=None, *, prog=None, blender_options=None, contact_options=None,
         demo_module='production_engine.procedural'):
    argv = sys.argv[1:] if argv is None else argv
    # Keep legacy argparse diagnostics byte-for-byte stable, including usage.
    legacy = ('validate', 'build', 'preview', 'approve-preview', 'produce', 'evaluate', 'generate-narration')
    args = parser(audio_commands=not argv or argv[0] not in legacy,
                  resource_commands=not argv or argv[0] == 'resource-plan', prog=prog,
                  blender_options=blender_options, contact_options=contact_options,
                  demo_module=demo_module).parse_args(argv)
    try:
        if args.command in ('audio-discover', 'audio-download'):
            from scripts.free_audio_library import main as audio_main
            delegated = ['--contact', args.contact] if args.contact is not None else []
            if args.command == 'audio-discover':
                delegated += ['discover', args.query, '--category', args.category]
            else:
                delegated += ['download', args.page_id, '--category', args.category, '--root', args.root]
                for tag in args.tag:
                    delegated += ['--tag', tag]
            return audio_main(delegated)
        if args.command == 'resource-plan':
            from .resources import plan
            result = plan(args.config)
        elif args.command == 'generate-narration':
            from .narration import generate
            result = generate(args.asset_root, args.text, args.settings, args.run, args.python)
        elif args.command == 'validate':
            result = pipeline.validate(args.config)
        elif args.command == 'build':
            result = pipeline.build(args.config, args.run, args.blender)
        elif args.command == 'approve-preview':
            result = pipeline.approve_preview(args.run, args.sha256)
        else:
            command = pipeline.evaluate_run if args.command == 'evaluate' else getattr(pipeline, args.command)
            result = command(args.run)
        sys.stdout.write(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + '\n')
        return 0
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, EOFError, wave.Error) as error:
        print('error: ' + str(error), file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
