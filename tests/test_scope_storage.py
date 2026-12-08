"""Offline manual-capture external storage and startup safety checks."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from asc_test.storage.run_storage import configure_storage, resolve_id
from scope_bridge import (ScopeCaptureStore, ScopeBridgeHandler, storage_health,
                          validate_startup_storage, latest_assessable_run, initialize_storage_for_service)
import test_scope_bridge as capture_fixtures
from scope_bridge import RigolScope


class ManualStorageTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "source"
        self.archive = Path(self.temporary.name) / "archives"
        configure_storage(self.root, self.archive)

    def test_archive_failure_does_not_mark_complete_raw_capture_incomplete(self):
        store = ScopeCaptureStore(self.root, "32mV")
        self.addCleanup(store.close)
        connection = capture_fixtures.ScpiConnection(capture_fixtures.ScopeCaptureTests.full_record(points=7))
        with patch("scope_bridge.socket.create_connection", return_value=connection), \
                patch.object(RigolScope, "capture_image", return_value=b"\xff\xd8\xffTEST"):
            capture = RigolScope("127.0.0.1", 5025).capture_stopped(emit=store.write_event)
        with patch("scope_bridge.request_archive", side_effect=OSError("archive disk full")), \
                self.assertLogs(level="ERROR"):
            result = store.finish(capture, "offline")
        self.assertFalse(store.marker.exists())
        self.assertEqual(result["archive"]["state"], "error")
        self.assertEqual(result["archive"]["error"], "archive disk full")
        metadata = json.loads((store.directory / f"{store.base_name}.json").read_text(encoding="utf-8"))
        self.assertTrue(metadata["complete"])
        self.assertIn(f"{store.base_name}.json", metadata["files"])
        self.assertIn(f"{store.base_name}.jpg", metadata["requiredFiles"])
        raw_name = f"{store.base_name}_CH1.csv"
        self.assertEqual(metadata["rawFiles"][raw_name]["points"], 7)
        self.assertEqual(metadata["rawFiles"][raw_name]["bytes"], (store.directory / raw_name).stat().st_size)
        self.assertEqual(resolve_id(self.root, "32mV_1", "manual"), store.directory)
        self.assertNotEqual(store.directory.name, "32mV_1")

    def test_managed_store_preserves_freeform_labels_and_numbering(self):
        first = ScopeCaptureStore(self.root, "阈值 32mV")
        second = ScopeCaptureStore(self.root, "阈值 32mV")
        self.assertEqual((first.trial, second.trial), (1, 2))
        self.assertEqual(resolve_id(self.root, first.base_name, "manual"), first.directory)

    def test_required_screenshot_keeps_raw_metadata_and_incomplete_marker(self):
        with patch("scope_bridge.capture_save_policy", return_value={"version": 1, "requireScreenshot": True}):
            store = ScopeCaptureStore(self.root, "32mV")
        self.addCleanup(store.close)
        connection = capture_fixtures.ScpiConnection(capture_fixtures.ScopeCaptureTests.full_record(points=7))
        with patch("scope_bridge.socket.create_connection", return_value=connection), \
                patch.object(RigolScope, "capture_image", side_effect=TimeoutError("image unavailable")):
            capture = RigolScope("127.0.0.1", 5025).capture_stopped(emit=store.write_event, screenshot_attempts=1)
        with self.assertRaisesRegex(ValueError, "RAW CSV and metadata retained.*required screenshot"):
            store.finish(capture, "offline")
        self.assertTrue(store.marker.exists())
        metadata = json.loads((store.directory / f"{store.base_name}.json").read_text(encoding="utf-8"))
        self.assertFalse(metadata["complete"])
        self.assertEqual(metadata["screenshotStatus"], "missing")
        self.assertIn(f"{store.base_name}.jpg", metadata["requiredFiles"])
        self.assertNotIn(f"{store.base_name}.jpg", metadata["files"])
        self.assertTrue(metadata["captureSavePolicy"]["requireScreenshot"])
        self.assertTrue((store.directory / f"{store.base_name}_CH1.csv").is_file())
        self.assertFalse((store.directory / f"{store.base_name}.jpg").exists())

    def test_failed_capture_keeps_original_failure_without_requesting_archive(self):
        store = ScopeCaptureStore(self.root, "32mV")
        self.addCleanup(store.close)
        with patch("scope_bridge.request_archive", side_effect=OSError("archive offline")) as archive:
            store.fail(ValueError("capture transfer lost"), "reading raw")
        archive.assert_not_called()
        self.assertIn("capture transfer lost", store.marker.read_text())
        self.assertNotIn("archive offline", store.marker.read_text())
        self.assertFalse((store.directory / f"{store.base_name}.json").exists())

    def test_failed_manual_capture_retains_received_csv_without_background_archive(self):
        store = ScopeCaptureStore(self.root, "partial")
        self.addCleanup(store.close)
        raw = store.directory / f"{store.base_name}_CH1.csv"
        raw.write_bytes(b"time_s,voltage_V\n0,0\n")
        before = raw.read_bytes()
        with patch("scope_bridge.request_archive") as archive:
            store.fail(TimeoutError("raw read timeout"), "reading CH2")
        archive.assert_not_called()
        self.assertTrue(store.marker.exists())
        self.assertEqual(raw.read_bytes(), before)
        self.assertIn("reading CH2", store.marker.read_text())

    def test_missing_persisted_raw_file_prevents_manual_complete_marker_removal(self):
        store = ScopeCaptureStore(self.root, "32mV")
        self.addCleanup(store.close)
        connection = capture_fixtures.ScpiConnection(capture_fixtures.ScopeCaptureTests.full_record(points=7))
        with patch("scope_bridge.socket.create_connection", return_value=connection), \
                patch.object(RigolScope, "capture_image", return_value=b"\xff\xd8\xffTEST"):
            capture = RigolScope("127.0.0.1", 5025).capture_stopped(emit=store.write_event)
        store.close_channel()
        (store.directory / f"{store.base_name}_CH1.csv").unlink()
        with self.assertRaisesRegex(ValueError, "Missing required saved capture file"):
            store.finish(capture, "offline")
        self.assertTrue(store.marker.exists())
        self.assertFalse((store.directory / f"{store.base_name}.json").exists())

    def test_managed_protocol_two_rejected_before_scope_or_generator_access(self):
        class Client:
            def __init__(self):
                self.frames = [(1, json.dumps({"type": "capture-save", "protocol": 2}).encode()), (8, b"")]
                self.messages = []
            def read_frame(self):
                return self.frames.pop(0)
            def send_json(self, message):
                self.messages.append(message)
            def close(self):
                pass
        handler = object.__new__(ScopeBridgeHandler)
        handler.bridge = SimpleNamespace(runs_directory=self.root, stopping=SimpleNamespace(is_set=lambda: False))
        client = Client()
        with patch("scope_bridge.RigolScope") as scope, patch("scope_bridge.RigolGenerator") as generator:
            handler.handle_scope_control(client)
        scope.assert_not_called()
        generator.assert_not_called()
        self.assertEqual(client.messages[0]["state"], "error")
        self.assertIn("protocol 3", client.messages[0]["message"])

    def test_latest_manual_assessment_returns_stable_id_for_grouped_path(self):
        store = ScopeCaptureStore(self.root, "32mV")
        for channel in (1, 2, 3, 4):
            (store.directory / f"{store.base_name}_CH{channel}.csv").write_text("time_s,voltage_V\n0,0\n")
        (store.directory / f"{store.base_name}.json").write_text(json.dumps(
            {"complete": True, "threshold": "32mV", "trial": 1, "savedAt": 100}), encoding="utf-8")
        store.marker.unlink()
        self.assertEqual(latest_assessable_run(self.root), store.base_name)

    def test_health_statuses_are_bounded_and_invalid_status_is_visible(self):
        for index in range(15):
            folder = self.archive / f"campaign_{index:02d}"
            folder.mkdir()
            path = folder / ".archive-status.json"
            path.write_text(json.dumps({"state": "verified", "verified": True, "bytesProcessed": index}))
            os.utime(path, (100 + index, 100 + index))
        broken = self.archive / "campaign_14" / ".archive-status.json"
        broken.write_text("{broken")
        os.utime(broken, (1000, 1000))
        health = storage_health(self.root, self.archive)
        self.assertTrue(health["sourceAvailable"])
        self.assertTrue(health["groupedStorage"])
        self.assertEqual(health["archiveRoot"], str(self.archive))
        self.assertEqual(len(health["archiveStatuses"]), 10)
        self.assertEqual(health["archiveStatuses"][0]["state"], "error")
        self.assertEqual(health["storageStatus"], "degraded")
        with patch("scope_bridge.preflight_storage", side_effect=OSError("drive removed")):
            missing = storage_health(self.root, self.archive)
        self.assertFalse(missing["sourceAvailable"])
        self.assertIn("drive removed", missing["sourceError"])

    def test_default_startup_requires_authoritative_matching_drive_identity(self):
        project = Path(self.temporary.name) / "storage-config.json"
        source_config = json.loads((self.root / ".storage-config.json").read_text())
        original_serial = source_config.get("volumeSerialNumber", "AABBCCDD")
        mismatched_serial = "00000000" if original_serial != "00000000" else "FFFFFFFF"
        expected = {**source_config, "volumeSerialNumber": original_serial}
        project.write_text(json.dumps({**expected, "volumeSerialNumber": mismatched_serial}))
        with patch("scope_bridge.DEFAULT_RUNS_DIRECTORY", self.root), \
                patch("scope_bridge.preflight_storage") as preflight:
            with self.assertRaisesRegex(SystemExit, "recorded storage"):
                validate_startup_storage(self.root, self.archive, project)
            preflight.assert_not_called()
            project.write_text(json.dumps(expected))
            if "volumeSerialNumber" not in source_config:
                (self.root / ".storage-config.json").write_text(json.dumps(expected))
            validate_startup_storage(self.root, self.archive, project)
            preflight.assert_called_once_with(self.root)
        project.unlink()
        with patch("scope_bridge.DEFAULT_RUNS_DIRECTORY", self.root):
            with self.assertRaisesRegex(SystemExit, "Source storage validation failed"):
                validate_startup_storage(self.root, self.archive, project)

    def test_default_startup_does_not_initialize_missing_source_configuration(self):
        project = Path(self.temporary.name) / "storage-config.json"
        project.write_text(json.dumps({"layoutVersion": 1, "sourceRoot": str(self.root),
            "archiveRoot": str(self.archive), "volumeSerialNumber": "AABBCCDD"}))
        (self.root / ".storage-config.json").unlink()
        with patch("scope_bridge.DEFAULT_RUNS_DIRECTORY", self.root), patch("scope_bridge.configure_storage") as create:
            with self.assertRaises(SystemExit):
                validate_startup_storage(self.root, self.archive, project)
            create.assert_not_called()
        self.assertFalse((self.root / ".storage-config.json").exists())

    def test_maintenance_block_refuses_startup_without_external_volume_access(self):
        project = Path(self.temporary.name) / "storage-config.json"
        project.write_text(json.dumps({"maintenance": {"blocked": True,
            "reason": "USB storage write failed; inspect cable", "since": "2026-11-30T11:35:00+08:00"}}))
        with patch("scope_bridge.DEFAULT_RUNS_DIRECTORY", self.root), \
                patch("scope_bridge.is_managed") as inspect, patch("scope_bridge.preflight_storage") as preflight:
            with self.assertRaisesRegex(SystemExit, "blocked for maintenance.*USB"):
                validate_startup_storage(self.root, self.archive, project)
        inspect.assert_not_called()
        preflight.assert_not_called()

    def test_maintenance_health_is_blocked_without_inspecting_external_volume(self):
        project = Path(self.temporary.name) / "storage-config.json"
        project.write_text(json.dumps({"maintenance": {"blocked": True,
            "reason": "Delayed Write Failed", "since": "2026-11-30T11:35:00+08:00"}}))
        with patch("scope_bridge.DEFAULT_RUNS_DIRECTORY", self.root), \
                patch("scope_bridge.is_managed") as inspect, patch("scope_bridge.os.scandir") as scan:
            health = storage_health(self.root, self.archive, project)
        inspect.assert_not_called()
        scan.assert_not_called()
        self.assertEqual(health["storageStatus"], "blocked")
        self.assertFalse(health["sourceAvailable"])
        self.assertEqual(health["sourceError"], "Delayed Write Failed")
        self.assertEqual(health["maintenance"]["since"], "2026-11-30T11:35:00+08:00")

    def test_maintenance_prevents_manual_store_before_source_preflight(self):
        with patch("scope_bridge.storage_maintenance_block", return_value={"reason": "IO failure"}), \
                patch("scope_bridge.preflight_storage") as preflight:
            with self.assertRaisesRegex(OSError, "blocked for maintenance.*IO failure"):
                ScopeCaptureStore(self.root, "32mV")
        preflight.assert_not_called()

    def test_service_initialization_stays_available_when_storage_validation_fails(self):
        for failure in (SystemExit("maintenance blocked"), OSError("drive missing"), ValueError("bad volume identity")):
            with self.subTest(failure=type(failure).__name__), \
                    patch("scope_bridge.validate_startup_storage", side_effect=failure), \
                    self.assertLogs(level="WARNING"):
                self.assertFalse(initialize_storage_for_service(self.root, self.archive))
        with patch("scope_bridge.validate_startup_storage") as validate:
            self.assertTrue(initialize_storage_for_service(self.root, self.archive))
        validate.assert_called_once_with(self.root, self.archive)

    def test_service_main_binds_while_storage_blocked_without_archive_or_hardware_access(self):
        import scope_bridge
        arguments = SimpleNamespace(scope_ip="127.0.0.1", scope_port=5025, interval_ms=1000,
            bind="127.0.0.1", allow_insecure_remote=False, access_key="", tls_cert="", tls_key="",
            runs_dir=self.root, archive_dir=self.archive, allowed_origins=[], port=8765)
        with patch("scope_bridge.parse_args", return_value=arguments), \
                patch("scope_bridge.validate_startup_storage", side_effect=SystemExit("maintenance blocked")), \
                patch("scope_bridge.is_managed") as inspect, \
                patch("scope_bridge.threading.Thread") as worker, \
                patch("scope_bridge.BridgeHttpServer") as server, \
                patch("scope_bridge.RigolScope") as scope, \
                patch("scope_bridge.RigolGenerator") as generator, \
                patch("run_archive.retry_pending") as retry:
            self.assertEqual(scope_bridge.main(), 0)
        server.assert_called_once()
        server.return_value.serve_forever.assert_called_once_with(poll_interval=.5)
        worker.return_value.start.assert_called_once()
        inspect.assert_not_called()
        retry.assert_not_called()
        scope.assert_not_called()
        generator.assert_not_called()


if __name__ == "__main__":
    unittest.main()
