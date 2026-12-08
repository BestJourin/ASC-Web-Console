import json
import math
import unittest

from asc_test.analysis.working_signal_analysis import (PREVIEW_LIMIT, aggregate_working_blocks,
                                     analyze_working_waveforms,
                                     analyze_periodic_repeatability)


def pulses(n, positions):
    result = [0.0] * n
    for index in positions:
        result[index] = 5.0
    return result


def traces(reference, up=(), down=()):
    n = len(reference)
    return {1: [2.7 + value / 2 for value in reference],
            2: [2.7 - value / 2 for value in reference],
            3: pulses(n, up), 4: pulses(n, down)}


def analyze(raw, dt=1e-8, frequency=1e5, **options):
    settings = dict(input_frequency_hz=frequency, up_step_volts=.01, down_step_volts=.01,
        minimum_pulse_width_seconds=1e-8, minimum_points_per_pulse=2)
    settings.update(options)
    result = analyze_working_waveforms(raw, dt, **settings)
    json.dumps(result, allow_nan=False)
    return result


class WorkingSignalAnalysisTests(unittest.TestCase):
    def test_vout_repeatability_removes_fixed_triangle_without_fitting_each_cycle(self):
        period = 256
        triangle = [2.6 + .02 * (1 - abs(2 * ((index % period) / period) - 1))
                    for index in range(1537)]
        result = analyze_periodic_repeatability(triangle, 1e-8, 1 / (period * 1e-8))
        self.assertEqual(result["status"], "available")
        self.assertEqual(result["completeCycles"], 6)
        self.assertAlmostEqual(result["withinPhaseRmsVolts"], 0, places=13)
        self.assertFalse(result["pureNoiseCalculated"])
        self.assertFalse(result["periodicInputVerified"])
        self.assertTrue(result["averagePeriodicWaveformRemoved"])
        self.assertEqual(result["quantity"], "VOUT周期重复性/含源和仪器")
        total_mean = sum(triangle) / len(triangle)
        total_rms = math.sqrt(sum((value - total_mean) ** 2 for value in triangle) / len(triangle))
        self.assertGreater(total_rms, .005)
        offsets = [.0, .001, -.001, .002, -.002, .0, .0]
        varied = [value + offsets[index // period] for index, value in enumerate(triangle)]
        variation = analyze_periodic_repeatability(varied, 1e-8, 1 / (period * 1e-8))
        self.assertGreater(variation["withinPhaseRmsVolts"], .001)
        json.dumps(variation, allow_nan=False)

    def test_vout_repeatability_rejects_bad_samples_and_constant_is_unavailable(self):
        constant = analyze_periodic_repeatability([2.6] * 2000, 1e-8, 1 / (256 * 1e-8))
        self.assertEqual(constant["status"], "unavailable")
        self.assertIsNone(constant["withinPhaseRmsVolts"])
        for values in ([], [1.0], [1.0, math.inf], [True, 1.0], None):
            with self.assertRaises(ValueError):
                analyze_periodic_repeatability(values, 1e-8, 1000)

    def test_single_anchor_keeps_all_later_steps_and_short_candidates(self):
        reference = [0.0] * 20 + [.01] * 20 + [0.0] * 20
        result = analyze(traces(reference, up=[2, 20], down=[40]),
                         minimum_pulse_width_seconds=1.5e-8, minimum_points_per_pulse=8)
        working = result["working"]
        self.assertEqual(working["status"], "available")
        self.assertEqual(working["eventsAfterAnchor"], 2)
        self.assertEqual(working["scoreSampleCount"], 58)
        self.assertAlmostEqual(working["rmseVolts"], 0, places=13)
        self.assertTrue(working["initialization"]["referenceAssisted"])
        self.assertFalse(working["initialization"]["firstEventGroupStepApplied"])
        self.assertEqual(result["up"]["shortPulseCount"], 2)
        self.assertFalse(result["resolution"]["sampleSpacingAdequate"])
        self.assertTrue(working["warnings"])

    def test_up_and_down_have_distinct_frozen_steps_and_simultaneous_net(self):
        raw = traces([0.0] * 10 + [.006] * 15, up=[2, 10], down=[10])
        result = analyze_working_waveforms(raw, 1e-8, input_frequency_hz=1e4,
            up_step_volts=.01, down_step_volts=.004, step_source="preset")
        self.assertAlmostEqual(result["working"]["rmseVolts"], 0, places=13)
        self.assertEqual(result["working"]["stepSource"], "preset")
        self.assertEqual(result["working"]["eventsAfterAnchor"], 2)

    def test_first_simultaneous_group_is_only_initialization_not_a_step(self):
        result = analyze(traces([.1] * 20, up=[2], down=[2]))
        self.assertEqual(result["working"]["initialization"]["firstEventGroupCount"], 2)
        self.assertEqual(result["working"]["eventsAfterAnchor"], 0)
        self.assertAlmostEqual(result["working"]["rmseVolts"], 0)

    def test_no_events_does_not_invent_a_reconstruction(self):
        result = analyze(traces([math.sin(i / 10) * .001 for i in range(100)]))
        self.assertEqual(result["working"]["status"], "unavailable")
        self.assertIsNone(result["working"]["rmseVolts"])
        self.assertEqual(result["working"]["preview"], [])
        self.assertGreater(result["signals"]["differential"]["acRmsVolts"], 0)

    def test_more_than_diagnostic_limit_events_are_not_truncated(self):
        n = 4800
        ups = list(range(2, n, 4))
        reference = []
        for index in range(n):
            reference.append(max(0, (index - 2) // 4) * .01 if index >= 2 else 0.0)
        result = analyze(traces(reference, up=ups))
        self.assertTrue(result["up"]["eventsTruncated"])
        self.assertEqual(result["working"]["rawUpCandidateCount"], 1200)
        self.assertEqual(result["working"]["eventsAfterAnchor"], 1199)
        self.assertAlmostEqual(result["working"]["rmseVolts"], 0, places=10)
        self.assertLessEqual(len(result["working"]["preview"]), PREVIEW_LIMIT)
        self.assertEqual(result["working"]["preview"][-1]["timeSeconds"], (n - 1) * 1e-8)

    def periodic_record(self, random_cycle_offsets=False):
        period, n = 256, 1281
        up = [2] + list(range(66, n, period))
        down = list(range(194, n, period))
        reference = []
        for index in range(n):
            level = .01 if 66 <= index % period < 194 else 0.0
            error = .002 * math.sin(2 * math.pi * index / period)
            if random_cycle_offsets:
                error += [.0, .001, -.001, .002, -.002, .0][index // period]
            reference.append(level - error)
        return traces(reference, up, down)

    def test_repeated_deterministic_error_is_not_random_scatter(self):
        result = analyze(self.periodic_record(), frequency=1 / (256 * 1e-8))
        working = result["working"]
        self.assertGreater(working["rmseVolts"], .001)
        self.assertEqual(working["periodic"]["status"], "available")
        self.assertEqual(working["periodic"]["completeCycles"], 4)
        self.assertLess(working["periodic"]["withinPhaseRmsVolts"], 1e-13)
        self.assertEqual(working["periodic"]["contributingSamples"], 256)
        self.assertTrue(working["periodic"]["derivedNearestRawSamples"])

    def test_repeated_cycle_variation_is_retained_without_cycle_resets(self):
        clean = analyze(self.periodic_record(), frequency=1 / (256 * 1e-8))
        varied = analyze(self.periodic_record(True), frequency=1 / (256 * 1e-8))
        self.assertGreater(varied["working"]["periodic"]["withinPhaseRmsVolts"], .001)
        self.assertGreater(varied["working"]["periodic"]["withinPhaseRmsVolts"],
                           clean["working"]["periodic"]["withinPhaseRmsVolts"])

    def test_short_and_undersampled_periods_unavailable(self):
        raw = traces([0.0] * 600, up=[2])
        too_short = analyze(raw, frequency=1 / (256 * 1e-8))
        self.assertEqual(too_short["working"]["periodic"]["status"], "unavailable")
        self.assertIn("three", too_short["working"]["periodic"]["reason"])
        undersampled = analyze(raw, frequency=1 / (100 * 1e-8))
        self.assertIn("128", undersampled["working"]["periodic"]["reason"])

    def test_constant_reference_and_extreme_frequencies_do_not_report_zero_noise(self):
        raw = traces([0.0] * 1500, up=[2, 250, 500])
        constant = analyze(raw, frequency=1 / (256 * 1e-8))
        self.assertEqual(constant["working"]["periodic"]["status"], "unavailable")
        self.assertIn("no resolved variation", constant["working"]["periodic"]["reason"])
        for frequency in (5e-324, 1e308):
            result = analyze(raw, frequency=frequency)
            self.assertEqual(result["working"]["periodic"]["status"], "unavailable")
            self.assertFalse(result["working"]["periodic"]["periodicInputVerified"])
            self.assertEqual(result["working"]["periodic"]["periodBasis"], "operator-declared-frequency")

    def test_aggregate_weighting_and_no_gap_joining(self):
        a = analyze(traces([0.0] * 10 + [.005] * 15, up=[2, 10]))
        b = analyze(traces([0.0] * 10 + [.002] * 40, up=[2, 10]))
        no_events = analyze(traces([0.0] * 100))
        a["scopeModeNormal"] = False
        a["resolution"]["rateReliable"] = False
        result = aggregate_working_blocks([a, b, no_events])
        count = a["working"]["scoreSampleCount"] + b["working"]["scoreSampleCount"]
        squares = a["working"]["sumSquaredErrorVolts2"] + b["working"]["sumSquaredErrorVolts2"]
        self.assertAlmostEqual(result["working"]["rmseVolts"], math.sqrt(squares / count))
        self.assertEqual(result["working"]["availableBlocks"], 2)
        self.assertEqual(result["working"]["unavailableBlocks"], 1)
        self.assertFalse(result["scopeModeNormal"])
        self.assertFalse(result["resolution"]["rateReliable"])
        self.assertFalse(result["working"]["initialization"]["crossWindowStateJoined"])
        self.assertEqual(result["working"]["periodic"]["status"], "unavailable")
        json.dumps(result, allow_nan=False)

    def test_aggregate_periodic_uses_power_not_rms_average(self):
        frequency = 1 / (256 * 1e-8)
        a = analyze(self.periodic_record(), frequency=frequency)
        b = analyze(self.periodic_record(True), frequency=frequency)
        result = aggregate_working_blocks([a, b])
        pa, pb = a["working"]["periodic"], b["working"]["periodic"]
        expected = math.sqrt((pa["withinPhaseSquaredErrorVolts2"] + pb["withinPhaseSquaredErrorVolts2"])
                             / (pa["contributingSamples"] + pb["contributingSamples"]))
        self.assertAlmostEqual(result["working"]["periodic"]["withinPhaseRmsVolts"], expected)
        self.assertFalse(result["working"]["periodic"]["crossBlockPhaseMeansJoined"])

    def test_rejects_nonfinite_and_mixed_frozen_settings(self):
        raw = traces([0.0] * 10, up=[2])
        for field, value in (("input_frequency_hz", 0), ("input_frequency_hz", math.inf),
                             ("up_step_volts", 0), ("down_step_volts", math.nan),
                             ("step_source", "fit-this-record")):
            settings = dict(input_frequency_hz=1e4, up_step_volts=.01, down_step_volts=.01)
            settings[field] = value
            with self.assertRaises(ValueError):
                analyze_working_waveforms(raw, 1e-8, **settings)
        bad_raw = {**raw, 1: [2.7] * 9 + [math.nan]}
        with self.assertRaises(ValueError):
            analyze(bad_raw)
        a = analyze(raw)
        b = analyze(raw, frequency=1e4)
        with self.assertRaises(ValueError):
            aggregate_working_blocks([a, b])
        with self.assertRaises(ValueError):
            aggregate_working_blocks([])


if __name__ == "__main__":
    unittest.main()
