import unittest
from unittest.mock import patch

from benchmarks.phase17 import reference as ref
from benchmarks.phase18.fixtures import CODES, cases, fingerprint, FROZEN


class FixtureTests(unittest.TestCase):
    def test_frozen_source_disjoint_pairs(self):
        sources = set()
        for split in ('calibration', 'holdout'):
            self.assertEqual(fingerprint(split), FROZEN[split])
            seen = set()
            stream = iter(cases(split))
            for clean in stream:
                fault = next(stream)
                self.assertIsNone(clean['label'])
                self.assertEqual(clean['seed'], fault['seed'])
                self.assertNotIn(clean['seed'], sources)
                sources.add(clean['seed'])
                seen.add(fault['label']['code'])
                for case in (clean, fault):
                    report = case['report']
                    ref.validate_timeline(report['shots'])
                    metrics = ref.measure(report['samples'])
                    if report['schema_version'] == 2:
                        metrics.update(ref.measure_comparison(report['samples']))
                    self.assertEqual(metrics, report['metrics'])
            self.assertEqual(seen, set(CODES))
        self.assertGreaterEqual(len(sources) - len(list(cases('calibration'))) // 2, 20)

    def test_calibration_labels_locate_injected_fault(self):
        stream = iter(cases('calibration'))
        for clean in stream:
            fault = next(stream)
            label = fault['label']
            first = label['start_frame']
            self.assertEqual(label['shot'], ref.ROLES[first])
            self.assertNotEqual(clean['report']['samples'][first - 1],
                                fault['report']['samples'][first - 1])
            metrics = fault['report']['metrics']
            if label['code'] == 'planted_drift':
                self.assertGreater(max(f['max_drift_m'] for f in metrics['feet'].values()), .02)
            elif label['code'] == 'prop_jump':
                cut = next(c for c in metrics['cuts'] if c['frame'] == first)
                self.assertGreater(max(cut[p + '_step_m'] for p in ref.PROPS), .02)
            else:
                self.assertTrue(len(metrics['beacon_state_mismatch_frames']) > 1 or
                                abs(metrics['pad_press_frame'] - ref.PRESS) > 1)


class ScorerTests(unittest.TestCase):
    def test_hash_mismatch_prevents_evaluation(self):
        from benchmarks.phase18 import scorer

        with patch.object(scorer.fixtures, 'fingerprint', return_value='changed'):
            with self.assertRaisesRegex(ValueError, '^calibration fixture fingerprint mismatch$'):
                scorer.run(lambda _: self.fail('evaluated unverified fixtures'))

    def test_scoring_counts_duplicates_near_misses_warnings_and_abstentions(self):
        from benchmarks.phase18.scorer import run

        inputs = iter(cases('calibration'))

        def evaluate(report):
            case = next(inputs)
            self.assertEqual(report, case['report'])  # No label/seed wrapper passed.
            label = case['label']
            if label is None:
                return {'findings': []}
            if label['code'] == 'prop_jump':
                return {'status': 'insufficient_evidence', 'findings': []}
            finding = dict(label, severity='blocker', uncertainty='synthetic stub')
            if label['code'] == 'response_timing':
                return {'findings': [dict(finding, severity='warning')]}
            endpoint = dict(finding, start_frame=label['end_frame'],
                            end_frame=label['end_frame'] + 2)
            later = label['end_frame'] + 1
            return {'findings': [endpoint, endpoint, dict(endpoint, shot='wrong'),
                                 dict(endpoint, start_frame=later),
                                 dict(endpoint, code='prop_jump'),
                                 dict(endpoint, code='unexpected')]}

        result = run(evaluate)
        self.assertEqual(list(inputs), [])
        for code, counts in {'planted_drift': (2, 6, 0), 'prop_jump': (0, 2, 2),
                             'response_timing': (0, 0, 2), 'unexpected': (0, 2, 0)}.items():
            self.assertEqual(tuple(result['by_class'][code][k] for k in ('tp', 'fp', 'fn')), counts)
        pooled = result['pooled']
        self.assertEqual((pooled['tp'], pooled['fp'], pooled['fn']), (2, 10, 4))
        self.assertEqual((pooled['precision'], pooled['recall']), (2 / 12, 2 / 6))
        lo, hi = pooled['precision_ci95']
        self.assertAlmostEqual(lo, .04697, places=5)
        self.assertAlmostEqual(hi, .44803, places=5)
        self.assertIsNone(result['by_class']['response_timing']['precision_ci95'])
        self.assertIsNone(result['by_class']['response_timing']['precision'])
        alerts = result['examples']['false_positives']
        misses = result['examples']['false_negatives']
        self.assertEqual((len(alerts), len(misses)), (10, 4))
        self.assertEqual(alerts[0]['finding']['uncertainty'], 'synthetic stub')
        self.assertEqual(alerts[0]['label']['code'], 'planted_drift')
        self.assertIn('shot', misses[0]['label'])
        self.assertEqual(sum(m['abstained'] for m in misses), 2)

    def test_perfect_calibration_is_not_a_pass(self):
        from benchmarks.phase18.scorer import run

        def evaluate(_):
            label = next(inputs)['label']
            return {'findings': [dict(label, severity='blocker')] if label else []}

        inputs = iter(cases('calibration'))
        result = run(evaluate, split='calibration')
        self.assertEqual((result['pooled']['precision'], result['pooled']['recall']), (1, 1))
        self.assertEqual(result['coverage'], {'clean': 6, 'defects': 6,
                                              'by_class': dict.fromkeys(CODES, 2),
                                              'sufficient': False})
        self.assertEqual(result['thresholds'], {'precision': .9, 'recall': .8,
                                                'clean': 20, 'defects': 20})
        self.assertEqual(result['fingerprint'], FROZEN['calibration'])
        self.assertEqual(result['source'], 'synthetic')
        self.assertIs(result['passed'], False)

    def test_frozen_detector_on_synthetic_holdout(self):
        from benchmarks.phase18.scorer import run
        from quality_engine.cinematic import evaluate

        result = run(evaluate, 'holdout')
        self.assertEqual(result['fingerprint'], FROZEN['holdout'])
        self.assertEqual(result['coverage'], dict(clean=24, defects=24,
                                                 by_class=dict.fromkeys(CODES, 8), sufficient=True))
        self.assertTrue(result['passed'], result['examples'])
        self.assertEqual(result['abstentions'], 0)
        self.assertEqual(result['examples'], dict(false_positives=[], false_negatives=[]))
        for code in CODES:
            metrics = result['by_class'][code]
            self.assertEqual((metrics['tp'], metrics['fp'], metrics['fn']), (8, 0, 0))
