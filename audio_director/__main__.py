"""Offline CLI: no implicit acquisition, TTS or renderer."""
import argparse
import json
from pathlib import Path
import sys
import wave

from . import load_cache, mix_audio, plan_audio


def main(argv=None):
    parser = argparse.ArgumentParser(description='Offline verified-cache audio direction; no network or TTS.')
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('plan', 'mix'):
        command = commands.add_parser(name, help='Explain cues' if name == 'plan' else 'Mix to a NEW .m4a')
        command.add_argument('production', type=Path, help='Canonical v1 production JSON (not a cue plan)')
        command.add_argument('--cache', type=Path, required=True, help='Existing verified CC0 receipt cache; absent is empty')
        if name == 'mix':
            command.add_argument('--output', type=Path, required=True, help='New .m4a path; never overwrites')
            command.add_argument('--narration', type=Path, help='JSON list of {path,start,manifest?}; whole WAVs, absolute starts')
            command.add_argument('--allow-weak', action='store_true', help='Explicitly accept weak semantic matches')
            command.add_argument('--format', choices=['shorts', 'landscape'], default='shorts')
    args = parser.parse_args(argv)
    try:
        document = json.loads(args.production.read_bytes())
        library = load_cache(args.cache)
        if args.command == 'plan':
            result = plan_audio(document, library)
        else:
            narration = [] if args.narration is None else json.loads(args.narration.read_bytes())
            result = mix_audio(document, library, args.output, narration=narration,
                               allow_weak=args.allow_weak, format=args.format)
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return 0
    except (ValueError, OSError, TypeError, KeyError, AttributeError, EOFError, wave.Error):
        # Never print raw provider/decoder/manifest exceptions or local contact.
        print('audio_director: operation failed; check input, cache and audio bundles', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
