"""Deterministic simulated cycle; writes only through the immutable registry API."""
import argparse
from pathlib import Path

from .__main__ import emit, load


def run(root):
    from .evaluate import evaluate
    from .experiments import record_experiment
    examples = Path(__file__).parent / 'examples'
    before = evaluate(load(examples / 'before.evidence.json'), 'simulated-sync', '1')
    after = evaluate(load(examples / 'after.evidence.json'), 'simulated-sync', '2')
    return record_experiment(
        root, 'simulated-sync-v1', before, after,
        'Reducing the supplied absolute sync offset removes the simulated sync defect.',
        {'fixture': 'simulation-v1', 'claim': 'synthetic offset only; no media changed'})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True, help='New isolated registry directory; no production writes.')
    args = parser.parse_args(argv)
    try:
        emit(run(args.root))
        return 0
    except (OSError, ValueError, TypeError, KeyError) as exc:
        import sys
        print('error: ' + str(exc), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
