"""Local synthetic authored-input tests, not independent holdout evidence."""

import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import FrozenInstanceError, replace
from hashlib import sha256
from io import StringIO
from unittest.mock import Mock

from benchmarks.phase17 import reference as ref
from quality_engine.autofix import apply, propose, undo
from quality_engine.cinematic import evaluate


def authored(frame, version=1, *, drift=False):
    # Deliberate whitespace also proves undo does not reconstruct the base.
    return (json.dumps(dict(light=frame, version=version, drift=drift), indent=2) + '\n').encode()


def measure(report):
    report['metrics'] = ref.measure(report['samples'])
    if report['schema_version'] == 2:
        report['metrics'].update(ref.measure_comparison(report['samples']))


class SyntheticAdapter:
    def light_frame(self, snapshot):
        return json.loads(snapshot)['light']

    def set_light_frame(self, snapshot, target_frame):
        scene = json.loads(snapshot)
        return authored(target_frame, scene['version'], drift=scene['drift'])

    def inspect(self, snapshot):
        scene = json.loads(snapshot)
        version = scene['version']
        samples = [
            dict(frame=frame, camera=shot, hero=[.1, .2, .8, .8, 1, 2],
                 left=[.04 if frame == 2 and scene['drift'] else 0, 0, 0], right=[0, 0, 0],
                 console=[0, 0, 0], beacon=[0, 0, 1], hand_distance=.01,
                 lit=frame >= scene['light'])
            for frame, shot in ref.ROLES.items()
        ]
        if version == 2:
            for sample in samples:
                sample.update(beacon_bounds=[.1, 0, 1, 1, 1, 2], pad_gap=.01,
                              pad_z=0 if sample['frame'] == ref.PRESS else 1)
        report = dict(schema_version=version, shots=[list(shot) for shot in ref.SHOTS],
                      samples=samples, source=dict(script=ref.SOURCE, variant=ref.VARIANTS[version - 1],
                                                   fps=ref.FPS, size=list(ref.SIZE),
                                                   blender='synthetic', build='local-test'))
        measure(report)
        return report


class AutoFixTest(unittest.TestCase):
    def setUp(self):
        self.adapter = SyntheticAdapter()
        self.base = authored(98)
        stdout = self.enterContext(redirect_stdout(StringIO()))
        stderr = self.enterContext(redirect_stderr(StringIO()))
        self.addCleanup(lambda: self.assertEqual((stdout.getvalue(), stderr.getvalue()), ('', '')))

    def preview(self, snapshot=None):
        return propose(self.base if snapshot is None else snapshot, self.adapter, expected_frame=95)

    def approve(self, proposal, snapshot=None):
        return apply(self.base if snapshot is None else snapshot, proposal, self.adapter,
                     approved_preview_id=proposal.preview_id)

    def test_preview_is_deterministic_frozen_and_binds_the_one_setting(self):
        self.adapter.set_light_frame = Mock(wraps=self.adapter.set_light_frame)
        preview = self.preview()
        self.adapter.set_light_frame.assert_called_once_with(self.base, 95)
        self.assertEqual(self.base, authored(98))
        self.assertEqual(preview, self.preview())
        self.assertEqual((preview.before_hash, preview.after_hash),
                         (sha256(self.base).hexdigest(), sha256(authored(95)).hexdigest()))
        self.assertEqual((preview.old_frame, preview.new_frame), (98, 95))
        self.assertEqual(preview.diff, '-light_frame = 98\n+light_frame = 95\n')
        self.assertEqual(preview.affected_frames, (95, 96, 97))
        self.assertIs(type(preview.findings), tuple)
        finding_id, = preview.findings
        self.assertRegex(finding_id, r'^[0-9a-f]{64}$')
        self.assertRegex(preview.preview_id, r'^[0-9a-f]{64}$')
        with self.assertRaises(FrozenInstanceError):
            preview.new_frame = 96

    def test_preview_binds_both_bytes_even_when_reports_and_setting_diff_match(self):
        preview = self.preview()
        self.assertNotEqual(preview.preview_id, self.preview(self.base + b' ').preview_id)
        original_set = self.adapter.set_light_frame
        self.adapter.set_light_frame = lambda snapshot, target: original_set(snapshot, target) + b' '
        different = self.preview()
        self.assertEqual((different.before_hash, different.findings, different.diff),
                         (preview.before_hash, preview.findings, preview.diff))
        self.assertNotEqual(different.after_hash, preview.after_hash)
        self.assertNotEqual(different.preview_id, preview.preview_id)
        with self.assertRaises(ValueError):
            self.approve(preview)
        self.assertEqual(self.base, authored(98))

    def test_apply_v1_v2_rechecks_all_findings_and_undo_is_exact(self):
        for frame, version in ((1, 1), (92, 1), (110, 2), (145, 2)):
            with self.subTest(frame=frame, version=version):
                base = authored(frame, version, drift=True)
                before = evaluate(self.adapter.inspect(base))
                preview = self.preview(base)
                self.assertIsNotNone(preview)
                inspect = Mock(wraps=self.adapter.inspect)
                adapter = Mock(wraps=self.adapter)
                adapter.inspect = inspect
                revision = apply(base, preview, adapter, approved_preview_id=preview.preview_id)
                self.assertEqual([call.args for call in inspect.call_args_list], [(base,), (revision.after,)])
                self.assertEqual(revision.before, base)
                self.assertEqual(revision.after, authored(95, version, drift=True))
                self.assertEqual((revision.preview_id, revision.before_hash, revision.after_hash),
                                 (preview.preview_id, preview.before_hash, preview.after_hash))
                self.assertEqual(evaluate(self.adapter.inspect(revision.after))['findings'],
                                 [finding for finding in before['findings']
                                  if finding['code'] != 'response_timing'])
                self.assertEqual(evaluate(self.adapter.inspect(base)), before)
                self.assertEqual(undo(revision.after, revision), base)
                self.assertEqual(sha256(undo(revision.after, revision)).hexdigest(), revision.before_hash)
                with self.assertRaises(FrozenInstanceError):
                    revision.after = base

    def test_decline_stale_base_and_bad_approval_do_not_call_adapter(self):
        preview = self.preview()
        adapter = Mock(wraps=self.adapter)
        for snapshot, approval in [(self.base, None), (self.base, False), (self.base, ''), (self.base, 'other'),
                                   (self.base + b' ', preview.preview_id)]:
            with self.subTest(snapshot=snapshot, approval=approval):
                with self.assertRaises(ValueError):
                    apply(snapshot, preview, adapter, approved_preview_id=approval)
        with self.assertRaises(TypeError):
            apply(self.base, preview, adapter)
        self.assertEqual(adapter.mock_calls, [])
        self.assertEqual(self.base, authored(98))

    def test_tampered_preview_fields_are_refused_even_with_original_id(self):
        preview = self.preview()
        changes = [
            {'before_hash': '0' * 64}, {'after_hash': '0' * 64}, {'old_frame': 97}, {'old_frame': 98.0},
            {'new_frame': 96}, {'findings': ()}, {'affected_frames': (95, 96)},
            {'diff': 'arbitrary edit'}, {'preview_id': '0' * 64},
        ]
        for change in changes:
            with self.subTest(change=change):
                with self.assertRaises(ValueError):
                    apply(self.base, replace(preview, **change), self.adapter,
                          approved_preview_id=preview.preview_id)
        self.assertEqual(self.base, authored(98))

    def test_repeat_rejects_replay_on_new_base_and_undo_refuses_drift(self):
        preview = self.preview()
        revision = self.approve(preview)
        self.assertEqual(self.approve(preview), revision)
        self.assertIsNone(self.preview(revision.after))
        with self.assertRaises(ValueError):
            self.approve(preview, revision.after)
        for current in (revision.before, revision.after + b' ', bytearray(revision.after)):
            with self.subTest(current=current):
                with self.assertRaises(ValueError):
                    undo(current, revision)
        with self.assertRaises(ValueError):
            undo(revision.after, replace(revision, before=b'tampered'))
        with self.assertRaises(ValueError):
            undo(revision.after, replace(revision, after_hash='0' * 64))
        self.assertEqual(undo(revision.after, revision), self.base)

    def test_clean_warning_only_unsupported_and_missing_intent_abstain(self):
        self.adapter.set_light_frame = Mock(side_effect=AssertionError('setter called during abstention'))
        for snapshot, expected_frame in [(authored(95), 95), (authored(94), 95), (authored(96), 95),
                                         (authored(95, drift=True), 95), (authored(94, drift=True), 95),
                                         (self.base, None), (self.base, 94), (self.base, 95.0)]:
            with self.subTest(snapshot=snapshot, expected_frame=expected_frame):
                self.assertIsNone(propose(snapshot, self.adapter, expected_frame=expected_frame))
        self.adapter.set_light_frame.assert_not_called()

    def test_pad_press_blocker_is_not_beacon_intent(self):
        base = authored(95, 2)
        inspect = self.adapter.inspect
        def late_press(snapshot):
            report = inspect(snapshot)
            report['samples'][93]['pad_z'] = 1
            report['samples'][96]['pad_z'] = 0
            measure(report)
            return report
        self.adapter.inspect = late_press
        self.adapter.set_light_frame = Mock()
        self.assertEqual(evaluate(late_press(base))['status'], 'blocked')
        self.assertIsNone(self.preview(base))
        self.adapter.set_light_frame.assert_not_called()

    def test_unknown_base_evidence_or_ambiguous_authorship_abstains(self):
        inspect = self.adapter.inspect
        self.adapter.set_light_frame = Mock()
        for change in (
            lambda report: report.update(schema_version=3),
            lambda report: report.pop('metrics'),
            lambda report: report['source'].update(script='unsupported'),
            lambda report: report['samples'][5].update(lit=True),
            lambda report: [sample.update(left=None) for sample in report['samples']],
        ):
            with self.subTest(change=change):
                def altered(snapshot):
                    report = inspect(snapshot)
                    change(report)
                    return report
                self.adapter.inspect = altered
                self.assertIsNone(self.preview())
        self.adapter.inspect = inspect
        self.adapter.light_frame = lambda snapshot: 97
        self.assertIsNone(self.preview())
        self.adapter.set_light_frame.assert_not_called()

    def test_mutable_snapshots_are_refused_before_adapter_calls(self):
        preview = self.preview()
        adapter = Mock(wraps=self.adapter)
        for snapshot in (bytearray(self.base), memoryview(self.base), self.base.decode()):
            with self.subTest(snapshot=snapshot):
                with self.assertRaises(ValueError):
                    propose(snapshot, adapter, expected_frame=95)
                with self.assertRaises(ValueError):
                    apply(snapshot, preview, adapter, approved_preview_id=preview.preview_id)
        self.assertEqual(adapter.mock_calls, [])

    def test_apply_refuses_drift_in_any_unrelated_evidence_even_without_new_findings(self):
        preview = self.preview()
        inspect = self.adapter.inspect
        for change in (
            lambda report: report['samples'][0].update(hand_distance=.02),
            lambda report: report['samples'][0].update(hero=[.2, .2, .8, .8, 1, 2]),
            lambda report: report['samples'][0].update(hero=[.1, .2, .8, .8, 1.0, 2]),
            lambda report: report['source'].update(build='different acquisition'),
            lambda report: report.update(extra={'different': 'metadata'}),
        ):
            with self.subTest(change=change):
                def altered(snapshot):
                    report = inspect(snapshot)
                    if snapshot != self.base:
                        change(report)
                        measure(report)
                    return report
                self.adapter.inspect = altered
                with self.assertRaises(ValueError):
                    self.approve(preview)
                with self.assertRaises(ValueError):
                    self.preview()
                self.assertEqual(self.base, authored(98))
        self.adapter.inspect = inspect
        self.assertEqual(self.approve(preview).after, authored(95))

    def test_apply_reports_an_unrelated_new_blocker_and_returns_no_revision(self):
        preview = self.preview()
        inspect = self.adapter.inspect

        def candidate_with_planted_drift(snapshot):
            report = inspect(snapshot)
            if snapshot != self.base:
                report['samples'][1].update(left=[.04, 0, 0])
                measure(report)
            return report

        self.adapter.inspect = candidate_with_planted_drift
        with self.assertRaisesRegex(ValueError, '^AutoFix candidate introduced blockers: planted_drift$'):
            self.approve(preview)
        self.assertEqual(self.base, authored(98))

    def test_apply_rejects_between_phase_evidence_drift_on_same_bytes(self):
        preview = self.preview()
        inspect = self.adapter.inspect
        def both_changed(snapshot):
            report = inspect(snapshot)
            report['source']['build'] = 'different acquisition'
            return report
        self.adapter.inspect = both_changed
        different = self.preview()
        self.assertEqual((different.before_hash, different.after_hash, different.findings, different.diff),
                         (preview.before_hash, preview.after_hash, preview.findings, preview.diff))
        self.assertNotEqual(different.preview_id, preview.preview_id)
        with self.assertRaises(ValueError):
            self.approve(preview)
        self.assertEqual(self.base, authored(98))

    def test_candidate_must_change_bytes_and_real_observations_to_authored_intent(self):
        preview = self.preview()
        original_set, inspect = self.adapter.set_light_frame, self.adapter.inspect
        for bad_candidate in (self.base, authored(97), bytearray(authored(95)), None):
            with self.subTest(candidate=bad_candidate):
                self.adapter.set_light_frame = lambda snapshot, target: bad_candidate
                with self.assertRaises(ValueError):
                    self.approve(preview)
        self.adapter.set_light_frame = original_set
        for report in (inspect(self.base), {'schema_version': 2}, None):
            with self.subTest(report=None if report is None else report['schema_version']):
                self.adapter.inspect = lambda snapshot: inspect(snapshot) if snapshot == self.base else report
                with self.assertRaises(ValueError):
                    self.approve(preview)
        self.assertEqual(self.base, authored(98))

    def test_apply_failure_or_interruption_does_not_return_a_partial_revision(self):
        preview = self.preview()
        inspect = self.adapter.inspect
        for failure, expected in ((RuntimeError('adapter failed'), ValueError),
                                  (KeyboardInterrupt(), KeyboardInterrupt)):
            with self.subTest(failure=failure):
                def interrupted(snapshot):
                    if snapshot != self.base:
                        raise failure
                    return inspect(snapshot)
                self.adapter.inspect = interrupted
                with self.assertRaises(expected):
                    self.approve(preview)
                self.assertEqual(self.base, authored(98))
        self.adapter.inspect = inspect
        self.assertEqual(self.approve(preview).after, authored(95))
