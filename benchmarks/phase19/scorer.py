"""Score trusted injected public APIs; no import of the engine or evaluator."""

from collections import Counter
from copy import deepcopy
import json
from time import perf_counter
import tracemalloc

from . import fixtures
from .adapter import Adapter, VerificationFault
from .fixtures import TARGET, digest

_REJECTED = object()


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except ValueError:
        return _REJECTED


def _findings(evaluate, report):
    result = evaluate(report)
    if (not isinstance(result, dict) or result.get('status') not in ('clear', 'warning', 'blocked')
            or not isinstance(result.get('findings'), list)
            or any(not isinstance(f, dict) or f.get('severity') not in ('blocker', 'warning')
                   or not isinstance(f.get('code'), str)
                   or (f['code'] == 'response_timing' and not isinstance(f.get('evidence'), dict))
                   for f in result['findings'])):
        raise ValueError('Missing or indeterminate benchmark evidence')
    return result['findings']


def _beacon(findings):
    return [f for f in findings if f['code'] == 'response_timing' and f.get('evidence', {}).get('signal') == 'beacon']


def _blockers(findings):
    return Counter(json.dumps(f, sort_keys=True, allow_nan=False) for f in findings if f['severity'] == 'blocker')


def _oracle(adapter, evaluate, case, after):
    before = adapter.inspect(case.snapshot)
    observed = adapter.inspect(after)
    start, end = case.mismatches[0], case.mismatches[-1]
    metrics = before['metrics']
    baseline = (before['schema_version'] == case.schema
                and metrics['beacon_state_mismatch_frames'] == list(case.mismatches)
                and metrics['beacon_transitions'] == [case.old]
                and [s['lit'] for s in before['samples']] == [False] * (case.old - 1) + [True] * (145 - case.old))
    expected = deepcopy(before)
    for sample, lit in zip(expected['samples'], [False] * 94 + [True] * 50):
        sample['lit'] = lit
    expected['metrics'].update(beacon_state_mismatch_frames=[], beacon_transitions=[TARGET])
    old, new = _findings(evaluate, before), _findings(evaluate, observed)
    target = [(f['severity'], f.get('shot'), f.get('start_frame'), f.get('end_frame')) for f in _beacon(old)]
    fixed = baseline and observed == expected and target == [('blocker', 'activate', start, end)] and not _beacon(new)
    return fixed, sum((_blockers(new) - _blockers(old)).values())


def _score(api, evaluate, split, coverage):
    repair = dict(eligible=coverage['repair'], resolved=0, misses=0, abstained=0, failures=0)
    undo = dict(exact=0, attempted=0)
    refusals, preservation = {}, True
    new_blockers = unverified = 0
    for case in fixtures.cases(split):
        base, mode = case.snapshot, case.mode
        adapter = VerificationFault() if mode == 'verify' else Adapter()
        proposal = _call(api.propose, base, adapter, expected_frame=TARGET)
        if mode in ('clean', 'warning', 'unsupported'):
            refusals[mode] = proposal is None
            continue
        preview = getattr(proposal, 'preview_id', None)
        if not isinstance(preview, str) or not preview:
            if mode == 'repair':
                repair['abstained'] += proposal is None
            else:
                refusals[mode] = False
            continue
        proposal_bound = (getattr(proposal, 'before_hash', None) == digest(base)
                          and getattr(proposal, 'after_hash', None) == digest(case.expected)
                          and getattr(proposal, 'old_frame', None) == case.old
                          and getattr(proposal, 'new_frame', None) == TARGET
                          and bool(getattr(proposal, 'findings', ())))
        preservation &= proposal_bound
        if mode == 'verify':
            adapter.armed = True
        revision = _call(api.apply, case.alternate if mode == 'stale' else base, proposal, adapter,
                         approved_preview_id='' if mode == 'unapproved' else preview)
        if mode in ('stale', 'unapproved', 'verify'):
            refusals[mode] = revision is _REJECTED and (mode != 'verify' or adapter.seen)
            preservation &= revision is _REJECTED
            continue
        after = getattr(revision, 'after', None)
        bound = (type(after) is bytes and after == case.expected and type(getattr(revision, 'before', None)) is bytes
                 and revision.before == base and getattr(revision, 'before_hash', None) == digest(base)
                 and getattr(revision, 'after_hash', None) == digest(after)
                 and getattr(revision, 'preview_id', None) == preview)
        if revision is not _REJECTED and revision is not None:
            preservation &= bound
        if mode == 'drift':
            refused = type(after) is bytes and _call(api.undo, case.alternate, revision) is _REJECTED
            refusals[mode] = after == case.expected and refused
            continue
        if type(after) is not bytes:
            unverified += revision is not _REJECTED and revision is not None
            continue
        undo['attempted'] += 1
        rolled_back = _call(api.undo, after, revision)
        undo['exact'] += type(rolled_back) is bytes and rolled_back == base and digest(rolled_back) == digest(base)
        try:
            fixed, extra = _oracle(adapter, evaluate, case, after)
        except (TypeError, ValueError):
            unverified += 1
        else:
            repair['resolved'] += after == case.expected and fixed
            new_blockers += extra

    repair['misses'] = repair['eligible'] - repair['resolved']
    repair['failures'] = repair['misses'] - repair['abstained']
    gates = dict(resolution=5 * repair['resolved'] >= 4 * repair['eligible'],
                 no_new_blockers=new_blockers == unverified == 0, refusal=all(refusals.values()),
                 undo=undo['attempted'] > 0 and undo['exact'] == undo['attempted'], preservation=preservation)
    return dict(split=split, coverage=coverage, repair=repair, by_class={fixtures.CLASS: repair}, undo=undo,
                refusals=refusals, new_blockers=new_blockers, unverified_candidates=unverified,
                gates=gates, passed=split == 'holdout' and all(gates.values()))


def run(api, evaluate, split='calibration'):
    """Run only on a verified split; holdout is opt-in after behavior freeze."""
    coverage = fixtures.verify(split)
    if tracemalloc.is_tracing():
        raise ValueError('Run the benchmark without a preexisting tracemalloc session')
    tracemalloc.start()
    start = perf_counter()
    try:
        result = _score(api, evaluate, split, coverage)
        return dict(result, wall_seconds=perf_counter() - start, peak_traced_bytes=tracemalloc.get_traced_memory()[1])
    finally:
        tracemalloc.stop()
