import json
import math
import unittest

from asc_test.analysis.generator_sweep_analysis import assess_point, build_plan, summarize_results, validate_settings


def settings(**changes):
    result = {"axis": "amplitude", "spacing": "linear",
              "start": 1, "end": .1, "step": .1, "cycles": 4,
              "minPulseWidthNs": 50, "minPointsPerPulse": 4}
    result.update(changes)
    if result["axis"] == "frequency":
        if "start" not in changes:
            result["start"] = 1000
        if "end" not in changes:
            result["end"] = 10000
        if "step" not in changes:
            result["step"] = 1000
    return result


def triangle(cycles=4, period=1000, stride=1, reverse=False, pulse_width=12, pulse_number=4):
    n = cycles * period + 1
    wave = [1 - 4 * abs((index % period) / period - .5) for index in range(n)]
    vp = [2.7 + value / 2 for value in wave]
    vn = [2.7 - value / 2 for value in wave]
    up, down = [0.0] * n, [0.0] * n
    for cycle in range(cycles):
        for pulse in range(pulse_number):
            first = cycle * period + round((pulse + 1) * period / (2 * (pulse_number + 1)))
            second = first + period // 2
            for index in range(first, min(n, first + pulse_width)):
                up[index] = 5
            for index in range(second, min(n, second + pulse_width)):
                down[index] = 5
    if reverse:
        up, down = down, up
    return {1: vp[::stride], 2: vn[::stride], 3: up[::stride], 4: down[::stride]}


class SweepPlanTests(unittest.TestCase):
    def test_linear_ascending_descending_endpoint_and_singleton(self):
        self.assertEqual(build_plan(settings(start=.1, end=.45, step=.1)), [.1, .2, .3, .4, .45])
        self.assertEqual(build_plan(settings(start=.45, end=.1, step=.1)), [.45, .35, .25, .15, .1])
        self.assertEqual(build_plan(settings(start=1, end=1)), [1])

    def test_percentage_both_directions_and_ordered_custom_points(self):
        self.assertEqual(build_plan(settings(spacing="percent", percent=100, start=1, end=5)), [1, 2, 4, 5])
        self.assertEqual(build_plan(settings(spacing="percent", percent=100, start=5, end=1)), [5, 2.5, 1.25, 1])
        self.assertEqual(build_plan(settings(spacing="custom", values=[2, 1, 2, 2])), [2, 1, 2, 2])

    def test_invalid_plans_reject_before_equipment_operations(self):
        changes = [dict(step=0), dict(end=21), dict(start=True), dict(end=math.nan),
                   dict(spacing="percent", percent=0), dict(step=.0001),
                   dict(spacing="custom", values=[]), dict(repeats=0),
                   dict(cycles=True), dict(stopOnFailure=1),
                   dict(eventLowVolts=3, eventHighVolts=2.5),
                   dict(axis="frequency", start=0), dict(axis="voltage")]
        for change in changes:
            with self.subTest(change=change), self.assertRaises(ValueError):
                build_plan(settings(**change))
        self.assertEqual(validate_settings(settings())["failureConfirmations"], 2)


class SweepAssessmentTests(unittest.TestCase):
    def assess(self, raw=None, dt=1e-8, frequency=1e5, capture=None, reference=None, **changes):
        result = assess_point(raw or triangle(), dt, frequency, settings(**changes),
                              reference, capture if capture is not None else {"acquisitionType": "NORM"})
        json.dumps(result, allow_nan=False)
        return result

    def test_normal_triangle_counts_and_actual_samples(self):
        result = self.assess()
        self.assertEqual(result["verdict"], "normal", result["reasons"])
        self.assertEqual(result["upCount"], 16)
        self.assertEqual(result["qualifiedDownCount"], 16)
        self.assertAlmostEqual(result["differentialVpp"], 2)
        self.assertAlmostEqual(result["commonModeVolts"], 2.7)
        self.assertEqual(result["referenceDensity"], {"up": 4, "down": 4})
        self.assertAlmostEqual(result["cyclesObserved"], 4)

    def test_quiet_low_outputs_establish_no_pulses_only_with_resolved_input(self):
        raw = triangle(pulse_number=0)
        self.assertEqual(self.assess(raw)["verdict"], "no-pulses")
        raw[1] = [2.7] * len(raw[1])
        raw[2] = [2.7] * len(raw[2])
        result = self.assess(raw)
        self.assertEqual(result["verdict"], "unresolved")
        self.assertIsNone(result["referenceDensity"])

    def test_swapped_outputs_and_stuck_high_are_abnormal(self):
        result = self.assess(triangle(reverse=True))
        self.assertEqual(result["verdict"], "abnormal")
        self.assertEqual(result["directionChecks"]["up"]["wrongFraction"], 1)
        raw = triangle()
        raw[3] = [5] * len(raw[3])
        result = self.assess(raw)
        self.assertEqual(result["verdict"], "abnormal")
        self.assertTrue(any("re-arm" in reason for reason in result["reasons"]))

    def test_bad_acquisition_coverage_or_resolution_cannot_claim_loss(self):
        variants = [dict(raw=triangle(pulse_number=0), dt=1e-7),
                    dict(raw=triangle(cycles=1, pulse_number=0)),
                    dict(raw=triangle(pulse_number=0), capture={"acquisitionType": "AVER"}),
                    dict(capture={}), dict(capture={"acquisitionType": "NORM", "inputClipped": True}),
                    dict(raw=triangle(period=100), frequency=1e6)]
        for options in variants:
            with self.subTest(options=list(options)):
                self.assertEqual(self.assess(**options)["verdict"], "unresolved")

    def test_short_pulses_keep_candidate_counts_and_fail_width_criterion(self):
        result = self.assess(triangle(pulse_width=2))
        self.assertEqual(result["verdict"], "abnormal")
        self.assertEqual(result["upCount"], 16)
        self.assertEqual(result["qualifiedUpCount"], 0)
        self.assertTrue(any("short-pulse" in reason for reason in result["reasons"]))

    def test_frequency_density_uses_per_cycle_counts_and_amplitude_has_no_density_limit(self):
        baseline = {"up": 4, "down": 4}
        result = self.assess(triangle(pulse_number=2), axis="frequency", reference=baseline)
        self.assertEqual(result["verdict"], "abnormal")
        self.assertEqual(result["countRatios"], {"up": .5, "down": .5})
        result = self.assess(triangle(pulse_number=2), axis="amplitude", reference=baseline)
        self.assertEqual(result["verdict"], "normal")
        fast = self.assess(triangle(period=500, pulse_number=4), frequency=2e5,
                           axis="frequency", reference=baseline)
        self.assertEqual(fast["verdict"], "normal")
        self.assertEqual(fast["countRatios"], {"up": 1, "down": 1})

    def test_direction_counts_are_not_limited_to_diagnostic_event_list(self):
        raw = triangle(cycles=64, period=256, pulse_number=20, pulse_width=3, reverse=True)
        result = self.assess(raw, frequency=1 / (256e-8), cycles=64, minPulseWidthNs=20, minPointsPerPulse=2)
        self.assertGreater(result["upCount"], 1000)
        self.assertEqual(result["directionChecks"]["up"]["wrongCount"], result["upCount"])
        self.assertEqual(result["verdict"], "abnormal")

    def test_long_record_does_not_alias_input_validity_estimator(self):
        result = self.assess(triangle(cycles=100, period=256),
                             frequency=1 / (256e-8), cycles=100)
        self.assertEqual(result["verdict"], "normal", result["reasons"])


class SweepSummaryTests(unittest.TestCase):
    def test_unknown_point_prevents_false_boundary_bracket_and_recovery_retained(self):
        rows = [{"index": i + 1, "value": i + 1, "verdict": verdict}
                for i, verdict in enumerate(("normal", "unresolved", "no-pulses", "normal"))]
        summary = summarize_results(rows, settings(start=1, end=4, step=1))
        self.assertIsNone(summary["boundary"]["bracket"])
        self.assertTrue(summary["hasRecovery"])
        self.assertEqual(summary["firstFailure"]["value"], 3)
        self.assertEqual(summary["lastNormal"]["value"], 4)

    def test_adjacent_pass_to_fail_reports_ordered_scan_interval(self):
        rows = [{"index": 1, "value": 1, "verdict": "normal"},
                {"index": 2, "value": .9, "verdict": "abnormal"}]
        summary = summarize_results(rows, settings())
        self.assertEqual(summary["boundary"]["bracket"], [1, .9])
        self.assertFalse(summary["hasRecovery"])
        self.assertEqual(summarize_results([], settings())["scannedPoints"], 0)


if __name__ == "__main__":
    unittest.main()
