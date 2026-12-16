"""Score an injected Phase 18 evaluator against frozen synthetic fixtures.

Pass criteria are fixed: holdout only, at least 20 clean and 20 defect
cases, and precision >= 90% and recall >= 80% both pooled and for each
declared blocking class. Synthetic scores are not human validation.
"""

from math import sqrt

from . import fixtures

_PRECISION = .90
_RECALL = .80
_MIN_CLEAN = 20
_MIN_DEFECTS = 20


def _rate(successes, total):
    """Return a proportion and descriptive 95% Wilson interval, if defined.

    Intervals do not account for dependence between paired synthetic cases.
    """
    if not total:
        return None, None
    rate = successes / total
    z = 1.959963984540054
    scale = 1 + z * z / total
    center = (rate + z * z / (2 * total)) / scale
    half = z * sqrt((rate * (1 - rate) + z * z / (4 * total)) / total) / scale
    return rate, (max(0., center - half), min(1., center + half))


def _counts():
    return dict(tp=0, fp=0, fn=0)


def _metrics(counts):
    tp, fp, fn = (counts[key] for key in ('tp', 'fp', 'fn'))
    precision, precision_ci95 = _rate(tp, tp + fp)
    recall, recall_ci95 = _rate(tp, tp + fn)
    return dict(counts, precision=precision, recall=recall,
                precision_ci95=precision_ci95, recall_ci95=recall_ci95)


def _overlaps(finding, label):
    if finding['code'] != label['code'] or finding['shot'] != label['shot']:
        return False
    start, end = finding['start_frame'], finding['end_frame']
    return max(start, label['start_frame']) <= min(end, label['end_frame'])


def _meets_thresholds(metrics):
    precision, recall = metrics['precision'], metrics['recall']
    return (precision is not None and precision >= _PRECISION
            and recall is not None and recall >= _RECALL)


def run(evaluate, split='calibration'):
    """Call evaluate(report) once per verified case and return an audit report.

    Each fixture has at most one label. The first blocker with the same class
    and shot and an inclusive frame overlap claims it; all other blockers
    (including duplicates and undeclared classes) count as false positives.
    Warnings never count. A label without a matching blocker is a miss, even
    if the evaluator abstained.
    """
    expected = fixtures.FROZEN[split]
    actual = fixtures.fingerprint(split)
    if actual != expected:
        raise ValueError(f'{split} fixture fingerprint mismatch')

    counts = {code: _counts() for code in fixtures.CODES}
    coverage_by_class = dict.fromkeys(fixtures.CODES, 0)
    clean = defects = abstentions = 0
    false_positives, false_negatives = [], []
    for case in fixtures.cases(split):
        label, seed = case['label'], case['seed']
        if label is None:
            clean += 1
        else:
            defects += 1
            coverage_by_class[label['code']] += 1
        result = evaluate(case['report'])
        abstained = result.get('status') == 'insufficient_evidence'
        abstentions += abstained
        matched = False
        for finding in result['findings']:
            if finding['severity'] != 'blocker':
                continue
            tally = counts.setdefault(finding['code'], _counts())
            if label is not None and not matched and _overlaps(finding, label):
                tally['tp'] += 1
                matched = True
            else:
                tally['fp'] += 1
                false_positives.append(dict(seed=seed, label=label, finding=finding))
        if label is not None and not matched:
            counts[label['code']]['fn'] += 1
            false_negatives.append(dict(seed=seed, label=label, abstained=abstained))

    pooled = _metrics({key: sum(tally[key] for tally in counts.values()) for key in _counts()})
    by_class = {code: _metrics(tally) for code, tally in counts.items()}
    sufficient = (clean >= _MIN_CLEAN and defects >= _MIN_DEFECTS
                  and all(coverage_by_class.values()))
    passed = (split == 'holdout' and sufficient and _meets_thresholds(pooled)
              and all(_meets_thresholds(by_class[code]) for code in fixtures.CODES))
    return dict(split=split, source='synthetic', fingerprint=actual, passed=passed,
                coverage=dict(clean=clean, defects=defects, by_class=coverage_by_class,
                              sufficient=sufficient),
                thresholds=dict(precision=_PRECISION, recall=_RECALL,
                                clean=_MIN_CLEAN, defects=_MIN_DEFECTS),
                pooled=pooled, by_class=by_class, abstentions=abstentions,
                examples=dict(false_positives=false_positives, false_negatives=false_negatives))
