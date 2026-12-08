"""Offline grouped-storage checks. No instrument connections are made."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from asc_test.storage.run_storage import configure_storage, logical_id, resolve_id
from asc_test.automation.t06_baseline import BaselineRun, load_checkpoint, resume_info, serve_t06
from asc_test.automation.t06_batch import BatchStore, register_batch_child
from asc_test.analysis.t06_pga_report import PROFILE, write_comparison_report
from asc_test.automation.threshold_encoding import THRESHOLD_ENCODING
from asc_test.automation.t06_pruning import DEFAULT_PRUNING_POLICY


CHIP = {"ch1Ctrl": 0x010d, "glbCtrl0": 0x040c, "glbCtrl1": 0, "pwCtrl": 0xb6db}
SCOPE = {"ip": "127.0.0.1", "port": 5025, "memoryDepth": 100000,
         "channels": [{"channel": n, "scaleVolts": .5 if n <= 2 else 1,
                       "offsetVolts": -2.7 if n <= 2 else -2.6} for n in range(1, 5)],
         "trigger": {"sourceChannel": 1, "slope": "rising", "levelVolts": None}}
GENERATOR = {"ip": "127.0.0.1", "port": 5555, "channel": 1, "load": "INF"}


class GroupedT06Tests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "source"
        self.archive_root = Path(self.temporary.name) / "archives"
        configure_storage(self.root, self.archive_root)
        self.store = BatchStore(self.root)

    def batch(self, **fields):
        return self.store.create({"chip": CHIP, "scope": SCOPE, "generator": GENERATOR,
                                  "gainCodes": list(range(8)), **fields})

    def test_nested_child_keeps_original_identity_for_resume_and_linking(self):
        batch = self.batch()
        job = batch["jobs"][0]
        self.store.command({"type": "reserve-job", "protocol": 1, "batchId": batch["id"],
                            "jobId": job["id"], "chip": CHIP})
        settings = {**job["settings"], "powerLevels": {key: 3 for key in ("pwrCtl", "ampIn", "pga", "sampAmp", "comp")}}
        run = BaselineRun(self.root, {"scope": SCOPE, "generator": GENERATOR,
            "thresholdEncoding": THRESHOLD_ENCODING,
            "batchContext": {"batchId": batch["id"], "jobId": job["id"]}}, CHIP, settings,
            job["firstCode"], job["lastCode"], "offline-storage-test")
        self.assertNotEqual(run.path.name, run.run_name)
        self.assertEqual(run.path.parent, Path(batch["savedPath"]))
        self.assertEqual(logical_id(run.path), run.run_name)
        group = json.loads((run.path / "group.json").read_text(encoding="utf-8"))
        self.assertEqual(group["runName"], run.run_name)
        self.assertEqual(group["actualStatus"], "running")
        register_batch_child(self.root, {"batchId": batch["id"], "jobId": job["id"]}, run.run_name)
        with patch("asc_test.automation.t06_baseline.request_archive") as archive:
            run.end("aborted", "offline interruption")
            archive.assert_not_called()
        group = json.loads((run.path / "group.json").read_text(encoding="utf-8"))
        self.assertEqual(group["actualStatus"], "aborted")
        self.assertEqual(group["completedCaptures"], 0)
        path, manifest = load_checkpoint(self.root, run.run_name)
        self.assertEqual(path, run.path)
        self.assertEqual(resume_info(path, manifest)["runName"], run.run_name)
        self.assertEqual(load_checkpoint(self.root)[0], run.path)
        loaded_path, loaded = self.store.load(batch["id"])
        self.assertEqual(loaded_path, Path(batch["savedPath"]))
        self.assertEqual(loaded["jobs"][0]["runName"], run.run_name)
        self.assertEqual(self.store.check_child(loaded, loaded["jobs"][0], run.run_name)[0], run.path)
        self.assertEqual(resolve_id(self.root, run.run_name, kind="run"), run.path)

    def test_78_condition_campaign_precreates_direct_groups_including_skipped(self):
        campaign = {"supply": {"ip": "127.0.0.1", "port": 5025, "channel": 2,
                                "rail": "board-input", "confirmed": True}}
        batch = self.batch(campaign=campaign, pruningPolicy=DEFAULT_PRUNING_POLICY)
        batch_path = Path(batch["savedPath"])
        groups = [path for path in batch_path.iterdir() if path.is_dir() and (path / ".condition.json").is_file()]
        self.assertEqual(len(batch["jobs"]), 78)
        self.assertEqual(len(groups), 78)
        self.assertFalse((batch_path / "conditions").exists())
        by_job = {}
        for folder in groups:
            self.assertTrue((folder / "README_文件说明.txt").is_file())
            slot = json.loads((folder / ".condition.json").read_text(encoding="utf-8"))
            group = json.loads((folder / "group.json").read_text(encoding="utf-8"))
            by_job[slot["jobId"]] = (folder, group)
        skipped = [job for job in batch["jobs"] if job["status"] == "skipped"]
        self.assertTrue(skipped)
        for job in skipped:
            folder, group = by_job[job["id"]]
            self.assertEqual(group["status"], "skipped")
            self.assertFalse((folder / "run.json").exists())
            self.assertFalse(list(folder.glob("code_*")))
        job = batch["jobs"][0]
        command = {"scope": SCOPE, "generator": GENERATOR, "thresholdEncoding": THRESHOLD_ENCODING,
                   "batchContext": {"batchId": batch["id"], "jobId": job["id"]}}
        run = BaselineRun(self.root, command, CHIP, job["settings"], job["firstCode"], job["lastCode"], "offline")
        self.assertEqual(run.path, by_job[job["id"]][0])
        with self.assertRaises((ValueError, FileExistsError)):
            BaselineRun(self.root, command, CHIP, job["settings"], job["firstCode"], job["lastCode"], "offline")
        self.assertTrue((run.path / "run.json").is_file())

    def test_batch_save_group_sync_failure_is_explicit(self):
        batch = self.batch()
        path, manifest = self.store.load(batch["id"])
        with patch("asc_test.automation.t06_batch.sync_batch_groups", side_effect=OSError("group metadata disk full")):
            with self.assertRaisesRegex(OSError, "group metadata disk full"):
                self.store.save(path, manifest)

    def test_managed_comparison_report_uses_nested_stable_identifiers(self):
        batch = self.batch(profile=PROFILE, gainCodes=list(range(16)))
        job = batch["jobs"][0]
        run = BaselineRun(self.root, {"scope": SCOPE, "generator": GENERATOR,
            "thresholdEncoding": THRESHOLD_ENCODING,
            "batchContext": {"batchId": batch["id"], "jobId": job["id"]}},
            CHIP, job["settings"], 1, 255, "offline-report-test")
        folder = run.path / "code_01_0008mV"
        folder.mkdir()
        entry = {"code": 1, "folder": folder.name, "inputAmplitudeVerified": True}
        assessment = {"code": 1, "nominalThresholdMillivolts": 8, "status": "ok",
            "quality": "computed", "qualityWarnings": [],
            **{direction: {"meanMillivolts": 16, "stdDevMillivolts": 1, "count": 5, "eventCount": 7}
               for direction in ("up", "down")}}
        (folder / "assessment.json").write_text(json.dumps(assessment), encoding="utf-8")
        (folder / "capture.json").write_text(json.dumps(entry), encoding="utf-8")
        run.manifest["captures"] = [entry]
        run.save()
        batch["jobs"][0].update(runName=run.run_name, status="failed")
        before = (run.path / "run.json").read_bytes()
        report = write_comparison_report(self.root, Path(batch["savedPath"]), batch)
        data = json.loads(Path(report["reportPath"]).read_text(encoding="utf-8"))
        self.assertEqual(data["thresholds"][0]["runName"], run.run_name)
        self.assertTrue((self.root / data["thresholds"][0]["assessmentFile"]).is_file())
        self.assertEqual((run.path / "run.json").read_bytes(), before)

    def test_batch_child_never_queues_its_own_archive_in_any_end_state(self):
        batch = self.batch()
        job = batch["jobs"][0]
        run = BaselineRun(self.root, {"scope": SCOPE, "generator": GENERATOR,
            "thresholdEncoding": THRESHOLD_ENCODING,
            "batchContext": {"batchId": batch["id"], "jobId": job["id"]}},
            CHIP, job["settings"], 1, 255, "offline-archive-test")
        with patch("asc_test.automation.t06_baseline.validate_pruned_completion"), patch("asc_test.automation.t06_baseline.request_archive") as archive:
            run.end("complete")
            archive.assert_not_called()
        with patch("asc_test.automation.t06_baseline.request_archive", side_effect=OSError("archive drive full")) as archive:
            run.end("aborted", "interrupted")
            run.end("failed", "capture failed")
            archive.assert_not_called()
        saved = json.loads((run.path / "run.json").read_text(encoding="utf-8"))
        self.assertNotIn("archiveRequestError", saved)
        self.assertEqual(saved["status"], "failed")
        self.assertTrue(run.marker.exists())

    def test_storage_preflight_failure_precedes_instrument_construction(self):
        class Client:
            connection = SimpleNamespace(settimeout=lambda _value: None)
            messages = []
            def send_json(self, message):
                self.messages.append(message)
            def close(self):
                pass
        client = Client()
        with patch("asc_test.automation.t06_baseline.receive", return_value={"type": "start", "protocol": 11}), \
                patch("asc_test.automation.t06_baseline.preflight_storage", side_effect=OSError("source drive unavailable")), \
                patch("asc_test.automation.t06_baseline.BaselineRun") as create, \
                patch("asc_test.automation.t06_baseline.scope_control") as instrument:
            serve_t06(client, SimpleNamespace(runs_directory=self.root), None, None, "offline")
        create.assert_not_called()
        instrument.assert_not_called()
        self.assertIn("source drive unavailable", client.messages[-1]["message"])

    def test_nonraising_archive_error_is_recorded_without_reclassifying_raw_result(self):
        batch = self.batch()
        job = batch["jobs"][0]
        run = BaselineRun(self.root, {"scope": SCOPE, "generator": GENERATOR,
            "thresholdEncoding": THRESHOLD_ENCODING}, CHIP, job["settings"], 1, 1, "offline")
        self.commit_offline_captures(run, 1)
        raw = run.path / "code_01_0008mV" / "CH1.csv"
        before = raw.read_bytes()
        failure = {"state": "error", "error": "compression helper unavailable"}
        with patch("asc_test.automation.t06_baseline.request_archive", return_value=failure), self.assertLogs(level="ERROR"):
            run.end("complete")
        self.assertEqual(run.manifest["status"], "complete")
        self.assertFalse(run.marker.exists())
        self.assertEqual(raw.read_bytes(), before)
        self.assertEqual(run.manifest["archiveRequestError"], failure["error"])
        path, manifest = self.store.load(batch["id"])
        manifest["status"] = "complete"
        for entry in manifest["jobs"]:
            entry["status"] = "complete"
        self.store.save(path, manifest)
        with patch("asc_test.automation.t06_batch.request_archive", return_value=failure), self.assertLogs(level="ERROR"):
            result = self.store.archive_checkpoint(path, manifest)
        self.assertEqual(result, failure)
        saved = json.loads((path / "batch.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["archiveRequestError"], failure["error"])
        self.assertEqual(saved["status"], "complete")
        self.assertEqual(raw.read_bytes(), before)

    def commit_offline_captures(self, run, count):
        """Write tiny real committed CSV records without a scope or sockets."""
        captures = []
        for code in range(run.manifest["firstCode"], run.manifest["firstCode"] + count):
            folder = run.path / f"code_{code:02X}_{code * 8:04d}mV"
            folder.mkdir()
            entry = {"code": code, "thresholdMillivolts": code * 8, "folder": folder.name,
                     "window": {"cycles": 2, "pointsPerChannel": 2},
                     "assessmentFile": "assessment.json", "assessmentStatus": "insufficient",
                     "pulseCounts": {"valid": True, "up": 0, "down": 0, "eventThresholdVolts": 2.5}}
            for channel in range(1, 5):
                (folder / f"CH{channel}.csv").write_text("time_s,voltage_V\n0,0\n1,1\n", encoding="utf-8")
            (folder / "assessment.json").write_text('{"status":"insufficient"}', encoding="utf-8")
            (folder / "capture.json").write_text(json.dumps({**entry,
                "thresholdEncoding": THRESHOLD_ENCODING, "scope": {"screenshotStatus": "missing"}}), encoding="utf-8")
            captures.append(entry)
        run.manifest["captures"] = captures
        run.update_pruning()
        run.save()

    def batch_with_final_complete_child(self):
        """Seed prior resolved checkpoints, then validate final real RAW files."""
        batch = self.batch(pruningPolicy=DEFAULT_PRUNING_POLICY)
        path, manifest = self.store.load(batch["id"])
        final = next(job for job in reversed(manifest["jobs"]) if job["status"] != "skipped")
        for job in manifest["jobs"]:
            if job["id"] != final["id"] and job["status"] != "skipped":
                job.update(status="complete", completedCaptures=5)
        final["status"] = "active"
        manifest["status"] = "running"
        self.store.save(path, manifest)
        context = {"batchId": batch["id"], "jobId": final["id"]}
        run = BaselineRun(self.root, {"scope": SCOPE, "generator": GENERATOR,
            "thresholdEncoding": THRESHOLD_ENCODING, "pruningPolicy": DEFAULT_PRUNING_POLICY,
            "batchContext": context}, CHIP, final["settings"], final["firstCode"], final["lastCode"], "offline-final")
        self.commit_offline_captures(run, 5)
        final["runName"] = run.run_name
        self.store.save(path, manifest)
        with patch("asc_test.automation.t06_baseline.request_archive") as child_archive:
            run.end("complete")
        child_archive.assert_not_called()
        return batch, path, final, run

    def test_last_finish_queues_once_and_duplicate_finish_preserves_batch_bytes(self):
        batch, path, job, run = self.batch_with_final_complete_child()
        command = {"type": "finish-job", "protocol": 1, "batchId": batch["id"], "jobId": job["id"]}
        raw_before = (run.path / "run.json").read_bytes()
        with patch("asc_test.automation.t06_batch.request_archive", return_value={"state": "queued"}) as archive:
            state, result = self.store.command(command)
            self.assertEqual(state, "job-finished")
            self.assertEqual(result["batch"]["status"], "complete")
            archive.assert_called_once_with(path)
            before = (path / "batch.json").read_bytes()
            self.store.command(command)
            self.assertEqual((path / "batch.json").read_bytes(), before)
            archive.assert_called_once_with(path)
        self.assertEqual((run.path / "run.json").read_bytes(), raw_before)

    def test_status_reconciliation_discovers_final_child_and_queues_once(self):
        batch, path, _, _ = self.batch_with_final_complete_child()
        command = {"type": "status", "protocol": 1, "batchId": batch["id"]}
        with patch("asc_test.automation.t06_batch.request_archive", return_value={"state": "queued"}) as archive:
            _, result = self.store.command(command)
            self.assertEqual(result["batch"]["status"], "complete")
            archive.assert_called_once_with(path)
            before = (path / "batch.json").read_bytes()
            self.store.command(command)
            self.assertEqual((path / "batch.json").read_bytes(), before)
            archive.assert_called_once_with(path)

    def test_standalone_pause_and_failure_keep_progress_without_archive(self):
        batch = self.batch()
        for status in ("aborted", "failed"):
            with self.subTest(status=status):
                run = BaselineRun(self.root, {"scope": SCOPE, "generator": GENERATOR,
                    "thresholdEncoding": THRESHOLD_ENCODING}, CHIP, batch["jobs"][0]["settings"], 1, 2, "offline")
                self.commit_offline_captures(run, 1)
                csv_path = run.path / "code_01_0008mV" / "CH1.csv"
                before = csv_path.read_bytes()
                with patch("asc_test.automation.t06_baseline.request_archive") as archive:
                    run.end(status, "not finished")
                archive.assert_not_called()
                self.assertTrue(run.marker.exists())
                self.assertEqual(csv_path.read_bytes(), before)
                self.assertEqual(load_checkpoint(self.root, run.run_name)[1]["status"], status)

    def test_batch_abort_failed_checkpoint_and_partial_comparison_report_do_not_queue(self):
        batch = self.batch(profile=PROFILE, gainCodes=list(range(16)))
        path, manifest = self.store.load(batch["id"])
        with patch("asc_test.automation.t06_batch.request_archive") as archive:
            _, result = self.store.command({"type": "abort", "protocol": 1, "profile": PROFILE, "batchId": batch["id"]})
            self.assertEqual(result["batch"]["status"], "aborted")
            path, manifest = self.store.load(batch["id"], profile=PROFILE)
            manifest.update(status="failed")
            manifest["jobs"][0]["status"] = "failed"
            self.store.save(path, manifest)
            deferred = self.store.archive_checkpoint(path, manifest)
            self.assertFalse(deferred["queued"])
            self.assertEqual(deferred["reason"], "campaign-not-complete")
            _, result = self.store.command({"type": "comparison-report", "protocol": 1,
                "profile": PROFILE, "batchId": batch["id"]})
            self.assertTrue(Path(result["report"]["reportPath"]).is_file())
            archive.assert_not_called()

    def test_false_complete_batch_with_unresolved_job_does_not_queue(self):
        batch = self.batch()
        path, manifest = self.store.load(batch["id"])
        manifest["status"] = "complete"
        with patch("asc_test.automation.t06_batch.request_archive") as archive:
            result = self.store.archive_checkpoint(path, manifest)
        archive.assert_not_called()
        self.assertFalse(result["queued"])

    def test_final_archive_exception_keeps_completed_batch_and_raw(self):
        batch, path, job, run = self.batch_with_final_complete_child()
        raw = run.path / "code_01_0008mV" / "CH1.csv"
        before = raw.read_bytes()
        with patch("asc_test.automation.t06_batch.request_archive", side_effect=OSError("archive drive full")), self.assertLogs(level="ERROR"):
            _, result = self.store.command({"type": "finish-job", "protocol": 1, "batchId": batch["id"], "jobId": job["id"]})
        self.assertEqual(result["batch"]["status"], "complete")
        self.assertEqual(result["batch"]["archiveRequestError"], "archive drive full")
        self.assertFalse(run.marker.exists())
        self.assertEqual(raw.read_bytes(), before)

    def test_completed_archive_request_retries_on_status_after_storage_recovers(self):
        batch, path, job, run = self.batch_with_final_complete_child()
        finish = {"type": "finish-job", "protocol": 1, "batchId": batch["id"], "jobId": job["id"]}
        status = {"type": "status", "protocol": 1, "batchId": batch["id"]}
        raw = run.path / "code_01_0008mV" / "CH1.csv"
        raw_before = raw.read_bytes()
        run_before = (run.path / "run.json").read_bytes()
        with patch("asc_test.automation.t06_batch.request_archive", side_effect=OSError("archive storage unavailable")) as failed, \
                self.assertLogs(level="ERROR"):
            _, result = self.store.command(finish)
        failed.assert_called_once_with(path)
        self.assertEqual(result["batch"]["status"], "complete")
        self.assertEqual(result["batch"]["archiveRequestError"], "archive storage unavailable")
        self.assertFalse(run.marker.exists())

        def recovered_request(target):
            self.assertEqual(target, path)
            saved = json.loads((path / "batch.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["status"], "complete")
            self.assertNotIn("archiveRequestError", saved)
            return {"state": "queued"}

        with patch("asc_test.automation.t06_batch.request_archive", side_effect=recovered_request) as archive:
            _, recovered = self.store.command(status)
            self.assertEqual(recovered["batch"]["status"], "complete")
            self.assertNotIn("archiveRequestError", recovered["batch"])
            archive.assert_called_once_with(path)
            saved_after_retry = (path / "batch.json").read_bytes()
            self.store.command(status)
            self.store.command(finish)
            archive.assert_called_once_with(path)
            self.assertEqual((path / "batch.json").read_bytes(), saved_after_retry)
        self.assertEqual(raw.read_bytes(), raw_before)
        self.assertEqual((run.path / "run.json").read_bytes(), run_before)


if __name__ == "__main__":
    unittest.main()
