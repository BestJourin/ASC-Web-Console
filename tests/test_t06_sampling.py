import math
import unittest

from asc_test.automation.t06_sampling import (SAMPLING_POLICY, SamplingTargetMismatch, adjusted_timebase,
                          require_sampling_target, sampling_plan)


class T06SamplingPlanTests(unittest.TestCase):
    def test_frequency_changes_rate_and_high_frequency_is_capped_without_padding(self):
        for frequency, requested, attainable in ((1000, 50e6, 50e6), (10000, 500e6, 500e6),
                                                 (40000, 2e9, 2e9), (100000, 5e9, 2e9)):
            with self.subTest(frequency=frequency):
                plan = sampling_plan(frequency, 100000)
                self.assertEqual(plan['policy'], SAMPLING_POLICY)
                self.assertEqual(plan['targetSampleRateSaPerSecond'], requested)
                self.assertEqual(plan['achievableSampleRateTarget'], attainable)
                self.assertEqual(plan['hardwareLimited'], requested > attainable)
                self.assertFalse(plan['interpolation'])
                require_sampling_target(plan, {'points': 100000, 'xIncrement': 1 / attainable})

    def test_feedback_uses_measured_raw_coverage_and_does_not_cycle(self):
        plan = sampling_plan(1000, 100000)
        channel = {'points': 100000, 'xIncrement': 50e-9}
        with self.assertRaises(SamplingTargetMismatch) as caught:
            require_sampling_target(plan, channel)
        scale = adjusted_timebase(200e-6, caught.exception, [200e-6])
        self.assertTrue(math.isclose(scale, 80e-6))
        self.assertIsNone(adjusted_timebase(200e-6, caught.exception, [200e-6, 80e-6]))
        self.assertEqual(caught.exception.metadata()['actualPointsInTwoCycles'], 40000)

    def test_plan_rejects_invalid_inputs(self):
        for frequency, points in ((0, 100000), (float('nan'), 100000), (1000, 1), (1000, True)):
            with self.subTest(frequency=frequency, points=points), self.assertRaises(ValueError):
                sampling_plan(frequency, points)
