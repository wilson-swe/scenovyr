from dataclasses import dataclass, replace
import unittest
from unittest.mock import patch

from benchmarks.phase19 import fixtures, scorer
from benchmarks.phase19.adapter import Adapter


@dataclass(frozen=True)
class Preview:
    preview_id: str
    before_hash: str
    after_hash: str
    old_frame: int
    new_frame: int
    findings: tuple


@dataclass(frozen=True)
class Revision:
    before: bytes
    after: bytes
    preview_id: str
    before_hash: str
    after_hash: str


class Stub:
    def propose(self, snapshot, adapter, *, expected_frame):
        old = adapter.light_frame(snapshot)
        if expected_frame != 95 or abs(old - 95) < 2:
            return None
        before = fixtures.digest(snapshot)
        after = fixtures.digest(adapter.set_light_frame(snapshot, 95))
        return Preview(before + after, before, after, old, 95, ('stub-beacon-finding',))

    def apply(self, snapshot, proposal, adapter, *, approved_preview_id):
        if proposal != self.propose(snapshot, adapter, expected_frame=95) or (
            approved_preview_id != proposal.preview_id
        ):
            raise ValueError('not approved for this snapshot')
        after = adapter.set_light_frame(snapshot, 95)
        if any(cut['console_step_m'] for cut in adapter.inspect(after)['metrics']['cuts']):
            raise ValueError('unrelated evidence changed')
        return Revision(snapshot, after, proposal.preview_id, proposal.before_hash, proposal.after_hash)

    def undo(self, current, revision):
        if current != revision.after:
            raise ValueError('drift')
        return revision.before


def evaluator(report):
    frames = report['metrics']['beacon_state_mismatch_frames']
    if not frames:
        return {'status': 'clear', 'findings': []}
    finding = dict(code='response_timing', severity='blocker', shot='activate',
                   start_frame=frames[0], end_frame=frames[-1], evidence={'signal': 'beacon'})
    return {'status': 'blocked', 'findings': [finding]}


class BenchmarkTests(unittest.TestCase):
    def test_frozen_structure_without_running_holdout(self):
        summary = fixtures.verify('holdout')
        self.assertGreaterEqual(summary['repair'], 10)
        self.assertEqual(set(summary), set(fixtures.verify('calibration')))
        for control in ('clean', 'warning', 'unsupported', 'stale', 'unapproved', 'verify', 'drift'):
            self.assertGreater(summary[control], 0)

    def test_adapter_derives_calibration_reports_from_authored_bytes(self):
        adapter = Adapter()
        for case in fixtures.cases('calibration'):
            self.assertEqual(adapter.light_frame(case.snapshot), case.old)
            report = adapter.inspect(case.snapshot)
            self.assertEqual(report['schema_version'], case.schema)
            self.assertEqual(report['metrics']['beacon_state_mismatch_frames'], list(case.mismatches))
            if case.mode == 'repair':
                self.assertEqual(adapter.set_light_frame(case.snapshot, 95), case.expected)
                with self.assertRaisesRegex(ValueError, '^Only locked beacon frame 95 is supported$'):
                    adapter.set_light_frame(case.snapshot, 96)
            elif case.mode == 'unsupported':
                self.assertEqual(report['metrics']['feet']['left']['max_drift_m'], .05)

    def test_hash_mismatch_stops_before_api_or_evaluator(self):
        with patch.dict(fixtures.FROZEN, calibration='wrong'):
            with self.assertRaisesRegex(ValueError, r'^calibration fixture fingerprint mismatch: [0-9a-f]{64}$'):
                scorer.run(None, lambda _: self.fail('evaluated unverified fixtures'))

    def test_calibration_stub_resolves_and_passes_independent_gates(self):
        result = scorer.run(Stub(), evaluator)
        self.assertEqual(result['repair']['resolved'], 2)
        self.assertEqual(result['repair']['misses'], 0)
        self.assertEqual(result['gates'], dict(resolution=True, no_new_blockers=True,
                                             refusal=True, undo=True, preservation=True))
        self.assertEqual(result['undo'], {'exact': 2, 'attempted': 2})
        self.assertFalse(result['passed'])  # Calibration never qualifies for acceptance.

    def test_abstention_and_missing_revision_are_misses(self):
        class Missing(Stub):
            def propose(self, snapshot, adapter, *, expected_frame):
                if adapter.light_frame(snapshot) < 95:
                    return None
                return super().propose(snapshot, adapter, expected_frame=expected_frame)

            def apply(self, snapshot, proposal, adapter, *, approved_preview_id):
                super().apply(snapshot, proposal, adapter, approved_preview_id=approved_preview_id)
                return None

        result = scorer.run(Missing(), evaluator)
        self.assertEqual(result['repair'], dict(eligible=2, resolved=0, misses=2,
                                               abstained=1, failures=1))
        self.assertFalse(result['gates']['resolution'])
        self.assertFalse(result['gates']['undo'])  # No successful undo is not a pass.

    def test_preservation_exact_undo_and_drift_are_not_resolution(self):
        class Wrong(Stub):
            def apply(self, *args, **kwargs):
                return replace(super().apply(*args, **kwargs), before_hash='wrong')

            def undo(self, current, revision):
                return revision.before + b'\n' if current == revision.after else revision.before

        result = scorer.run(Wrong(), evaluator)
        self.assertEqual(result['repair']['resolved'], 2)
        self.assertEqual(result['undo'], dict(exact=0, attempted=2))
        self.assertFalse(result['gates']['undo'])
        self.assertFalse(result['gates']['preservation'])
        self.assertFalse(result['refusals']['drift'])

    def test_unrelated_blocker_is_counted_at_full_finding_granularity(self):
        def extra(report):
            result = evaluator(report)
            finding = dict(code='prop_jump', severity='blocker', shot='resolve',
                           start_frame=109, end_frame=109, evidence={'prop': 'console'})
            result['status'] = 'blocked'
            result['findings'] += [finding] * (1 if result['findings'] else 2)
            return result

        result = scorer.run(Stub(), extra)
        self.assertEqual(result['repair']['resolved'], 2)
        self.assertEqual(result['new_blockers'], 2)
        self.assertFalse(result['gates']['no_new_blockers'])

    def test_wrong_candidate_and_missing_evidence_are_not_success(self):
        class Wrong(Stub):
            def apply(self, *args, **kwargs):
                revision = super().apply(*args, **kwargs)
                return replace(revision, after=revision.before, after_hash=revision.before_hash)

        result = scorer.run(Wrong(), evaluator)
        self.assertEqual(result['repair']['misses'], 2)
        self.assertFalse(result['gates']['preservation'])
        result = scorer.run(Stub(), lambda _: None)
        self.assertEqual(result['repair']['misses'], 2)
        self.assertFalse(result['gates']['no_new_blockers'])
        self.assertEqual(result['unverified_candidates'], 2)

    def test_apply_must_refuse_unapproved_and_inspect_failed_candidate(self):
        class Wrong(Stub):
            def apply(self, snapshot, proposal, adapter, *, approved_preview_id):
                if getattr(adapter, 'armed', False):
                    raise ValueError('did not inspect the candidate')
                return super().apply(snapshot, proposal, adapter, approved_preview_id=proposal.preview_id)

        result = scorer.run(Wrong(), evaluator)
        self.assertFalse(result['refusals']['verify'])
        self.assertFalse(result['refusals']['unapproved'])
        self.assertFalse(result['gates']['refusal'])
