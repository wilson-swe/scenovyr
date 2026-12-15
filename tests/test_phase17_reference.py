import copy
import math
import unittest

from benchmarks.phase17.reference import FPS, SHOTS, measure, validate_timeline
from benchmarks.phase17 import reference


EXPECTED = (
    ('establish', 1, 30), ('cross', 31, 60), ('arrive', 61, 84),
    ('activate', 85, 108), ('resolve', 109, 144),
)


class ReferenceTest(unittest.TestCase):
    def test_locked_five_shot_timeline(self):
        self.assertEqual(FPS, 24)
        self.assertEqual(SHOTS, EXPECTED)
        self.assertIsNone(validate_timeline(EXPECTED))

    def test_invalid_timelines(self):
        for shots in (EXPECTED[:-1], EXPECTED + (('extra', 145, 150),),
                      (('establish', 1, 29),) + EXPECTED[1:],
                      (('establish', 1, 31),) + EXPECTED[1:],
                      (('cross', 1, 30),) + EXPECTED[1:],
                      EXPECTED[:-1] + (('resolve', 109, 200),)):
            with self.subTest(shots=shots), self.assertRaises(ValueError):
                validate_timeline(shots)

    def samples(self):
        return [dict(frame=f, camera=role, hero=[.25, .25, .75, .75, 1, 2],
                     left=[0, 0, 0] if f != 3 else None, right=[0, 0, 0],
                     console=[0, 0, 0], beacon=[1, 0, 0],
                     hand_distance=.05 if f == 94 else 1, lit=f >= 95)
                for role, first, last in EXPECTED for f in range(first, last + 1)]

    def test_evaluated_metrics_and_cut_reset_behavior(self):
        samples = self.samples()
        samples[1]['left'] = [.03, .04, 10]  # Horizontal drift only.
        for sample in samples[3:]:
            sample['left'] = [10, 0, 0]  # New contact resets the anchor.
        samples[30].update(camera='establish', hero=[-.01, .25, .75, .75, 1, 2], console=[.2, 0, 0])
        samples[108]['hero'] = [.25, .25, .75, .75, -.1, 2]
        before = copy.deepcopy(samples)
        expected = {
            'feet': {'left': {'planted_frames': 143, 'max_drift_m': .05},
                     'right': {'planted_frames': 144, 'max_drift_m': 0}},
            'clipped_frames': dict(establish=[], cross=[31], arrive=[], activate=[], resolve=[109]),
            'camera_mismatch_frames': [31],
            'cuts': [dict(frame=f, console_step_m=.2 if f == 31 else 0, beacon_step_m=0) for f in (31, 61, 85, 109)],
            'activation_hand_distance_m': .05,
            'beacon_transitions': [95],
            'beacon_state_mismatch_frames': [],
        }
        self.assertEqual(measure(samples), expected)
        self.assertEqual(measure(samples), expected)
        self.assertEqual(samples, before)
        samples[94]['lit'] = False
        self.assertEqual(measure(samples)['beacon_transitions'], [96])
        self.assertEqual(measure(samples)['beacon_state_mismatch_frames'], [95])

    def test_comparison_metrics_match_projected_pixels_and_surface_gap(self):
        samples = self.samples()
        for sample in samples:
            sample.update(beacon_bounds=[-.25, .25, .25, .75, 1, 2], pad_gap=.01,
                          pad_z=1 if 94 <= sample['frame'] <= 97 else 1.04, left=[.3, .4, 20])
        samples[93]['pad_gap'] = -.002  # Preserve the sign of penetration.
        before = copy.deepcopy(samples)
        self.assertEqual(reference.measure_comparison(samples), dict(
            settled_boot_span_m=.5, reveal_beacon_bounds_px2=28800,
            activation_pad_gap_m=-.002, pad_press_frame=94,
        ))
        self.assertEqual(samples, before)

    def test_comparison_rejects_unplanted_resolve_and_invalid_projection(self):
        for patch in (dict(left=None), dict(beacon_bounds=[.8, 0, .2, 1, 1, 2]),
                      dict(beacon_bounds=[0, 0, 1, 1, 0, 2]), dict(pad_gap=math.nan),
                      dict(pad_z=math.inf)):
            samples = self.samples()
            for sample in samples:
                sample.update(beacon_bounds=[0, 0, 1, 1, 1, 2], pad_gap=0, pad_z=1, left=[0, 0, 0])
            samples[108].update(patch)
            before = copy.deepcopy(samples)
            with self.subTest(patch=patch), self.assertRaisesRegex(ValueError, 'frame 109'):
                reference.measure_comparison(samples)
            self.assertEqual(samples, before)

    def test_rejected_samples_are_not_mutated(self):
        for patch in (dict(frame=2), dict(left=[math.inf, 0, 0]), dict(hero=[.8, 0, .2, 1, 1, 2]),
                      dict(lit=1), dict(hand_distance=-1), dict(beacon=[0, 0])):
            samples = self.samples()
            samples[0].update(patch)
            before = copy.deepcopy(samples)
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                measure(samples)
            self.assertEqual(samples, before)
        with self.assertRaises(ValueError):
            measure(self.samples()[:-1])
