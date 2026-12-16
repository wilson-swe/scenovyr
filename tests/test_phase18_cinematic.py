"""Synthetic behavior fixtures; not cinematic quality or holdout labels."""

import json
import math
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO

from benchmarks.phase17 import reference as ref
from quality_engine.cinematic import evaluate


def fixture(version=1):
    samples = [
        dict(frame=frame, camera=shot, hero=[-.1, .2, .8, .8, 1, 2],
             left=[0, 0, 0], right=[0, 0, 0],
             console=[0, 0, 0], beacon=[0, 0, 1],
             hand_distance=.01, lit=frame >= ref.LIGHT)
        for frame, shot in ref.ROLES.items()
    ]
    if version == 2:
        for sample in samples:
            sample.update(beacon_bounds=[-.1, 0, 1, 1, 1, 2], pad_gap=.01,
                          pad_z=0 if sample['frame'] == ref.PRESS else 1)
    return dict(schema_version=version, shots=[list(shot) for shot in ref.SHOTS], samples=samples,
                source=dict(script=ref.SOURCE, variant=ref.VARIANTS[version - 1], fps=ref.FPS,
                            size=list(ref.SIZE), blender='4.5.0', build='test-fixture'))


def measured(report):
    samples = report['samples']
    report['metrics'] = ref.measure(samples)
    if report['schema_version'] == 2:
        report['metrics'].update(ref.measure_comparison(samples))
    return report


class CinematicTest(unittest.TestCase):
    def check_report(self, report, status):
        before = json.dumps(report)
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            result = evaluate(report)
            self.assertEqual(json.dumps(evaluate(report), allow_nan=False),
                             json.dumps(result, allow_nan=False))
        self.assertEqual((stdout.getvalue(), stderr.getvalue()), ('', ''))
        self.assertEqual(json.dumps(report), before)
        self.assertEqual(result.keys(), {'schema_version', 'status', 'findings'})
        self.assertEqual(result['schema_version'], 1)
        self.assertEqual(result['status'], status)
        for finding in result['findings']:
            self.assertEqual(finding.keys(), {'code', 'severity', 'shot', 'start_frame',
                                              'end_frame', 'evidence', 'uncertainty', 'reason'})
            self.assertTrue(finding['reason'])
            self.assertTrue(finding['uncertainty'])
        return result['findings']

    def check_finding(self, finding, code, severity, shot, interval, value, units, thresholds, **context):
        self.assertEqual((finding['code'], finding['severity'], finding['shot']), (code, severity, shot))
        self.assertEqual((finding['start_frame'], finding['end_frame']), interval)
        self.assertEqual(finding['evidence'], dict(value=value, units=units,
                                                   thresholds=thresholds, **context))

    def test_clean_v1_and_v2_ignore_projection_context(self):
        for version in (1, 2):
            with self.subTest(version=version):
                self.assertEqual(self.check_report(measured(fixture(version)), 'clear'), [])

    def test_drift_reports_one_peak_per_segment_with_peak_shot(self):
        report = fixture()
        samples = report['samples']
        for frame, point in [(2, [.005, 0, 8]), (3, None), (4, [1, 0, 0]), (5, [1.02, 0, 0]),
                             (6, [1.02, 0, 0]), (7, None)]:
            samples[frame - 1]['left'] = point
        samples[30]['left'] = [.021, 0, 0]
        samples[31]['left'] = [.021, 0, 0]
        warning, blocker = self.check_report(measured(report), 'blocked')
        for finding, severity, shot, interval, value, peak in [
            (warning, 'warning', 'establish', (4, 6), .02, 5),
            (blocker, 'blocker', 'cross', (8, 144), .021, 31),
        ]:
            self.check_finding(finding, 'planted_drift', severity, shot, interval, value, 'm',
                               dict(warning=.005, blocker=.02), foot='left', peak_frame=peak)

    def test_cut_steps_are_per_prop_at_incoming_frame(self):
        report = fixture()
        for sample in report['samples']:
            if sample['frame'] >= 31:
                sample['console'][0] = .005 if sample['frame'] < 61 else .025
            if sample['frame'] >= 61:
                sample['beacon'][0] = .021
        warning, blocker = self.check_report(measured(report), 'blocked')
        for finding, prop, severity, value in [(warning, 'console', 'warning', .02),
                                               (blocker, 'beacon', 'blocker', .021)]:
            self.check_finding(finding, 'prop_jump', severity, 'arrive', (61, 61), value, 'm',
                               dict(warning=.005, blocker=.02), prop=prop, previous_frame=60)

    def test_mismatch_intervals_split_at_cuts_and_after_gaps(self):
        report = fixture()
        for frame in (94, 96, 108, 109, 110):
            report['samples'][frame - 1]['lit'] = frame < ref.LIGHT
        findings = self.check_report(measured(report), 'blocked')
        expected = [('activate', 94, 94), ('activate', 96, 96), ('activate', 108, 108), ('resolve', 109, 110)]
        self.assertEqual(len(findings), len(expected))
        for finding, (shot, first, last) in zip(findings, expected):
            self.check_finding(finding, 'response_timing', 'blocker' if last > first else 'warning',
                               shot, (first, last), last - first + 1, 'frame',
                               dict(warning=0, blocker=1), signal='beacon')

    def test_v2_press_offset_classifies_early_and_late(self):
        for frame, status, severity in [(93, 'warning', 'warning'), (96, 'blocked', 'blocker')]:
            with self.subTest(frame=frame):
                report = fixture(2)
                report['samples'][ref.PRESS - 1]['pad_z'] = 1
                report['samples'][frame - 1]['pad_z'] = 0
                finding, = self.check_report(measured(report), status)
                self.check_finding(finding, 'response_timing', severity, 'activate',
                                   tuple(sorted((frame, ref.PRESS))), abs(frame - ref.PRESS),
                                   'frame', dict(warning=0, blocker=1), signal='pad_press',
                                   expected_frame=ref.PRESS, observed_frame=frame)

    def test_invalid_or_inconsistent_phase17_evidence_never_clears(self):
        changes = [
            lambda r: r.pop('metrics'), lambda r: r['samples'].pop(),
            lambda r: r.update(schema_version=True),
            lambda r: r['shots'][0].__setitem__(1, True),
            lambda r: r['source'].update(size=[640., 360]),
            lambda r: r['source'].update(fps=24.0),
            lambda r: r['source'].update(blender=True),
            lambda r: r['source'].update(build=' '),
            lambda r: r['source'].update(variant='cinematic'),
            lambda r: r['samples'][0].update(console=[math.nan, 0, 0]),
            lambda r: r['samples'][0].update(left=[10**400, 0, 0]),
            lambda r: r['metrics']['feet']['left'].update(max_drift_m=False),
            lambda r: r['metrics']['cuts'][0].update(beacon_step_m=math.inf),
            lambda r: r['samples'][30].update(console=[.1, 0, 0]),
        ]
        for index, change in enumerate(changes):
            with self.subTest(change=index):
                report = measured(fixture())
                change(report)
                self.check_insufficient(report)
        self.check_insufficient(None)
        report = measured(fixture(2))
        del report['samples'][0]['pad_z']
        self.check_insufficient(report)

    def check_insufficient(self, report):
        finding, = self.check_report(report, 'insufficient_evidence')
        self.assertEqual((finding['code'], finding['severity'], finding['shot'],
                          finding['start_frame'], finding['end_frame']),
                         ('insufficient_evidence', 'warning', None, None, None))

    def test_no_usable_observations_cannot_clear(self):
        report = fixture()
        for sample in report['samples'][1:]:
            sample['left'] = None
        self.check_insufficient(measured(report))
        report = fixture(2)
        for sample in report['samples']:
            sample['pad_z'] = 1
        self.check_insufficient(measured(report))
