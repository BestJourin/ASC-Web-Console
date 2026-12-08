import unittest
from pathlib import Path
from unittest.mock import patch

from asc_test.analysis.latency_analysis import analyze_latency


class LatencyAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.metadata = {"complete": True, "testType": "latency", "enabledChannels": [1, 2, 3, 4],
                         "memoryDepth": 3200, "latencySettings": {"frequencyHz": 2_500_000,
                         "amplitudeVpp": 2, "thresholdMillivolts": 1248},
                         "generator": {"status": "ok", "selectedChannel": 1,
                                       "channels": [{"channel": 1, "frequencyHz": 2_500_000,
                                                     "amplitudeVpp": 2}]}}

    def analyze(self, traces):
        def csv(path, expected):
            self.assertEqual(expected, 3200)
            return traces[int(path.stem.rsplit("CH", 1)[1])]
        with patch("asc_test.analysis.latency_analysis.read_csv", side_effect=csv):
            return analyze_latency(Path("unused"), "latency_1", self.metadata)

    def traces(self, dt=2e-9, pulse=True, invert=False):
        period = 400e-9
        traces = {ch: [] for ch in (1, 2, 3, 4)}
        for i in range(3200):
            t = i * dt
            phase = t % period
            falling = 200e-9
            # CH1-CH2 falls 1.5 V from 2.0 V in 10 ns; 1.248 V drop occurs near 208.32 ns.
            inp = 2.0 if phase < falling else max(.5, 2.0 - (phase - falling) * 1.5 / 10e-9)
            pulse_start = falling + 30e-9
            pulse_end = pulse_start + 80e-9
            out = (min(1.2, max(0.0, (phase - pulse_start) * 1.2 / 10e-9))
                   if pulse and phase < pulse_end else 0.0)
            if invert:
                out = -out
            traces[1].append((t, inp / 2))
            traces[2].append((t, -inp / 2))
            traces[3].append((t, out / 2))
            traces[4].append((t, -out / 2))
        return traces

    def test_differential_delay_uses_set_threshold_and_pulse_half_peak(self):
        result = self.analyze(self.traces())
        self.assertEqual(result["status"], "measured", result.get("reason"))
        self.assertGreaterEqual(result["matchedPulses"], 10)
        # Input reaches a 1.248 V drop near 208.32 ns; output half-level at 235 ns.
        self.assertAlmostEqual(result["medianSeconds"] * 1e9, 26.68, delta=2)
        self.assertAlmostEqual(result["events"][0]["inputTriggerLevelVolts"], .752, delta=.02)
        self.assertAlmostEqual(result["events"][0]["outputHalfLevelVolts"], .6, delta=.02)

    def test_missing_output_remains_insufficient(self):
        self.assertEqual(self.analyze(self.traces(pulse=False))["status"], "insufficient")

    def test_inverted_output_pulse_is_measured(self):
        result = self.analyze(self.traces(invert=True))
        self.assertEqual(result["status"], "measured")
        self.assertEqual(result["events"][0]["outputPolarity"], "negative")

    def test_editable_threshold_changes_start_time(self):
        original = self.analyze(self.traces())
        self.metadata["latencySettings"]["thresholdMillivolts"] = 1000
        changed = self.analyze(self.traces())
        self.assertGreater(changed["medianSeconds"], original["medianSeconds"])

    def test_absolute_high_below_threshold_still_measures_full_swing(self):
        traces = self.traces()
        for channel in (1, 2):
            traces[channel] = [(t, v - 1.5 if channel == 1 else v + 1.5)
                               for t, v in traces[channel]]
        result = self.analyze(traces)
        self.assertEqual(result["status"], "measured", result.get("reason"))

    def test_insufficient_falling_amplitude_is_rejected(self):
        self.metadata["latencySettings"]["thresholdMillivolts"] = 1800
        result = self.analyze(self.traces())
        self.assertEqual(result["status"], "insufficient")
        self.assertIn("falling swing", result["reason"])

    def test_previous_opposite_pulse_does_not_hide_next_output_pulse(self):
        traces = self.traces()
        period = 400e-9
        for i in range(3200):
            phase = (i * 2e-9) % period
            if 75e-9 < phase < 160e-9:
                traces[3][i] = (traces[3][i][0], -2.5)
                traces[4][i] = (traces[4][i][0], 2.5)
        result = self.analyze(traces)
        self.assertEqual(result["status"], "measured", result.get("reason"))
        self.assertEqual(result["matchedPulses"], result["inputFallingCrossings"])

    def test_isolated_input_high_spike_does_not_set_trigger_reference(self):
        traces = self.traces()
        baseline = self.analyze(traces)
        for i in range(3200):
            phase = (i * 2e-9) % 400e-9
            if 145e-9 <= phase < 151e-9:
                t, v = traces[1][i]
                traces[1][i] = (t, v + 1.0)
        disturbed = self.analyze(traces)
        self.assertEqual(disturbed["status"], "measured", disturbed.get("reason"))
        self.assertEqual(disturbed["matchedPulses"], baseline["matchedPulses"])
        self.assertAlmostEqual(disturbed["medianSeconds"], baseline["medianSeconds"], delta=2e-9)

    def test_output_overshoot_does_not_set_stable_pulse_peak(self):
        traces = self.traces(dt=.5e-9)
        self.metadata["memoryDepth"] = 3200
        for i in range(3200):
            phase = (i * .5e-9) % 400e-9
            if 240e-9 <= phase < 244e-9:
                t, v = traces[3][i]
                traces[3][i] = (t, v + .5)
                t, v = traces[4][i]
                traces[4][i] = (t, v - .5)
        result = self.analyze(traces)
        self.assertEqual(result["status"], "measured", result.get("reason"))
        self.assertAlmostEqual(result["events"][0]["outputStableVolts"], 1.2, delta=.05)

    def test_nominal_five_period_record_with_9999_intervals(self):
        self.metadata["latencySettings"]["frequencyHz"] = 1_000_000
        self.metadata["generator"]["channels"][0]["frequencyHz"] = 1_000_000
        self.metadata["memoryDepth"] = 10000
        traces = {ch: [] for ch in (1, 2, 3, 4)}
        for i in range(10000):
            t = i * .5e-9
            phase = t % 1e-6
            inp = 2.0 if phase < 500e-9 else max(.5, 2.0 - (phase - 500e-9) * 1.5 / 10e-9)
            out = min(1.2, max(0.0, (phase - 530e-9) * 1.2 / 10e-9)) if phase < 610e-9 else 0.0
            for ch, volts in ((1, inp / 2), (2, -inp / 2), (3, out / 2), (4, -out / 2)):
                traces[ch].append((t, volts))
        def csv(path, expected):
            self.assertEqual(expected, 10000)
            return traces[int(path.stem.rsplit("CH", 1)[1])]
        with patch("asc_test.analysis.latency_analysis.read_csv", side_effect=csv):
            result = analyze_latency(Path("unused"), "latency_1", self.metadata)
        self.assertEqual(result["status"], "measured", result.get("reason"))
        self.assertEqual(result["matchedPulses"], 5)

    def test_low_sample_rate_remains_insufficient(self):
        result = self.analyze(self.traces(dt=100e-9))
        self.assertIn("Sample rate", result["reason"])

    def test_generator_mismatch_remains_insufficient(self):
        self.metadata["generator"]["channels"][0]["frequencyHz"] = 2_000_000
        self.assertIn("Generator readback", self.analyze(self.traces())["reason"])


if __name__ == "__main__":
    unittest.main()
