"""Explicit offline QA commands; deliberately no production apply command."""
import argparse
import json
from pathlib import Path
import sys


def decode(text):
    def invalid(value):
        raise ValueError('non-finite JSON number: ' + value)
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('duplicate JSON key: ' + key)
            result[key] = value
        return result
    result = json.loads(text, parse_constant=invalid, object_pairs_hook=unique)
    if not isinstance(result, dict):
        raise ValueError('JSON document must be an object')
    return result


def load(path):
    return decode(Path(path).read_text(encoding='utf-8'))


def emit(value, path=None):
    text = json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + '\n'
    if path:
        # Exclusive creation retains previous verified evidence.
        with Path(path).open('x', encoding='utf-8') as stream:
            stream.write(text)
    else:
        print(text, end='')


def parser():
    result = argparse.ArgumentParser(description='Offline BlenderAI quality evidence; never applies fixes.')
    commands = result.add_subparsers(dest='command', required=True)
    evaluate = commands.add_parser('evaluate', help='Evaluate producer-supplied measurement JSON.')
    evaluate.add_argument('--evidence', required=True)
    evaluate.add_argument('--id', required=True)
    evaluate.add_argument('--version', required=True)
    evaluate.add_argument('--previous', help='Optional previous report for metric comparison.')
    evaluate.add_argument('--output', help='New report path; refuses overwrite.')
    propose = commands.add_parser('propose', help='Suggest fixes; does not execute them.')
    propose.add_argument('report')
    compare = commands.add_parser('compare', help='Compare measured results, not cinematic merit.')
    compare.add_argument('before')
    compare.add_argument('after')
    experiment = commands.add_parser('experiment', help='Record isolated evidence; never promote to production.')
    experiment.add_argument('before')
    experiment.add_argument('after')
    experiment.add_argument('--root', required=True, help='Dedicated experiment registry directory.')
    experiment.add_argument('--experiment-id', required=True)
    experiment.add_argument('--hypothesis', required=True)
    experiment.add_argument('--scope', required=True, help='JSON object describing tested scope, not a general quality claim.')
    return result


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command == 'evaluate':
            from .evaluate import evaluate
            result = evaluate(load(args.evidence), args.id, args.version,
                              previous=load(args.previous) if args.previous else None)
            emit(result, args.output)
        else:
            from .experiments import proposals, compare, record_experiment
            if args.command == 'propose':
                result = proposals(load(args.report))
            elif args.command == 'compare':
                result = compare(load(args.before), load(args.after))
            else:
                result = record_experiment(args.root, args.experiment_id,
                                           load(args.before), load(args.after),
                                           args.hypothesis, decode(args.scope))
            emit(result)
        return 0
    except (OSError, ValueError, TypeError, KeyError, UnicodeError) as exc:
        print('error: ' + str(exc), file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
