import copy
import csv
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from asc_test.analysis.t06_pga_report import PROFILE, input_amplitude_diagnostic, write_comparison_report
from asc_test.automation.t06_pruning import PGA_GAINS


class PgaReportTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.batch = self.root / "20261126_180000_000001_T06_PGA_compare"
        self.batch.mkdir()
        self.manifest = {"profile": PROFILE, "testItem": "T06_PGA_compare", "id": self.batch.name, "status": "aborted",
                         "jobs": [{"id": f"job_{code + 1:03d}", "settings": {"gainCode": code},
                                   "runName": None, "status": "planned"} for code in range(16)]}

    def save_child(self, gain, specs, *, skipped=None):
        child = self.root / f"20261126_180001_{gain:06d}_T06_CH1_baseline"
        child.mkdir()
        job = self.manifest["jobs"][gain]
        job.update(runName=child.name, status="failed")
        captures = []
        for code, spec in specs.items():
            folder = child / f"code_{code:02X}_{code * 8:04d}mV"
            folder.mkdir()
            expected = code * 8 / PGA_GAINS[gain]
            reading = {"status": "ok", "quality": "computed", "qualityWarnings": [],
                       "code": code, "nominalThresholdMillivolts": code * 8}
            for direction, ratio in (("up", spec.get("upRatio", 1)), ("down", spec.get("downRatio", 1))):
                reading[direction] = {"meanMillivolts": expected * ratio, "stdDevMillivolts": spec.get("spread", 1),
                                      "eventCount": 8, "count": 6, "reason": None}
            reading.update(spec.get("assessment", {}))
            if spec.get("text") is not None:
                (folder / "assessment.json").write_text(spec["text"], encoding="utf-8")
            elif not spec.get("missing"):
                (folder / "assessment.json").write_text(json.dumps(reading), encoding="utf-8")
            entry = {"code": code, "folder": folder.name, "inputAmplitudeVerified": spec.get("amplitude", True)}
            captures.append(entry)
            (folder / "capture.json").write_text(json.dumps({**entry, "window": {"pointsPerChannel": 100000}}), encoding="utf-8")
            for channel in range(1, 5):
                (folder / f"CH{channel}.csv").write_text("time_s,voltage_V\n0,0\n1e-8,1\n", encoding="ascii")
        run = {"batchContext": {"batchId": self.batch.name, "jobId": job["id"]}, "status": "aborted", "captures": captures,
               "pruning": {"skippedRanges": skipped or []}}
        (child / "run.json").write_text(json.dumps(run), encoding="utf-8")
        return child

    def read_report(self):
        result = write_comparison_report(self.root, self.batch, self.manifest)
        return result, json.loads(Path(result["reportPath"]).read_text(encoding="utf-8"))

    def test_equal_gain_pair_uses_only_common_eligible_codes(self):
        self.save_child(0, {1: {"upRatio": 1.1, "downRatio": 1.2, "spread": 2},
                            2: {}, 3: {"amplitude": False}})
        self.save_child(11, {1: {"upRatio": 1.01, "downRatio": 1.02, "spread": .5}, 3: {}, 4: {}})
        result, report = self.read_report()
        pair = report["matchedPairs"][0]
        self.assertEqual(pair["commonEligibleCodes"], [1])
        self.assertAlmostEqual(pair["normal"]["medianAbsoluteErrorPercent"], 15)
        self.assertAlmostEqual(pair["lowNoise"]["medianAbsoluteErrorPercent"], 1.5)
        self.assertEqual(pair["normal"]["medianStepStdDevMillivolts"], 2)
        self.assertEqual(pair["lowNoise"]["medianStepStdDevMillivolts"], .5)
        self.assertEqual(result["matchedPairCount"], 1)
        self.assertEqual(result["capturedThresholdCount"], 6)
        self.assertEqual(result["eligibleThresholdCount"], 5)
        self.assertIsNone(report["automaticSelection"])
        self.assertEqual(len(report["matchedPairs"]), 5)
        self.assertTrue(all(pair["normalGainCode"] not in (2, 6, 7) for pair in report["matchedPairs"]))

    def test_no_events_missing_nan_and_warning_results_are_retained_without_zero_fill(self):
        no_events = {"status": "insufficient", "quality": "insufficient",
                     "up": {"eventCount": 0, "count": 0, "meanMillivolts": None, "reason": "no-events"},
                     "down": {"eventCount": 0, "count": 0, "meanMillivolts": None, "reason": "no-events"}}
        self.save_child(8, {1: {"assessment": no_events}, 2: {"missing": True},
                            3: {"text": '{"status":"ok","up":{"meanMillivolts":NaN}}'},
                            4: {"assessment": {"quality": "review-required", "qualityWarnings": ["ripple"]}}})
        result, report = self.read_report()
        self.assertEqual(result["capturedThresholdCount"], 4)
        self.assertEqual(result["eligibleThresholdCount"], 0)
        rows = report["thresholds"]
        self.assertIsNone(rows[0]["upMeanMillivolts"])
        self.assertEqual(rows[0]["upEventCount"], 0)
        self.assertEqual(rows[0]["upReason"], "no-events")
        self.assertTrue(all(row["exclusionReasons"] for row in rows))
        with Path(result["thresholdsPath"]).open(encoding="utf-8-sig", newline="") as stream:
            csv_rows = list(csv.DictReader(stream))
        self.assertEqual(len(csv_rows), 4)
        self.assertEqual(csv_rows[0]["upMeanMillivolts"], "")
        self.assertEqual(csv_rows[0]["upEventCount"], "0")

    def test_report_writes_only_derived_files_and_records_real_pruned_codes(self):
        child = self.save_child(8, {1: {}, 2: {}}, skipped=[{"firstCode": 3, "lastCode": 255}])
        before = {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in child.rglob("*") if path.is_file()}
        manifest_before = copy.deepcopy(self.manifest)
        result, report = self.read_report()
        after = {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in child.rglob("*") if path.is_file()}
        self.assertEqual(before, after)
        self.assertEqual(self.manifest, manifest_before)
        self.assertEqual(report["gains"][8]["prunedThresholdCount"], 253)
        self.assertEqual(report["gains"][8]["pendingThresholdCount"], 0)
        self.assertEqual(report["gains"][0]["pendingThresholdCount"], 255)
        self.assertEqual(len(report["thresholds"]), 2)
        self.assertTrue(Path(result["reportPath"]).is_relative_to(self.batch / "analysis"))
        self.assertEqual(sorted(path.name for path in (self.batch / "analysis").iterdir()),
                         ["comparison.json", "matched_pairs.csv", "thresholds.csv"])

    def test_missing_or_mismatched_child_does_not_block_other_jobs(self):
        child = self.save_child(0, {1: {}})
        run_path = child / "run.json"
        run = json.loads(run_path.read_text())
        run["batchContext"]["jobId"] = "job_002"
        run_path.write_text(json.dumps(run))
        self.save_child(11, {1: {}})
        self.manifest["jobs"][2]["runName"] = "20261126_180001_000002_T06_CH1_baseline"
        result, report = self.read_report()
        self.assertEqual(result["capturedThresholdCount"], 1)
        self.assertEqual(result["warningCount"], 2)
        self.assertEqual(report["matchedPairs"][0]["commonThresholdCount"], 0)

    def test_batch_and_source_path_traversal_are_rejected_without_reading_outside(self):
        wrong = {**self.manifest, "profile": "other"}
        with self.assertRaises(ValueError):
            write_comparison_report(self.root, self.batch, wrong)
        outside = self.root / "outside"
        outside.mkdir()
        with self.assertRaises(ValueError):
            write_comparison_report(outside, self.batch, self.manifest)
        child = self.save_child(0, {1: {}})
        run_path = child / "run.json"
        run = json.loads(run_path.read_text())
        run["captures"][0]["folder"] = "../../outside"
        run_path.write_text(json.dumps(run))
        self.manifest["jobs"][1]["runName"] = "../outside"
        _, report = self.read_report()
        self.assertFalse(report["thresholds"][0]["eligibleForComparison"])
        self.assertEqual(report["gains"][1]["capturedThresholdCount"], 0)
        self.assertFalse((outside / "analysis").exists())

    def triangle_diagnostic_records(self):
        metadata = {"settings": {"frequencyHz": 1000, "amplitudeVpp": 1},
                    "window": {"sampleIntervalSeconds": 20e-9, "inputDifferentialVpp": 1.44},
                    "inputAmplitudeVerified": False}
        fits = [{"status": "ok", "direction": direction, "slopeVoltsPerSample": sign * .975 / 25000,
                 "residualRmsMillivolts": 6.5, "sampleCount": 22000, "startSample": index * 25000 + 1000,
                 "endSampleExclusive": index * 25000 + 24000}
                for index, (direction, sign) in enumerate((("up", 1), ("down", -1), ("up", 1), ("down", -1)))]
        return metadata, {"rampFits": fits}

    def test_triangle_body_diagnostic_preserves_extrema_and_does_not_override_rejection(self):
        metadata, assessment = self.triangle_diagnostic_records()
        original = copy.deepcopy((metadata, assessment))
        diagnostic = input_amplitude_diagnostic(metadata, assessment)
        self.assertEqual(diagnostic["status"], "estimated")
        self.assertAlmostEqual(diagnostic["bodyAmplitudeVpp"], .975)
        self.assertEqual(diagnostic["rawPeakToPeakVolts"], 1.44)
        self.assertTrue(diagnostic["bodyMatchesSetpoint"])
        self.assertFalse(diagnostic["overridesSavedAmplitudeFlag"])
        self.assertIn("raw-excursions-disagree-with-triangle-body", diagnostic["warnings"])
        self.assertEqual((metadata, assessment), original)
        child = self.save_child(0, {1: {"amplitude": False, "assessment": assessment}})
        target = child / "code_01_0008mV" / "capture.json"
        capture = json.loads(target.read_text())
        target.write_text(json.dumps({**capture, **metadata}))
        _, report = self.read_report()
        row = report["thresholds"][0]
        self.assertAlmostEqual(row["triangleBodyAmplitudeVpp"], .975)
        self.assertFalse(row["eligibleForComparison"])
        self.assertIn("input-amplitude-not-verified", row["exclusionReasons"])

    def test_triangle_body_requires_full_clean_ramps_and_preserves_real_amplitude_mismatch(self):
        metadata, assessment = self.triangle_diagnostic_records()
        for fit in assessment["rampFits"]:
            fit["slopeVoltsPerSample"] *= .5
            fit["residualRmsMillivolts"] = 1
        diagnostic = input_amplitude_diagnostic(metadata, assessment)
        self.assertEqual(diagnostic["status"], "estimated")
        self.assertFalse(diagnostic["bodyMatchesSetpoint"])
        for damaged in (
                {"rampFits": assessment["rampFits"][:1]},
                {"rampFits": [{**fit, "sampleCount": 2} for fit in assessment["rampFits"]]},
                {"rampFits": [{**fit, "residualRmsMillivolts": 100} for fit in assessment["rampFits"]]},
                {"rampFits": [{**fit, "slopeVoltsPerSample": float('nan')} for fit in assessment["rampFits"]]}):
            with self.subTest(damaged=damaged):
                self.assertEqual(input_amplitude_diagnostic(metadata, damaged)["status"], "insufficient")


if __name__ == "__main__":
    unittest.main()
