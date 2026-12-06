import unittest

from phase16.workshop import cut_plan


class WorkshopPlanTest(unittest.TestCase):
    def test_measured_phrases_drive_contiguous_cuts_and_captions(self):
        plan = cut_plan([134400, 74880, 84480, 76800], 24000)
        self.assertEqual(plan['frames'], 582)
        shots = plan['shots']
        self.assertEqual([(s['first'], s['last']) for s in shots],
                         [(1, 57), (58, 234), (235, 337), (338, 452), (453, 582)])
        self.assertEqual([s['first'] <= s['preview'] <= s['last'] for s in shots], [True] * 5)
        captions = plan['phrases']
        self.assertEqual([p['start_frame'] for p in captions], [57, 234, 337, 452])
        for phrase, samples in zip(captions, [134400, 74880, 84480, 76800]):
            self.assertAlmostEqual(phrase['end'] - phrase['start'], samples / 24000)

    def test_out_of_bounds_narration_refused_without_truncation(self):
        for sample_count in (240, 240000):
            with self.subTest(sample_count=sample_count):
                with self.assertRaisesRegex(ValueError, '^Measured workshop timeline must be 15–25 seconds$'):
                    cut_plan([sample_count] * 4, 24000)
