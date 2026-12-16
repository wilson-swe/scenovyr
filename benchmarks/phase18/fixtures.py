"""Original synthetic Phase 17 telemetry, not rendered media or human verdicts.

Locked to the five-shot reference at b6e24d9. Each seed defines one sequence
and its counterfactual. Intentional activation close-ups crop the hero; props
stay fixed across all camera cuts. The pad bottoms at 94 before light at 95.
Only the planted fault is labeled; subjective rubric axes are out of scope.
"""

import hashlib
import json
from random import Random

from benchmarks.phase17 import reference as ref

CODES = ('planted_drift', 'prop_jump', 'response_timing')
SEEDS = {'calibration': range(100, 106), 'holdout': range(700, 724)}
FROZEN = {
    'calibration': 'ffcafa5731280aef479e098d7f0e260fd2756fba0bb064b3aeb185180cba2e7c',
    'holdout': 'f99c1d7990a5f2e9669a95036cbe80a80938aa8721266233674760f67d5de3d7',
}


def _sequence(seed, index, inject):
    rng = Random(seed)
    code = CODES[index % 3]
    comparison = index % 2 == 1
    side, prop = rng.choice(ref.FEET), rng.choice(ref.PROPS)
    stance = rng.randrange(15, 30) / 100
    origin = rng.randrange(100, 300) / 100
    step = rng.randrange(21, 90) / 1000
    delay = rng.randrange(2, 8)
    press, light = ref.PRESS, ref.LIGHT
    if code == 'planted_drift':
        first = last = rng.randrange(111, 144)
        reason = f'{side} boot slips during settled stance'
    elif code == 'prop_jump':
        first = last = rng.choice(ref.SHOTS[1:])[1]
        reason = f'stationary {prop} displaced at incoming cut'
    elif comparison:
        first = ref.PRESS
        last = first + delay
        reason = 'pad bottoms after the beacon lights'
        if inject:
            press = last
    else:
        first = ref.LIGHT
        last = first + delay - 1
        reason = 'beacon remains dark after scheduled response'
        if inject:
            light = last + 1

    samples = []
    for frame, role in ref.ROLES.items():
        crop = -.2 if role == 'activate' else .1
        sample = dict(frame=frame, camera=role, hero=[crop, .1, .8, .9, 1, 3],
                      hand_distance=abs(frame - ref.PRESS) / 100, lit=frame >= light,
                      console=[origin, 0, 1], beacon=[origin, 0, 2],
                      left=[-stance, 0, 0], right=[stance, 0, 0])
        if comparison:
            sample.update(beacon_bounds=[.2, .3, .4, .5, 1, 2], pad_gap=0,
                          pad_z=.98 if frame == press else 1)
        if inject and code == 'planted_drift' and frame == first:
            sample[side][0] += step
        if inject and code == 'prop_jump' and frame >= first:
            sample[prop][0] += step
        samples.append(sample)

    metrics = ref.measure(samples)
    if comparison:
        metrics.update(ref.measure_comparison(samples))
    source = dict(script=ref.SOURCE, variant='cinematic' if comparison else 'baseline',
                  fps=ref.FPS, size=list(ref.SIZE), blender='synthetic', build='fixture-v1')
    report = dict(schema_version=2 if comparison else 1, source=source, samples=samples,
                  shots=list(map(list, ref.SHOTS)), metrics=metrics)
    label = dict(code=code, shot=ref.ROLES[first], start_frame=first, end_frame=last,
                 reason=reason) if inject else None
    return dict(seed=seed, label=label, report=report)


def cases(split):
    """Stream clean/fault pairs. Never send labels or seed to the detector."""
    for index, seed in enumerate(SEEDS[split]):
        for inject in (False, True):
            yield _sequence(seed, index, inject)


def fingerprint(split):
    """SHA-256 of canonical JSON lines, including seeds, labels and metrics."""
    digest = hashlib.sha256()
    for case in cases(split):
        line = json.dumps(case, sort_keys=True, separators=(',', ':'), allow_nan=False)
        digest.update((line + '\n').encode())
    return digest.hexdigest()
