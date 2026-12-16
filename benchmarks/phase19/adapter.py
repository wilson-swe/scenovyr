"""In-memory synthetic authored format for the locked Phase 17 timeline only."""

import re

from benchmarks.phase17 import reference as ref

from .fixtures import TARGET

_FORMAT = re.compile(rb'phase19/v1\nscene=([1-9][0-9]{2})\nschema=([12])\nbeacon=([0-9]{2,3})\nfault=(none|boot)\n')


def _parse(snapshot):
    match = _FORMAT.fullmatch(snapshot) if type(snapshot) is bytes else None
    if match is None or not 85 <= int(match[3]) <= 108 or match[3].startswith(b'0'):
        raise ValueError('Invalid synthetic Phase 19 authored bytes')
    return match


class Adapter:
    def light_frame(self, snapshot):
        return int(_parse(snapshot)[3])

    def set_light_frame(self, snapshot, target_frame):
        if type(target_frame) is not int or target_frame != TARGET:
            raise ValueError('Only locked beacon frame 95 is supported')
        first, last = _parse(snapshot).span(3)
        return snapshot[:first] + b'95' + snapshot[last:]

    def inspect(self, snapshot):
        return self._report(snapshot)

    def _report(self, snapshot, *, fail_candidate=False):
        scene, schema, light, fault = _parse(snapshot).groups()
        origin, span = int(scene) / 100, .15 + int(scene) % 10 / 100
        samples = []
        for frame, role in ref.ROLES.items():
            slip = .05 if fault == b'boot' and frame == 120 else 0
            jump = .06 if fail_candidate and frame >= 109 else 0
            sample = dict(frame=frame, camera=role, hero=[.1, .1, .8, .9, 1, 3],
                          hand_distance=abs(frame - 94) / 100, lit=frame >= int(light),
                          console=[origin + jump, 0, 1], beacon=[origin, 0, 2],
                          left=[-span + slip, 0, 0], right=[span, 0, 0])
            if schema == b'2':
                sample.update(beacon_bounds=[.2, .3, .4, .5, 1, 2], pad_gap=0,
                              pad_z=.98 if frame == 94 else 1)
            samples.append(sample)
        metrics = ref.measure(samples)
        if schema == b'2':
            metrics.update(ref.measure_comparison(samples))
        source = dict(script=ref.SOURCE, variant='cinematic' if schema == b'2' else 'baseline',
                      fps=ref.FPS, size=list(ref.SIZE), blender='synthetic', build='phase19-fixture-v1')
        return dict(schema_version=int(schema), source=source, shots=list(map(list, ref.SHOTS)),
                    samples=samples, metrics=metrics)


class VerificationFault(Adapter):
    """Fault injection: candidate-only unrelated console jump in otherwise valid evidence."""

    armed = seen = False

    def inspect(self, snapshot):
        fail = self.armed and self.light_frame(snapshot) == TARGET
        self.seen |= fail
        return self._report(snapshot, fail_candidate=fail)
