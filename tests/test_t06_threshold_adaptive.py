import math
import unittest

from asc_test.analysis.t06_threshold import (LocalEventMeans, assess_threshold, event_guard_points,
                           LOCAL_MEAN_SIDE_SECONDS, PULSE_GUARD_SECONDS)


class AdaptiveThresholdTests(unittest.TestCase):
    @staticmethod
    def triangle(frequency, interval, spacing_seconds, pulse_seconds=20e-9):
        period = round(1 / (frequency * interval))
        size = 2 * period
        differential = [1.5 - 6 * abs(index % period / period - 0.5) for index in range(size)]
        outputs = [[0.0] * size for _ in range(2)]
        spacing = round(spacing_seconds / interval)
        for channel, phase in ((0, 0.05), (1, 0.55)):
            for cycle in (0, period):
                for point in range(cycle + round(phase * period), cycle + round((phase + 0.4) * period), spacing):
                    width = max(2, round(pulse_seconds / interval))
                    outputs[channel][point:point + width] = [5.0] * width
        return differential, outputs

    def test_dense_events_recover_ramps_without_a_fixed_400ns_blanket(self):
        interval = 1e-9
        differential, outputs = self.triangle(100_000, interval, 200e-9)
        assessment = assess_threshold(differential, *outputs, interval, 100_000)
        self.assertEqual(assessment['status'], 'ok')
        self.assertEqual(assessment['algorithmVersion'], 2)
        self.assertAlmostEqual(assessment['pulseGuardPolicy']['minimumAppliedSeconds'], 40e-9)
        self.assertTrue(all(fit['sampleCount'] > 0 for fit in assessment['rampFits'] if fit['status'] == 'ok'))
        for direction in ('up', 'down'):
            summary = assessment[direction]
            self.assertGreater(summary['count'], 20)
            self.assertAlmostEqual(summary['meanMillivolts'], 120)
            local = assessment['localMeanCrossCheck'][direction]
            self.assertAlmostEqual(local['meanMillivolts'], 120)
            self.assertEqual(local['comparisonStatus'], 'consistent')
            for pair in summary['steps']:
                left = assessment['events'][pair['previousEventIndex']]
                right = assessment['events'][pair['eventIndex']]
                self.assertAlmostEqual(abs(right['fitInputMillivolts'] - left['fitInputMillivolts']), pair['stepMillivolts'])

    def test_low_frequency_guard_and_threshold_stay_unchanged(self):
        interval = 20e-9
        differential, outputs = self.triangle(1000, interval, 2e-6, pulse_seconds=100e-9)
        assessment = assess_threshold(differential, *outputs, interval, 1000)
        self.assertEqual(assessment['status'], 'ok')
        for direction in ('up', 'down'):
            self.assertAlmostEqual(assessment[direction]['meanMillivolts'], 12)
            local = assessment['localMeanCrossCheck'][direction]
            self.assertIsNone(local['meanMillivolts'])
            self.assertEqual(local['comparisonStatus'], 'unavailable')
        self.assertTrue(all(math.isclose(event['pulseGuardSeconds'], PULSE_GUARD_SECONDS)
                            for event in assessment['events']))

    def test_local_mean_is_event_voltage_not_same_pulse_before_after_difference(self):
        interval = 0.5e-9
        slope = 600_000
        voltages = [slope * index * interval for index in range(1000)]
        point = 500.25
        readout = LocalEventMeans(voltages, interval).read(point, 0, 2000, -1000)
        self.assertEqual(readout['status'], 'ok')
        self.assertAlmostEqual(readout['eventInputMillivolts'], slope * point * interval * 1000)
        # A same-event before/after subtraction measures S * 20 ns = 12 mV.
        self.assertAlmostEqual(readout['afterMeanMillivolts'] - readout['beforeMeanMillivolts'],
                               slope * LOCAL_MEAN_SIDE_SECONDS * 1000)

    def test_too_short_or_low_resolution_local_windows_are_unavailable(self):
        self.assertEqual(LocalEventMeans([0] * 20, 20e-9).read(10, 0, 100, 0)['status'],
                         'insufficient-time-resolution')
        self.assertEqual(LocalEventMeans([0] * 100, 1e-9).read(3, 0, 100, 0)['status'], 'incomplete-window')

    def test_same_time_events_do_not_disable_guard_calculation(self):
        guards = event_guard_points([(20.0, 3), (20.0, 4), (220.0, 3)], 1e-9)
        self.assertEqual(guards, [40.0, 40.0, 40.0])

    def test_dense_pulses_on_flat_input_are_still_not_a_threshold(self):
        interval = 1e-9
        differential, outputs = self.triangle(100_000, interval, 200e-9)
        assessment = assess_threshold([0.0] * len(differential), *outputs, interval, 100_000)
        self.assertEqual(assessment['status'], 'insufficient')
        self.assertIsNone(assessment['up']['meanMillivolts'])
        self.assertIsNone(assessment['down']['meanMillivolts'])
        self.assertIn('no-valid-event-voltages', (assessment['up']['reason'], assessment['down']['reason']))

    def test_computed_number_is_flagged_when_input_ripple_is_large(self):
        interval = 1e-9
        differential, outputs = self.triangle(100_000, interval, 200e-9)
        differential = [voltage + 0.05 * math.sin(2 * math.pi * index / 23)
                        for index, voltage in enumerate(differential)]
        assessment = assess_threshold(differential, *outputs, interval, 100_000)
        self.assertEqual(assessment['status'], 'ok')
        self.assertEqual(assessment['quality'], 'review-required')
        self.assertIn('input-ramp-residual-large-relative-to-step', assessment['up']['qualityWarnings'])
        self.assertIn('input-ramp-residual-large-relative-to-step', assessment['down']['qualityWarnings'])

    def test_misaligned_traces_are_rejected(self):
        with self.assertRaises(ValueError):
            assess_threshold([0.0] * 10, [0.0] * 9, [0.0] * 10, 1e-9, 1000)


if __name__ == '__main__':
    unittest.main()
