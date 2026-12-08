import json
import math
import unittest
from array import array

from asc_test.analysis.quiet_noise_analysis import (DIAGNOSTIC_LIMIT, analyze_quiet_waveforms,
                                  aggregate_quiet_blocks)


class QuietNoiseAnalysisTests(unittest.TestCase):
    def test_vout_mode_uses_three_analog_traces_without_event_detection(self):
        traces = {1: [2.71, 2.69, 2.71, 2.69], 2: [2.7] * 4,
                  3: [2.601, 2.599, 2.601, 2.599]}
        result = analyze_quiet_waveforms(traces, 1e-3, measurement_mode="vout")
        self.assertAlmostEqual(result["signals"]["vout"]["meanVolts"], 2.6)
        self.assertAlmostEqual(result["signals"]["vout"]["acRmsVolts"], .001)
        self.assertAlmostEqual(result["signals"]["vout"]["rawVppVolts"], .002)
        self.assertEqual(result["monitorMode"], "continuous")
        self.assertNotIn("up", result)
        self.assertNotIn("down", result)
        self.assertNotIn("rateReliable", result["resolution"])
        self.assertFalse(result["diagnostics"]["inputReferredNoiseCalculated"])
        self.assertTrue(result["diagnostics"]["noSNR"])
        json.dumps(result, allow_nan=False)

    def test_vout_pooling_includes_drift_and_never_combines_monitor_states(self):
        a = analyze_quiet_waveforms({1: [2.7] * 2, 2: [2.7] * 2, 3: [2.5, 2.7]},
                                   1e-6, measurement_mode="vout")
        b = analyze_quiet_waveforms({1: [2.7] * 4, 2: [2.7] * 4, 3: [2.7, 2.9, 2.7, 2.9]},
                                   1e-6, measurement_mode="vout")
        summary = aggregate_quiet_blocks([a, b])
        self.assertAlmostEqual(summary["signals"]["vout"]["meanVolts"], 16.4 / 6)
        self.assertAlmostEqual(summary["signals"]["vout"]["withinBlockAcRmsVolts"], .1)
        self.assertGreater(summary["signals"]["vout"]["acRmsVolts"], .1)
        self.assertEqual(summary["measurementMode"], "vout")
        self.assertNotIn("up", summary)
        with self.assertRaises(ValueError):
            aggregate_quiet_blocks([a, analyze_quiet_waveforms(
                {1: [2.7] * 2, 2: [2.7] * 2, 3: [2.5, 2.7]}, 1e-6,
                measurement_mode="vout", vout_sample_pd=0)])
        with self.assertRaises(ValueError):
            aggregate_quiet_blocks([a, self.analyze()])

    def test_vout_rejects_fourth_trace_nonfinite_and_invalid_mode_state(self):
        with self.assertRaises(ValueError):
            analyze_quiet_waveforms(self.traces(), 1e-6, measurement_mode="vout")
        for traces in ({1: [2.7] * 2, 2: [2.7], 3: [2.6] * 2},
                       {1: [2.7] * 2, 2: [2.7] * 2, 3: [2.6, math.nan]}):
            with self.assertRaises(ValueError):
                analyze_quiet_waveforms(traces, 1e-6, measurement_mode="vout")
        with self.assertRaises(ValueError):
            analyze_quiet_waveforms({1: [2.7] * 2, 2: [2.7] * 2, 3: [2.6] * 2},
                                    1e-6, measurement_mode="vout", vout_sample_pd=True)
        with self.assertRaises(ValueError):
            self.analyze(measurement_mode="unknown")

    def traces(self, up=None, down=None, vp=None, vn=None):
        n = len(up) if up is not None else len(vp) if vp is not None else 20
        return {1: vp if vp is not None else [2.7] * n,
                2: vn if vn is not None else [2.7] * n,
                3: up if up is not None else [0.0] * n,
                4: down if down is not None else [0.0] * n}

    def analyze(self, **kwargs):
        traces = kwargs.pop("traces", None) or self.traces()
        dt = kwargs.pop("dt", 1e-9)
        result = analyze_quiet_waveforms(traces, dt, **kwargs)
        json.dumps(result, allow_nan=False)
        return result

    def test_quiet_signal_rms_is_raw_population_rms_and_preserves_common_mode(self):
        vp = [2.71, 2.69, 2.71, 2.69]
        vn = [2.69, 2.71, 2.69, 2.71]
        result = self.analyze(traces=self.traces(vp=vp, vn=vn))
        self.assertAlmostEqual(result["signals"]["vp"]["meanVolts"], 2.7)
        self.assertAlmostEqual(result["signals"]["vp"]["acRmsVolts"], .01)
        self.assertAlmostEqual(result["signals"]["differential"]["acRmsVolts"], .02)
        self.assertAlmostEqual(result["signals"]["commonMode"]["acRmsVolts"], 0)
        self.assertTrue(result["signals"]["commonMode"]["constant"])
        self.assertTrue(result["diagnostics"]["noSNR"])

    def test_constant_input_is_flagged_as_unresolved_not_zero_intrinsic_noise(self):
        result = self.analyze()
        self.assertEqual(result["signals"]["differential"]["acRmsVolts"], 0)
        self.assertIn("vp", result["diagnostics"]["constantSignals"])
        self.assertIn("not proof", result["diagnostics"]["constantMeaning"])
        self.assertEqual(result["up"]["eventCount"], 0)
        self.assertEqual(result["up"]["ratePerSecond"], 0)
        self.assertTrue(result["resolution"]["rateReliable"])

    def test_hysteresis_counts_one_candidate_through_threshold_chatter(self):
        # Both subthreshold dips remain above the low rearm threshold.
        result = self.analyze(traces=self.traces(up=[0, 3, 2.4, 3, 2.3, 3, 0, 3, 0]))
        self.assertEqual(result["up"]["eventCount"], 2)
        self.assertEqual(result["up"]["completePulseCount"], 2)
        self.assertEqual(result["up"]["shortPulseCount"], 2)
        self.assertEqual(result["up"]["eventsTotal"], 2)
        self.assertAlmostEqual(result["up"]["events"][0]["samplePoint"], 2.5 / 3)
        self.assertAlmostEqual(result["up"]["events"][1]["samplePoint"], 6 + 2.5 / 3)

    def test_minimum_width_classification_retains_all_candidates(self):
        up = [0] * 5 + [5] * 10 + [0] * 5 + [5] + [0] * 5
        result = self.analyze(traces=self.traces(up=up), dt=10e-9,
                              minimum_pulse_width_seconds=80e-9)
        self.assertEqual(result["up"]["eventCount"], 2)
        self.assertEqual(result["up"]["qualifiedPulseCount"], 1)
        self.assertEqual(result["up"]["shortPulseCount"], 1)
        self.assertAlmostEqual(result["up"]["pulseWidthsSeconds"][0], 100e-9)
        self.assertAlmostEqual(result["up"]["pulseWidthsSeconds"][1], 10e-9)
        self.assertEqual(result["up"]["pulseWidthStatistics"]["count"], 2)

    def test_boundary_highs_are_censored_and_not_joined_into_complete_pulses(self):
        result = self.analyze(traces=self.traces(up=[5, 5, 0, 0, 5, 5]))
        up = result["up"]
        self.assertTrue(up["leadingHigh"])
        self.assertTrue(up["trailingHigh"])
        self.assertEqual(up["eventCount"], 1)
        self.assertEqual(up["completePulseCount"], 0)
        self.assertEqual(up["censoredPulseCount"], 2)
        self.assertEqual(up["leadingCensoredPulseCount"], 1)
        self.assertEqual(up["rightCensoredPulseCount"], 1)
        self.assertIsNone(up["events"][0]["widthSeconds"])
        self.assertEqual(up["events"][0]["status"], "right-censored")

    def test_constant_high_or_intermediate_output_does_not_report_reliable_zero_rate(self):
        for value in (5, 2):
            with self.subTest(value=value):
                result = self.analyze(traces=self.traces(up=[value] * 20))
                self.assertEqual(result["up"]["eventCount"], 0)
                self.assertFalse(result["up"]["rateReliable"])
                self.assertIsNone(result["up"]["ratePerSecond"])
                self.assertEqual(result["up"]["detectedRatePerSecond"], 0)
                self.assertFalse(result["resolution"]["rateReliable"])

    def test_undersampling_preserves_counts_but_withholds_reliable_event_rate(self):
        up = [0, 5, 0, 0, 5, 0]
        result = self.analyze(traces=self.traces(up=up), dt=100e-9)
        self.assertEqual(result["up"]["eventCount"], 2)
        self.assertFalse(result["resolution"]["sampleSpacingAdequate"])
        self.assertFalse(result["resolution"]["rateReliable"])
        self.assertIsNone(result["up"]["ratePerSecond"])
        self.assertAlmostEqual(result["up"]["detectedRatePerSecond"], 2 / (5 * 100e-9))

    def test_duration_distinguishes_record_length_from_crossing_interval_exposure(self):
        result = self.analyze(traces=self.traces(up=[0, 0, 5, 0]), dt=10e-9)
        self.assertAlmostEqual(result["timing"]["recordDurationSeconds"], 40e-9)
        self.assertAlmostEqual(result["timing"]["observationDurationSeconds"], 30e-9)
        self.assertAlmostEqual(result["up"]["ratePerSecond"], 1 / 30e-9)

    def test_all_numeric_diagnostics_are_finite_and_array_input_works(self):
        traces = {1: array("d", [2.7, 2.701, 2.699]),
                  2: array("d", [2.7] * 3), 3: array("d", [0] * 3), 4: array("d", [0] * 3)}
        result = self.analyze(traces=traces)
        encoded = json.dumps(result, allow_nan=False)
        self.assertNotIn("NaN", encoded)
        self.assertNotIn("Infinity", encoded)

    def test_invalid_shapes_nonfinite_and_detection_configuration_are_rejected(self):
        bad_traces = [self.traces(vp=[0]),
                      {1: [0, 0], 2: [0, 0], 3: [0, 0]},
                      {1: [0, 0], 2: [0], 3: [0, 0], 4: [0, 0]},
                      {1: [0, math.nan], 2: [0, 0], 3: [0, 0], 4: [0, 0]},
                      {1: [0, math.inf], 2: [0, 0], 3: [0, 0], 4: [0, 0]}]
        for traces in bad_traces:
            with self.subTest(traces=traces), self.assertRaises(ValueError):
                analyze_quiet_waveforms(traces, 1e-9)
        for kwargs in ({"sample_interval_seconds": 0}, {"sample_interval_seconds": math.inf},
                       {"event_high_volts": 1, "event_low_volts": 1},
                       {"minimum_pulse_width_seconds": 0}, {"minimum_points_per_pulse": 1},
                       {"minimum_points_per_pulse": True}):
            args = {"sample_interval_seconds": 1e-9, **kwargs}
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                analyze_quiet_waveforms(self.traces(), **args)

    def test_statistics_overflow_is_rejected_instead_of_emitting_infinity(self):
        traces = self.traces(vp=[1e200, -1e200])
        with self.assertRaises(ValueError):
            analyze_quiet_waveforms(traces, 1e-9)
        with self.assertRaises(ValueError):
            analyze_quiet_waveforms(self.traces(up=[0, 5, 0]), 1e-310,
                                    minimum_pulse_width_seconds=1e-308)

    def test_exact_configured_width_is_not_misclassified_by_float_roundoff(self):
        up = [0] * 5 + [5] * 10 + [0] * 5
        result = self.analyze(traces=self.traces(up=up), dt=10e-9,
                              minimum_pulse_width_seconds=100e-9)
        self.assertEqual(result["up"]["qualifiedPulseCount"], 1)
        self.assertEqual(result["up"]["shortPulseCount"], 0)

    def test_long_event_diagnostics_are_bounded_but_statistics_use_all_events(self):
        n = DIAGNOSTIC_LIMIT + 17
        up = [0, 5] * n + [0]
        result = self.analyze(traces=self.traces(up=up))
        self.assertEqual(result["up"]["eventCount"], n)
        self.assertEqual(result["up"]["shortPulseCount"], n)
        self.assertEqual(result["up"]["pulseWidthStatistics"]["count"], n)
        self.assertEqual(len(result["up"]["events"]), DIAGNOSTIC_LIMIT)
        self.assertEqual(len(result["up"]["pulseWidthsSeconds"]), DIAGNOSTIC_LIMIT)
        self.assertTrue(result["up"]["eventsTruncated"])
        self.assertTrue(result["up"]["pulseWidthsTruncated"])
        self.assertAlmostEqual(result["up"]["pulseWidthStatistics"]["meanSeconds"], 1e-9)

    def test_aggregate_sums_only_saved_exposure_and_never_joins_boundary_pulses(self):
        first = self.analyze(traces=self.traces(up=[0, 0, 5]), dt=1e-9)
        second = self.analyze(traces=self.traces(up=[5, 0, 0]), dt=2e-9)
        result = aggregate_quiet_blocks([first, second])
        self.assertFalse(result["continuousObservation"])
        self.assertTrue(result["unknownBetweenWindows"])
        self.assertFalse(result["diagnostics"]["crossWindowEventsJoined"])
        self.assertIsNone(result["diagnostics"]["poissonUpperBound"])
        self.assertEqual(result["timing"]["blockCount"], 2)
        self.assertAlmostEqual(result["timing"]["observationDurationSeconds"], 6e-9)
        self.assertAlmostEqual(result["timing"]["recordDurationSeconds"], 9e-9)
        self.assertEqual(result["up"]["eventCount"], 1)
        self.assertEqual(result["up"]["completePulseCount"], 0)
        self.assertEqual(result["up"]["censoredPulseCount"], 2)
        self.assertAlmostEqual(result["up"]["ratePerSecond"], 1 / 6e-9)
        json.dumps(result, allow_nan=False)

    def test_pooled_rms_weights_samples_and_separates_between_block_drift(self):
        a = self.analyze(traces=self.traces(vp=[2.6, 2.8], vn=[2.7, 2.7]))
        b = self.analyze(traces=self.traces(vp=[2.9, 3.1, 2.9, 3.1], vn=[2.7] * 4))
        result = aggregate_quiet_blocks([a, b])
        all_diff = [-.1, .1, .2, .4, .2, .4]
        mean = math.fsum(all_diff) / len(all_diff)
        rms = math.sqrt(math.fsum((value - mean) ** 2 for value in all_diff) / len(all_diff))
        stat = result["signals"]["differential"]
        self.assertEqual(stat["sampleCount"], 6)
        self.assertAlmostEqual(stat["meanVolts"], mean)
        self.assertAlmostEqual(stat["acRmsVolts"], rms)
        self.assertAlmostEqual(stat["withinBlockAcRmsVolts"], .1)
        self.assertAlmostEqual(stat["acRmsVolts"] ** 2,
                               stat["withinBlockAcRmsVolts"] ** 2 + stat["betweenBlockMeanRmsVolts"] ** 2)
        self.assertFalse(stat["constant"])

    def test_backend_acquisition_reliability_override_is_preserved_in_aggregate(self):
        a = self.analyze()
        a["resolution"]["rateReliable"] = False
        a["up"]["rateReliable"] = a["down"]["rateReliable"] = False
        a["up"]["ratePerSecond"] = a["down"]["ratePerSecond"] = None
        a["acquisitionModeWarning"] = "Not NORM acquisition"
        result = aggregate_quiet_blocks([a, self.analyze()])
        self.assertFalse(result["resolution"]["rateReliable"])
        self.assertEqual(result["resolution"]["unreliableBlocks"], 1)
        for direction in ("up", "down"):
            self.assertFalse(result[direction]["rateReliable"])
            self.assertIsNone(result[direction]["ratePerSecond"])
            self.assertEqual(result[direction]["detectedRatePerSecond"], 0)

    def test_empty_or_mixed_settings_aggregate_is_rejected(self):
        with self.assertRaises(ValueError):
            aggregate_quiet_blocks([])
        with self.assertRaises(ValueError):
            aggregate_quiet_blocks([{}])
        with self.assertRaises(ValueError):
            aggregate_quiet_blocks([self.analyze(), self.analyze(event_high_volts=3)])


if __name__ == "__main__":
    unittest.main()
