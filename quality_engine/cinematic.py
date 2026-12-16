"""Opt-in cinematic checks on locked Phase 17 evidence."""

import math
from itertools import groupby

from benchmarks.phase17 import reference as ref

_DISTANCE = ('m', .005, .02)
_TIMING = ('frame', 0, 1)


def _validate_json(value):
    kind = type(value)
    if value is None or kind in (str, bool):
        return
    if kind in (int, float) and math.isfinite(value):
        return
    if kind is list:
        for item in value:
            _validate_json(item)
        return
    if kind is dict and all(type(key) is str for key in value):
        for item in value.values():
            _validate_json(item)
        return
    raise ValueError('Expected finite JSON-shaped evidence')


def _matches(actual, expected):
    """Match the reference shape and types, not just Python numeric equality."""
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(_matches(actual[k], v) for k, v in expected.items())
    if isinstance(expected, list):
        return len(actual) == len(expected) and all(_matches(a, b) for a, b in zip(actual, expected))
    return actual == expected


def _validate(report):
    _validate_json(report)
    if not isinstance(report, dict):
        raise ValueError('Expected a Phase 17 report object')
    version = report['schema_version']
    variants = {ref.SCHEMA_VERSION: ref.VARIANTS[:1], ref.COMPARISON_SCHEMA_VERSION: ref.VARIANTS}
    if type(version) is not int or version not in variants:
        raise ValueError('Expected Phase 17 schema version 1 or 2')
    shots = report['shots']
    ref.validate_timeline(shots)
    if not _matches(shots, [list(shot) for shot in ref.SHOTS]):
        raise ValueError('Expected integer Phase 17 shot frame bounds')
    source = report['source']
    if (not isinstance(source, dict) or source.get('script') != ref.SOURCE
            or source.get('variant') not in variants[version]
            or not _matches(source.get('fps'), ref.FPS)
            or not _matches(source.get('size'), list(ref.SIZE))
            or any(not isinstance(source.get(key), str) or not source[key].strip()
                   for key in ('blender', 'build'))):
        raise ValueError('Unexpected Phase 17 source metadata')
    samples = report['samples']
    metrics = ref.measure(samples)
    if version == ref.COMPARISON_SCHEMA_VERSION:
        metrics.update(ref.measure_comparison(samples))
    _validate_json(metrics)  # Finite inputs can still overflow a derived distance.
    if not _matches(report['metrics'], metrics):
        raise ValueError('Reported metrics do not match Phase 17 sample measurements')
    return samples, metrics


def _insufficient(reason, **evidence):
    return dict(code='insufficient_evidence', severity='warning', shot=None,
                start_frame=None, end_frame=None, evidence=evidence,
                uncertainty='Unable to complete the affected check.', reason=reason)


def _add(findings, code, shot, first, last, value, policy, uncertainty, reason, **context):
    units, warning, blocker = policy
    if value > warning:
        findings.append(dict(
            code=code, severity='blocker' if value > blocker else 'warning', shot=shot,
            start_frame=first, end_frame=last,
            evidence=dict(value=value, units=units, thresholds=dict(warning=warning, blocker=blocker), **context),
            uncertainty=uncertainty, reason=reason,
        ))


def _planted(findings, samples):
    for foot in ref.FEET:
        observed = False
        for planted, run in groupby(samples, lambda sample: sample[foot] is not None):
            if not planted:
                continue
            observations = list(run)
            if len(observations) < 2:
                continue
            observed = True
            first, last = observations[0], observations[-1]
            anchor = first[foot][:2]
            # Use Phase 17 measurement precision and retain the earliest tied peak.
            drift, peak = max(
                ((round(math.dist(anchor, sample[foot][:2]), 6), sample['frame']) for sample in observations),
                key=lambda observation: observation[0],
            )
            _add(findings, 'planted_drift', ref.ROLES[peak], first['frame'], last['frame'], drift,
                 _DISTANCE, 'Depends on the supplied planted-contact annotation.',
                 'A planted foot moved horizontally from its contact anchor.', foot=foot, peak_frame=peak)
        if not observed:
            findings.append(_insufficient('No consecutive planted samples for this foot.', foot=foot))


def _cuts(findings, cuts):
    for cut in cuts:
        frame = cut['frame']
        for prop in ref.PROPS:
            _add(findings, 'prop_jump', ref.ROLES[frame], frame, frame, cut[f'{prop}_step_m'],
                 _DISTANCE, 'Transform evidence cannot distinguish an intended change from a continuity error.',
                 'A prop changed world position across the incoming cut.', prop=prop, previous_frame=frame - 1)


def _beacon(findings, frames):
    # Contiguous frame numbers share frame minus index; a cut also ends a run.
    for (shot, _), run in groupby(enumerate(frames), lambda pair: (ref.ROLES[pair[1]], pair[1] - pair[0])):
        mismatch = [frame for _, frame in run]
        _add(findings, 'response_timing', shot, mismatch[0], mismatch[-1], len(mismatch), _TIMING,
             'The check compares sampled light state to the locked cue, not perceived timing.',
             'Beacon light state disagreed with the Phase 17 cue.', signal='beacon')


def _press(findings, samples, observed):
    minimum = samples[observed - 1]['pad_z']
    if all(sample['pad_z'] == minimum for sample in samples):
        findings.append(_insufficient('Constant pad height does not identify a press.', signal='pad_press'))
        return
    first, last = sorted((ref.PRESS, observed))
    _add(findings, 'response_timing', ref.ROLES[observed], first, last, last - first, _TIMING,
         'The earliest height minimum is a proxy for pad press timing.',
         'The measured pad press was offset from the locked press frame.', signal='pad_press',
         expected_frame=ref.PRESS, observed_frame=observed)


def evaluate(report):
    """Return evidence-based findings; no generic report or preview policy is changed."""
    try:
        samples, metrics = _validate(report)
    except (KeyError, ValueError, OverflowError, RecursionError) as error:
        return dict(schema_version=1, status='insufficient_evidence',
                    findings=[_insufficient('Missing or invalid Phase 17 evidence.', detail=str(error))])

    findings = []
    _planted(findings, samples)
    _cuts(findings, metrics['cuts'])
    _beacon(findings, metrics['beacon_state_mismatch_frames'])
    if 'pad_press_frame' in metrics:
        _press(findings, samples, metrics['pad_press_frame'])
    if any(finding['severity'] == 'blocker' for finding in findings):
        status = 'blocked'
    elif any(finding['code'] == 'insufficient_evidence' for finding in findings):
        status = 'insufficient_evidence'
    else:
        status = 'warning' if findings else 'clear'
    return dict(schema_version=1, status=status, findings=findings)
