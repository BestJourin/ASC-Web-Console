import base64
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from asc_test.automation.quiet_noise import RawQuietBlock, QuietNoiseRun, serve_quiet_noise, validate_settings


def start_command(**overrides):
    chip = {"chipChannel": 0, "ch1Ctrl": 0x080d, "glbCtrl0": 12, "glbCtrl1": 0, "pwCtrl": 0x36db}
    command = {"type": "start", "protocol": 1, "chipChannel": 0, "chip": chip,
        "settings": {"blocks": 2, "windowSeconds": .001, "eventHighVolts": 2.5,
                     "eventLowVolts": 1, "minimumPulseWidthSeconds": 100e-9, "minimumPointsPerPulse": 8},
        "scope": {"ip": "127.0.0.1", "port": 5025, "memoryDepth": 10000,
                  "channels": [{"channel": i, "scaleVolts": .5 if i < 3 else 1,
                                "offsetVolts": -2.7 if i < 3 else -2.6, "probeRatio": 10} for i in range(1, 5)],
                  "trigger": {"sourceChannel": 1, "slope": "rising", "levelVolts": None}},
        "operatorConfirmation": {"quietInputConfirmed": True, "expectedCommonModeVolts": 2.7},
        "webBuild": "offline-test"}
    command.update(overrides)
    return command


def vout_command(channel=0, sample_pd=1):
    command = start_command(chipChannel=channel)
    command["settings"] = {"blocks": 2, "windowSeconds": .001,
                           "measurementMode": "vout", "voutSamplePd": sample_pd}
    command["chip"] = {**command["chip"], "chipChannel": channel,
                       "glbCtrl0": (4 + channel) << 13, "glbCtrl1": sample_pd << 11}
    command["scope"]["channels"] = command["scope"]["channels"][:3]
    return command


class FakeConnection:
    def __init__(self):
        self.timeouts = []

    def settimeout(self, seconds):
        self.timeouts.append(seconds)


class FakeClient:
    def __init__(self, messages):
        self.messages = list(messages)
        self.responses = []
        self.connection = FakeConnection()
        self.closed = False

    def read_frame(self):
        if not self.messages:
            raise EOFError("offline browser disconnected")
        item = self.messages.pop(0)
        if isinstance(item, BaseException):
            raise item
        return 1, json.dumps(item).encode()

    def send_json(self, value):
        # Exercise actual finite JSON serialization at the protocol boundary.
        json.dumps(value, allow_nan=False)
        self.responses.append(value)

    def close(self):
        self.closed = True


class FakeBridge:
    def __init__(self, path):
        self.runs_directory = Path(path)
        self.scope_control_lock = threading.Lock()
        self.generator_control_lock = threading.Lock()
        self.supply_control_lock = threading.Lock()
        self.stopping = threading.Event()


class FakeScope:
    instances = []
    mode = "NORM"
    missing_image = False
    mismatch = False
    fail_second = False
    dt = 10e-9

    def __init__(self, ip, port):
        self.ip, self.port = ip, port
        self.calls = []
        self.capture_count = 0
        self.__class__.instances.append(self)

    def configure(self, command, **options):
        self.calls.append(("configure", command, options))
        self.enabled_channels = command.get("enabledChannels", [1, 2, 3, 4])
        return {"mismatches": ["CH3 probe ratio readback mismatch"] if self.mismatch else [],
                "settings": {"enabledChannels": self.enabled_channels, "channels": command["channels"],
                             "trigger": command["trigger"], "timebaseSeconds": command["timebaseSeconds"]}}

    def acquisition(self, command, **options):
        self.calls.append(("acquisition", command, options))
        return {"acquisition": {"triggerStatusBefore": "RUN" if command["type"] == "stop" else "STOP",
                                "triggerStatus": "STOP" if command["type"] == "stop" else "AUTO",
                                "memoryDepth": 10000, "sampleRate": 1 / self.dt}}

    def capture_stopped(self, emit, **options):
        self.calls.append(("capture_stopped", {}, options))
        self.capture_count += 1
        n, dt = 10000, self.dt
        capture = {"identity": "RIGOL,MHO5054,SIM,1", "enabledChannels": self.enabled_channels,
                   "memoryDepth": n, "sampleRate": 1 / dt, "timebaseSeconds": .0001,
                   "acquisitionType": self.mode, "screenshotStatus": "missing" if self.missing_image else "saved"}
        if not self.missing_image:
            capture["screenshotJpeg"] = base64.b64encode(b"\xff\xd8\xffoffline").decode()
        emit({"state": "capture-start", "capture": dict(capture)})
        capture.pop("screenshotJpeg", None)  # Actual driver sends image only in the start event.
        for ch in self.enabled_channels:
            emit({"state": "capture-channel", "channel": {"channel": ch, "points": n,
                  "xIncrement": dt, "xOrigin": 0, "xReference": 0}})
            values = []
            for i in range(n):
                if ch < 3:
                    voltage = 2.7 + ((i % 3) - 1) * .0001 * (1 if ch == 1 else -1)
                elif len(self.enabled_channels) == 3:
                    voltage = 2.6 + ((i % 3) - 1) * .001
                else:
                    voltage = 5.0 if (ch == 3 and 40 <= i < 60) or (ch == 4 and 100 <= i < 120) else 0.0
                values.append(f"{i * dt:.17g},{voltage:.17g}\r\n")
            emit({"state": "capture-chunk", "channel": ch, "start": 1, "points": n, "csv": "".join(values)})
            if self.fail_second and self.capture_count == 2 and ch == 2:
                raise ConnectionError("simulated second-block transfer failure")
        return capture


class QuietBackendTests(unittest.TestCase):
    def test_managed_layout_uses_real_save_policy_and_groups_raw_blocks(self):
        from asc_test.storage.run_storage import configure_storage
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "source"
            configure_storage(root, Path(tmp) / "archive")
            command = start_command(settings={**start_command()["settings"], "blocks": 1})
            client = FakeClient([command, {"type": "capture", "index": 1, "chip": command["chip"]}, {"type": "finish"}])
            with patch("asc_test.automation.quiet_noise.time.sleep"), patch("asc_test.automation.quiet_noise.request_archive", return_value={"state": "queued", "queued": True}):
                serve_quiet_noise(client, FakeBridge(root), FakeScope, "test-build")
            self.assertEqual(client.responses[-1]["state"], "complete")
            manifest_file = next(root.glob("*/run.json"))
            directory = manifest_file.parent
            self.assertIn("静态噪声", directory.name)
            self.assertIn("ASC-CH0", directory.name)
            self.assertTrue((directory / "summary.json").is_file())
            self.assertTrue((directory / "README_文件说明.txt").is_file())
            self.assertEqual(len(list(directory.glob("第*/*.csv"))), 4)
            self.assertFalse((directory / "INCOMPLETE.txt").exists())

    def test_nonraising_archive_failure_preserves_complete_raw_status_and_reports_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            command = start_command()
            with patch("asc_test.automation.quiet_noise.capture_save_policy", return_value={"requireScreenshot": False}):
                run = QuietNoiseRun(Path(tmp), command, command["chip"], command["settings"], "test")
            run.manifest["captures"] = [{"index": 1}, {"index": 2}]
            with patch.object(run, "summary", return_value=None), patch("asc_test.automation.quiet_noise.request_archive", return_value={"state": "error", "error": "codec unavailable"}):
                run.end("complete")
            self.assertEqual(run.manifest["status"], "complete")
            self.assertEqual(run.manifest["archiveRequestError"], "codec unavailable")
            self.assertFalse(run.marker.exists())

    def setUp(self):
        FakeScope.instances = []
        FakeScope.mode = "NORM"
        FakeScope.missing_image = FakeScope.mismatch = FakeScope.fail_second = False
        FakeScope.dt = 10e-9

    def run_protocol(self, path, command=None, tail=None, require_screenshot=False):
        command = command or start_command()
        chip = command["chip"]
        messages = [command] + (tail if tail is not None else [
            {"type": "capture", "index": 1, "chip": chip},
            {"type": "capture", "index": 2, "chip": chip}, {"type": "finish"}])
        client, bridge = FakeClient(messages), FakeBridge(path)
        with patch("asc_test.automation.quiet_noise.time.sleep"), patch("asc_test.automation.quiet_noise.capture_save_policy", return_value={"version": 1, "requireScreenshot": require_screenshot}), patch("asc_test.automation.quiet_noise.request_archive") as archive:
            serve_quiet_noise(client, bridge, FakeScope, "test-build")
        manifests = list(Path(path).glob("*/run.json"))
        manifest = json.loads(manifests[0].read_text(encoding="utf-8")) if manifests else None
        for lock in (bridge.scope_control_lock, bridge.generator_control_lock, bridge.supply_control_lock):
            self.assertFalse(lock.locked())
        self.assertTrue(client.closed)
        return client, manifest, manifests[0].parent if manifests else None, archive.call_count

    def test_settings_reject_nan_bool_and_bad_thresholds(self):
        settings = start_command()["settings"]
        for changes in ({"blocks": True}, {"blocks": 201}, {"windowSeconds": float("nan")},
                        {"minimumPointsPerPulse": 1}, {"eventLowVolts": 3, "eventHighVolts": 2.5}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                validate_settings({**settings, **changes})

    def test_vout_settings_omit_irrelevant_pulse_requirements(self):
        result = validate_settings(vout_command()["settings"])
        self.assertEqual(result["measurementMode"], "vout")
        self.assertEqual(result["voutSamplePd"], 1)
        self.assertNotIn("minimumPointsPerPulse", result)
        self.assertEqual(validate_settings(start_command()["settings"])["measurementMode"], "events")
        for change in ({"measurementMode": "unknown"}, {"voutSamplePd": True}, {"voutSamplePd": 2}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_settings({**vout_command()["settings"], **change})

    def test_small_signal_windows_can_cover_four_periods_at_250_hz(self):
        for mode in ("events", "vout", "working"):
            settings = {**start_command()["settings"], "measurementMode": mode,
                        "inputCondition": "small-signal", "inputFrequencyHz": 250}
            with self.subTest(mode=mode):
                self.assertEqual(validate_settings({**settings, "windowSeconds": .016})["windowSeconds"], .016)
                with self.assertRaises(ValueError):
                    validate_settings({**settings, "windowSeconds": 1.001})
        with self.assertRaises(ValueError):
            validate_settings({**vout_command()["settings"], "windowSeconds": .016})

    def test_vout_three_trace_run_saves_analog_metrics_not_events_even_at_low_sample_rate(self):
        FakeScope.dt = 1e-6
        with tempfile.TemporaryDirectory() as tmp:
            client, manifest, path, archives = self.run_protocol(tmp, vout_command(channel=3))
            self.assertEqual(client.responses[-1]["state"], "complete", client.responses[-1])
            self.assertEqual(archives, 1)
            self.assertEqual(manifest["scopeChannels"], {"1": "AIN3P", "2": "AIN3N", "3": "VOUT/VDIFF"})
            self.assertEqual(manifest["voutMonitor"]["samplePd"], 1)
            summary = manifest["summary"]
            self.assertEqual(summary["measurementMode"], "vout")
            self.assertAlmostEqual(summary["signals"]["vout"]["meanVolts"], 2.6, places=5)
            self.assertGreater(summary["signals"]["vout"]["acRmsVolts"], 0)
            self.assertNotIn("up", summary)
            self.assertNotIn("down", summary)
            self.assertNotIn("rateReliable", summary["resolution"])
            for entry in manifest["captures"]:
                folder = path / entry["folder"]
                self.assertEqual(sorted(item.name for item in folder.glob("CH*.csv")), ["CH1.csv", "CH2.csv", "CH3.csv"])
                record = json.loads((folder / "capture.json").read_text(encoding="utf-8"))
                self.assertEqual(record["measurementMode"], "vout")
                self.assertEqual(record["scopeChannels"]["3"], "VOUT/VDIFF")
                self.assertNotIn("CH4.csv", record["requiredFiles"])
                self.assertEqual(record["scope"]["enabledChannels"], [1, 2, 3])
                self.assertTrue(record["files"]["CH3.csv"]["sha256"])

    def test_vout_normal_residual_mode_and_non_normal_scope_keep_explicit_interpretation(self):
        FakeScope.mode = "AVER"
        with tempfile.TemporaryDirectory() as tmp:
            client, manifest, path, archives = self.run_protocol(tmp, vout_command(sample_pd=0))
            self.assertEqual(client.responses[-1]["state"], "complete")
            summary = manifest["summary"]
            self.assertEqual(summary["monitorMode"], "normal-residual")
            self.assertFalse(summary["scopeModeNormal"])
            self.assertTrue(summary["diagnostics"]["acquisitionModeWarnings"])
            self.assertIn("updates/spikes", summary["diagnostics"]["monitorStateMeaning"])
            self.assertNotIn("up", summary)

    def test_vout_rejects_wrong_mux_pd_disabled_channel_and_shared_calibration_paths_before_scope(self):
        cases = [{"glbCtrl0": 0}, {"glbCtrl0": 5 << 13}, {"glbCtrl1": 0}, {"ch1Ctrl": 0x080c}]
        cases += [{"glbCtrl1": 0x0800 | (1 << bit)} for bit in (9, 12, 13, 15)]
        for changes in cases:
            with self.subTest(changes=changes), tempfile.TemporaryDirectory() as tmp:
                command = vout_command()
                command["chip"].update(changes)
                client, manifest, path, archives = self.run_protocol(tmp, command)
                self.assertEqual(client.responses[-1]["state"], "error")
                self.assertIsNone(manifest)
                self.assertFalse(FakeScope.instances)
                self.assertEqual(archives, 0)

    def test_vout_rejects_fourth_channel_or_inactive_trigger(self):
        for change in ("fourth", "trigger"):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as tmp:
                command = vout_command()
                if change == "fourth":
                    command["scope"]["channels"] = start_command()["scope"]["channels"]
                else:
                    command["scope"]["trigger"]["sourceChannel"] = 4
                client, manifest, path, archives = self.run_protocol(tmp, command)
                self.assertEqual(client.responses[-1]["state"], "error")
                self.assertIsNone(manifest)
                self.assertFalse(FakeScope.instances)

    def test_vout_monitor_switch_after_first_block_preserves_saved_analog_raw(self):
        command = vout_command()
        with tempfile.TemporaryDirectory() as tmp:
            client, manifest, path, archives = self.run_protocol(tmp, command, [
                {"type": "capture", "index": 1, "chip": command["chip"]},
                {"type": "capture", "index": 2, "chip": {**command["chip"], "glbCtrl1": 0}}])
            self.assertEqual(client.responses[-1]["state"], "error")
            self.assertEqual(manifest["status"], "failed")
            self.assertEqual(len(manifest["captures"]), 1)
            self.assertEqual(FakeScope.instances[-1].capture_count, 1)
            folder = path / manifest["captures"][0]["folder"]
            self.assertTrue((folder / "CH3.csv").is_file())
            self.assertFalse((folder / "CH4.csv").exists())
            self.assertEqual(archives, 0)

    def test_each_vout_chip_channel_and_monitor_state_is_validated_separately(self):
        for channel in range(4):
            for sample_pd in (0, 1):
                with self.subTest(channel=channel, sample_pd=sample_pd), tempfile.TemporaryDirectory() as tmp:
                    command = vout_command(channel, sample_pd)
                    client, manifest, path, archives = self.run_protocol(tmp, command, [{"type": "abort"}])
                    self.assertEqual(client.responses[-1]["state"], "aborted", client.responses[-1])
                    self.assertEqual(manifest["voutMonitor"]["expectedToutSelect"], 4 + channel)
                    self.assertEqual(manifest["scopeChannels"]["1"], f"AIN{channel}P")
                    self.assertEqual(manifest["scopeChannels"]["3"], "VOUT/VDIFF")
                    self.assertEqual(archives, 0)

    def test_full_run_saves_all_raw_analysis_and_archives_once_after_finish(self):
        with tempfile.TemporaryDirectory() as tmp:
            client, manifest, path, archives = self.run_protocol(tmp)
            self.assertEqual(manifest["status"], "complete")
            self.assertEqual(len(manifest["captures"]), 2)
            self.assertEqual(archives, 1)
            self.assertFalse((path / "INCOMPLETE.txt").exists())
            self.assertEqual(manifest["chipChannel"], 0)
            self.assertEqual(manifest["settings"]["gainCode"], 3)
            self.assertEqual(manifest["firstCode"], 8)
            self.assertFalse(manifest["continuousObservation"])
            self.assertFalse(manifest["generatorModified"])
            self.assertFalse(manifest["chipModified"])
            for entry in manifest["captures"]:
                folder = path / entry["folder"]
                capture = json.loads((folder / "capture.json").read_text(encoding="utf-8"))
                self.assertEqual(capture["window"]["pointsPerChannel"], 10000)
                self.assertEqual(len((folder / "CH1.csv").read_text().splitlines()), 10001)
                self.assertEqual(capture["screenshotStatus"], "saved")
                self.assertFalse((folder / "INCOMPLETE.txt").exists())
                self.assertEqual(capture["scope"]["acquisitionType"], "NORM")
            summary = manifest["summary"]
            self.assertAlmostEqual(summary["timing"]["observationDurationSeconds"], 2 * 9999 * 10e-9)
            self.assertFalse(summary["continuousObservation"])
            self.assertTrue(summary["unknownBetweenWindows"])
            self.assertEqual(summary["up"]["eventCount"], 2)
            self.assertEqual(summary["down"]["eventCount"], 2)
            self.assertEqual(client.responses[-1]["state"], "complete")
            calls = FakeScope.instances[0].calls
            self.assertTrue(all(call[1].get("type") != "single" for call in calls))
            self.assertEqual(sum(call[0] == "acquisition" and call[2].get("auto_run") is True for call in calls), 2)

    def test_missing_confirmation_stops_before_scope_or_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            c = start_command(operatorConfirmation={"quietInputConfirmed": False, "expectedCommonModeVolts": 2.7})
            client, manifest, path, archives = self.run_protocol(tmp, c)
            self.assertIsNone(manifest)
            self.assertFalse(FakeScope.instances)
            self.assertEqual(archives, 0)
            self.assertEqual(client.responses[-1]["state"], "error")

    def test_chip_change_preserves_first_block_without_second_capture(self):
        c = start_command(); chip = c["chip"]
        with tempfile.TemporaryDirectory() as tmp:
            client, manifest, path, archives = self.run_protocol(tmp, c, [
                {"type": "capture", "index": 1, "chip": chip},
                {"type": "capture", "index": 2, "chip": {**chip, "ch1Ctrl": 0x100d}}])
            self.assertEqual(manifest["status"], "failed")
            self.assertEqual(len(manifest["captures"]), 1)
            self.assertEqual(FakeScope.instances[0].capture_count, 1)
            self.assertEqual(archives, 0)
            self.assertTrue((path / "INCOMPLETE.txt").exists())
            self.assertIn("configuration changed", client.responses[-1]["message"])

    def test_disconnect_preserves_committed_first_block(self):
        c = start_command()
        with tempfile.TemporaryDirectory() as tmp:
            client, manifest, path, archives = self.run_protocol(tmp, c, [
                {"type": "capture", "index": 1, "chip": c["chip"]}])
            self.assertEqual(manifest["status"], "failed")
            self.assertEqual(len(manifest["captures"]), 1)
            self.assertEqual(archives, 0)
            self.assertTrue((path / manifest["captures"][0]["folder"] / "CH4.csv").exists())

    def test_abort_keeps_raw_and_does_not_archive(self):
        c = start_command()
        with tempfile.TemporaryDirectory() as tmp:
            client, manifest, path, archives = self.run_protocol(tmp, c, [
                {"type": "capture", "index": 1, "chip": c["chip"]}, {"type": "abort", "reason": "user stop"}])
            self.assertEqual(manifest["status"], "aborted")
            self.assertEqual(len(manifest["captures"]), 1)
            self.assertEqual(archives, 0)
            self.assertEqual(client.responses[-1]["state"], "aborted")

    def test_finish_before_all_blocks_is_failure_not_complete(self):
        with tempfile.TemporaryDirectory() as tmp:
            client, manifest, path, archives = self.run_protocol(tmp, tail=[{"type": "finish"}])
            self.assertEqual(manifest["status"], "failed")
            self.assertEqual(archives, 0)
            self.assertIn("missing blocks", client.responses[-1]["message"])

    def test_non_normal_mode_flags_rate_unreliable_and_keeps_raw(self):
        FakeScope.mode = "AVER"
        with tempfile.TemporaryDirectory() as tmp:
            client, manifest, path, archives = self.run_protocol(tmp)
            self.assertEqual(manifest["status"], "complete")
            analysis = json.loads((path / manifest["captures"][0]["folder"] / "analysis.json").read_text())
            self.assertFalse(analysis["resolution"]["rateReliable"])
            self.assertIsNone(analysis["up"]["ratePerSecond"])
            self.assertFalse(manifest["summary"]["resolution"]["rateReliable"])
            self.assertIsNone(manifest["summary"]["up"]["ratePerSecond"])

    def test_transfer_failure_keeps_partial_files_and_prior_commit(self):
        FakeScope.fail_second = True
        with tempfile.TemporaryDirectory() as tmp:
            client, manifest, path, archives = self.run_protocol(tmp)
            self.assertEqual(manifest["status"], "failed")
            self.assertEqual(len(manifest["captures"]), 1)
            partial = path / "第002块_静态输入"
            self.assertTrue((partial / "CH1.csv").exists())
            self.assertTrue((partial / "INCOMPLETE.txt").exists())
            self.assertEqual(archives, 0)

    def test_missing_screenshot_allowed_by_default(self):
        FakeScope.missing_image = True
        with tempfile.TemporaryDirectory() as tmp:
            client, manifest, path, archives = self.run_protocol(tmp)
            self.assertEqual(manifest["status"], "complete")
            self.assertEqual(archives, 1)

    def test_required_screenshot_missing_is_not_committed(self):
        FakeScope.missing_image = True
        with tempfile.TemporaryDirectory() as tmp:
            client, manifest, path, archives = self.run_protocol(tmp, require_screenshot=True)
            self.assertEqual(manifest["status"], "failed")
            self.assertEqual(manifest["captures"], [])
            self.assertTrue((path / "第001块_静态输入" / "INCOMPLETE.txt").exists())
            self.assertEqual(archives, 0)

    def test_scope_probe_mismatch_stops_before_raw(self):
        FakeScope.mismatch = True
        with tempfile.TemporaryDirectory() as tmp:
            client, manifest, path, archives = self.run_protocol(tmp)
            self.assertEqual(manifest["status"], "failed")
            self.assertEqual(FakeScope.instances[0].capture_count, 0)
            self.assertEqual(archives, 0)
            self.assertIn("probe ratio", client.responses[-1]["message"])

    def test_invalid_block_index_never_runs_scope(self):
        c = start_command()
        with tempfile.TemporaryDirectory() as tmp:
            client, manifest, path, archives = self.run_protocol(tmp, c, [{"type": "capture", "index": 2, "chip": c["chip"]}])
            self.assertEqual(manifest["status"], "failed")
            self.assertEqual(FakeScope.instances[0].capture_count, 0)
            self.assertEqual(archives, 0)

    def test_stream_rejects_noncontiguous_data_and_nonfinite_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            w = RawQuietBlock(tmp)
            w.emit({"state": "capture-start", "capture": {"enabledChannels": [1, 2, 3, 4]}})
            w.emit({"state": "capture-channel", "channel": {"channel": 1, "points": 2, "xIncrement": 1e-9}})
            with self.assertRaisesRegex(ValueError, "Non-contiguous"):
                w.emit({"state": "capture-chunk", "channel": 1, "start": 2, "points": 1, "csv": "0,1\r\n"})
            with self.assertRaisesRegex(ValueError, "Nonfinite"):
                w.emit({"state": "capture-chunk", "channel": 1, "start": 1, "points": 1, "csv": "0,nan\r\n"})
            w.close()


if __name__ == "__main__":
    unittest.main()
