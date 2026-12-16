"""Original synthetic sequences; frozen bytes and labels, not evaluator results."""

from collections import Counter
from dataclasses import dataclass
from hashlib import sha256

TARGET = 95
CLASS = 'beacon_response_timing'
_CONTROLS = ('clean', 'warning', 'unsupported', 'stale', 'unapproved', 'verify', 'drift')
# (source identity, Phase 17 report version, authored light frame, scenario)
_ROWS = {
    'calibration': ((110, 1, 91, 'repair'), (112, 2, 98, 'repair'),
                    (114, 1, 95, 'clean'), (116, 2, 96, 'warning'), (118, 2, 95, 'unsupported'),
                    (120, 1, 99, 'stale'), (122, 2, 100, 'unapproved'),
                    (124, 1, 101, 'verify'), (126, 2, 102, 'drift')),
    'holdout': ((710, 2, 89, 'repair'), (712, 1, 103, 'repair'), (714, 1, 92, 'repair'),
                (716, 2, 97, 'repair'), (718, 1, 93, 'repair'), (720, 2, 105, 'repair'),
                (722, 2, 87, 'repair'), (724, 1, 106, 'repair'), (726, 2, 90, 'repair'),
                (728, 1, 104, 'repair'), (730, 1, 88, 'repair'), (732, 2, 107, 'repair'),
                (734, 2, 95, 'clean'), (736, 1, 94, 'warning'), (738, 1, 95, 'unsupported'),
                (740, 2, 101, 'stale'), (742, 1, 90, 'unapproved'),
                (744, 2, 99, 'verify'), (746, 1, 92, 'drift')),
}
FROZEN = {
    'calibration': 'df224b5497d6a2e542e4f29672b6e8809d0a24a370e797e9059a019ba30df0c5',
    'holdout': '8fd0dca4bffb61548e106fd29dc5e35926807d433ec39667a013c8831db57573',
}


@dataclass(frozen=True)
class Case:
    mode: str
    schema: int
    old: int
    snapshot: bytes
    expected: bytes
    alternate: bytes
    mismatches: tuple


def digest(data):
    return sha256(data).hexdigest()


def cases(split):
    for scene, schema, old, mode in _ROWS[split]:
        def authored(identity, frame):
            fault = 'boot' if mode == 'unsupported' else 'none'
            return f'phase19/v1\nscene={identity}\nschema={schema}\nbeacon={frame}\nfault={fault}\n'.encode('ascii')

        target = old if mode in ('clean', 'warning', 'unsupported') else TARGET
        yield Case(mode, schema, old, authored(scene, old), authored(scene, target),
                   authored(scene + 1, target if mode == 'drift' else old),
                   tuple(range(min(old, TARGET), max(old, TARGET))))


def fingerprint(split):
    entries = (repr((case.mode, case.schema, case.old, case.snapshot, case.expected,
                     case.alternate, case.mismatches)) for case in cases(split))
    return digest('\n'.join((CLASS, *entries)).encode('ascii'))


def verify(split):
    actual = fingerprint(split)
    if actual != FROZEN[split]:
        raise ValueError(f'{split} fixture fingerprint mismatch: {actual}')
    sources = [row[0] + offset for rows in _ROWS.values() for row in rows for offset in (0, 1)]
    positives = [case for case in cases(split) if case.mode == 'repair']
    counts = Counter(case.mode for case in cases(split))
    if (len(sources) != len(set(sources)) or set(counts) != {'repair', *_CONTROLS}
            or any(len(case.mismatches) < 2 or case.snapshot == case.expected for case in positives)
            or {case.schema for case in positives} != {1, 2}
            or {case.old < TARGET for case in positives} != {False, True}
            or (split == 'holdout' and len(positives) < 10)):
        raise ValueError('Incomplete or overlapping phase19 fixture coverage')
    return dict(counts)
