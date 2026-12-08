"""Offline ASC selected-channel baseline and standalone pruning regressions."""
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from asc_test.storage.run_storage import configure_storage, resolve_id
from asc_test.automation.t06_baseline import (BaselineRun, chip_readback, configured_chip, read_scope_options,
                          load_checkpoint, resume_info, serve_t06)
from asc_test.automation.t06_pruning import DEFAULT_PRUNING_POLICY, job_pruning
from asc_test.automation.threshold_encoding import THRESHOLD_ENCODING
import test_t06_baseline as baseline_fixtures


CHIP = {"ch1Ctrl": 0x010d, "glbCtrl0": 12, "glbCtrl1": 0, "pwCtrl": 0xb6db}
SETTINGS = {"gainCode": 3, "vrhMode": 0, "frequencyHz": 1000, "amplitudeVpp": 1,
            "powerLevels": {k: 3 for k in ["pwrCtl", "ampIn", "pga", "sampAmp", "comp"]}}
SCOPE = {"ip": "127.0.0.1", "port": 5025, "memoryDepth": 100000,
         "channels": [{"channel": n, "scaleVolts": .5, "offsetVolts": -2.7} for n in range(1, 5)],
         "trigger": {"sourceChannel": 1, "slope": "rising", "levelVolts": None}}
GENERATOR = {"ip": "127.0.0.1", "port": 5555, "channel": 1, "load": "INF"}


class Client:
    def __init__(self, commands):
        self.commands = iter(commands)
        self.messages = []
        self.connection = self

    def settimeout(self, _seconds):
        pass

    def read_frame(self):
        command = next(self.commands, None)
        return (1, json.dumps(command).encode()) if command is not None else (8, b"")

    def send_json(self, value):
        self.messages.append(value)

    def close(self):
        pass


class SelectedChannelTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "source"
        self.archives = Path(self.temp.name) / "archives"
        configure_storage(self.root, self.archives)
        self.bridge = SimpleNamespace(runs_directory=self.root, scope_control_lock=threading.Lock(),
                                      generator_control_lock=threading.Lock())

    def command(self, channel=0, **extra):
        return {"type": "start", "protocol": 10, "chipChannel": channel, "chip": {**CHIP, "chipChannel": channel},
                "startCode": 1, "endCode": 255, "thresholdEncoding": THRESHOLD_ENCODING,
                "scope": SCOPE, "generator": GENERATOR, "settings": SETTINGS, **extra}

    def new_run(self, channel=0, **extra):
        command = self.command(channel, **extra)
        return BaselineRun(self.root, command, command["chip"], command["settings"],
                           command["startCode"], command["endCode"], "offline-channel-test")

    def call(self, commands):
        client = Client(commands)
        with patch("asc_test.automation.t06_baseline.request_archive") as archive, \
                patch("asc_test.automation.t06_baseline.logging.warning"), \
                patch("socket.create_connection", side_effect=AssertionError("Real instrument socket forbidden")), \
                patch("asc_test.automation.t06_baseline.scope_control") as control, \
                patch("asc_test.automation.t06_baseline.verified_scope_settings") as setup:
            serve_t06(client, self.bridge, None, None, "offline-channel-test")
        archive.assert_not_called()
        control.assert_not_called()
        setup.assert_not_called()
        self.assertFalse(self.bridge.scope_control_lock.locked())
        self.assertFalse(self.bridge.generator_control_lock.locked())
        return client.messages

    def instrument(self, execute):
        return baseline_fixtures.T06BaselineTests.instrument(self, execute)

    def test_channel_zero_full_simulator_capture_and_completed_resume_use_saved_channel(self):
        root = Path(self.temp.name) / "simulated-raw"
        with patch("asc_test.automation.t06_baseline.request_archive") as archive:
            path, messages, _, _ = baseline_fixtures.T06BaselineTests.capture(self, root, [1], {"type": "abort", "reason": "pause"},
                amplitude=1, settings=SETTINGS, protocol=10, start_code=1, last_code=1,
                encoding=THRESHOLD_ENCODING, chip_channel=0)
        archive.assert_not_called()
        self.assertEqual(messages[-1]["state"], "aborted", messages)
        ready = next(m for m in messages if m["state"] == "ready")
        self.assertEqual(ready["chipChannel"], 0)
        for capability in ["chipChannelSupported", "perChannelProbeRatiosSupported", "standalonePruningSupported"]:
            self.assertIs(ready[capability], True)
        self.assertEqual(ready["appliedProbeRatios"], {"1": 10, "2": 10, "3": 10, "4": 10})
        capture = json.loads((path / "code_01_0008mV" / "capture.json").read_text(encoding="utf-8"))
        self.assertEqual(capture["chipChannel"], 0)
        self.assertEqual(capture["chip"]["chipChannel"], 0)
        self.assertEqual(capture["scopeChannels"]["3"], "AIN0UP")
        self.assertEqual(ready["appliedProbeRatios"], capture["scope"]["probeSetupReadback"])
        for channel in range(1, 5):
            self.assertTrue((path / "code_01_0008mV" / f"CH{channel}.csv").is_file())
        client = Client([{"type": "start", "protocol": 8, "resumeRun": path.name}, {"type": "finish"}])
        with patch("asc_test.automation.t06_baseline.request_archive", return_value={"state": "queued"}) as archive, \
                patch("socket.create_connection", side_effect=AssertionError("No instruments needed for completed resume")):
            serve_t06(client, self.bridge, None, None, "offline-resume")
        # Use this simulator's bridge (assigned by the shared helper), not the managed fixture bridge.
        self.assertEqual(client.messages[-1]["state"], "complete", client.messages)
        self.assertEqual(client.messages[-1]["chipChannel"], 0)
        resumed_ready = next(m for m in client.messages if m["state"] == "ready")
        self.assertEqual(resumed_ready["appliedProbeRatios"], ready["appliedProbeRatios"])
        self.assertIs(resumed_ready["perChannelProbeRatiosSupported"], True)
        archive.assert_called_once_with(path)

    def test_channel_zero_partial_resume_keeps_channel_and_old_capture_bytes(self):
        root = Path(self.temp.name) / "partial-simulator"
        with patch("asc_test.automation.t06_baseline.request_archive") as archive:
            path, messages, _, _ = baseline_fixtures.T06BaselineTests.capture(self, root, [1], {"type": "abort", "reason": "pause"},
                amplitude=1, settings=SETTINGS, protocol=10, start_code=1, last_code=2,
                encoding=THRESHOLD_ENCODING, chip_channel=0)
        archive.assert_not_called()
        saved = json.loads((path / "run.json").read_text(encoding="utf-8"))
        first_csv = path / "code_01_0008mV" / "CH1.csv"
        first_before = first_csv.read_bytes()
        chip = saved["configuredChip"]
        self.assertEqual(chip["chipChannel"], 0)
        commands = [{"type": "start", "protocol": 8, "resumeRun": path.name, "chip": chip},
                    {"type": "configure-chip", **chip},
                    {"type": "capture", "code": 2, **chip, "ch1Ctrl": (2 << 8) | (chip["ch1Ctrl"] & 0xff)},
                    {"type": "finish"}]
        with patch("asc_test.automation.t06_baseline.request_archive", return_value={"state": "queued"}) as archive:
            messages = baseline_fixtures.T06BaselineTests.resume_request(self, commands)
        self.assertEqual(messages[-1]["state"], "complete", messages)
        self.assertEqual(messages[-1]["chipChannel"], 0)
        self.assertEqual(first_csv.read_bytes(), first_before)
        second = json.loads((path / "code_02_0016mV" / "capture.json").read_text(encoding="utf-8"))
        self.assertEqual(second["chipChannel"], 0)
        self.assertEqual(second["chip"]["chipChannel"], 0)
        self.assertEqual(second["scopeChannels"]["4"], "AIN0DP")
        archive.assert_called_once_with(path)

    def test_channel_zero_identity_mapping_guide_and_resume_are_unambiguous(self):
        run = self.new_run(0)
        self.assertTrue(run.run_name.endswith("_T06_CH0_baseline"))
        self.assertIn("ASC-CH0", run.path.name)
        self.assertEqual(run.manifest["chipChannel"], 0)
        self.assertEqual(run.manifest["testItem"], "T06_CH0_baseline")
        self.assertEqual(run.manifest["scopeChannels"], {1: "AIN0P", 2: "AIN0N", 3: "AIN0UP", 4: "AIN0DP"})
        self.assertEqual(resolve_id(self.root, run.run_name, "run"), run.path)
        guide = (run.path / "README_文件说明.txt").read_text(encoding="utf-8")
        self.assertIn("ASC被测通道：CH0", guide)
        self.assertIn("CH3/CH4=AIN0UP/DP", guide)
        run.end("aborted", "offline pause")
        path, saved = load_checkpoint(self.root, run.run_name)
        info = resume_info(path, saved)
        self.assertEqual(info["chipChannel"], 0)
        for capability in ["chipChannelSupported", "perChannelProbeRatiosSupported", "standalonePruningSupported"]:
            self.assertIs(info[capability], True)
        self.assertIsNone(info["appliedProbeRatios"])
        resumed = BaselineRun.resume(path, saved, "offline", "offline")
        self.assertEqual(resumed.chip_channel, 0)
        self.assertEqual(resumed.manifest["initialChip"]["chipChannel"], 0)

    def test_old_run_without_channel_field_defaults_to_chip_one_without_rewrite(self):
        run = self.new_run(1)
        run.end("aborted", "legacy pause")
        manifest = dict(run.manifest)
        manifest.pop("chipChannel")
        manifest["initialChip"].pop("chipChannel", None)
        (run.path / "run.json").write_text(json.dumps(manifest), encoding="utf-8")
        before = (run.path / "run.json").read_bytes()
        path, saved = load_checkpoint(self.root, run.run_name)
        self.assertEqual(resume_info(path, saved)["chipChannel"], 1)
        self.assertEqual((run.path / "run.json").read_bytes(), before)

    def test_invalid_channels_and_mismatched_snapshot_are_rejected(self):
        for value in [False, True, -1, 4, 1.0, "0", None]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.new_run(value)
        with self.assertRaisesRegex(ValueError, "different ASC channel"):
            chip_readback({**CHIP, "chipChannel": 1}, channel=0)
        with self.assertRaisesRegex(ValueError, "CH0 enabled"):
            chip_readback({**CHIP, "ch1Ctrl": 0x010c}, channel=0)
        with self.assertRaisesRegex(ValueError, "normal sampling"):
            chip_readback({**CHIP, "glbCtrl1": 0x0800}, channel=0)

    def test_selected_control_alias_preserves_unrelated_fields(self):
        initial = {**CHIP, "chipChannel": 0}
        changed = configured_chip(initial, {**SETTINGS, "gainCode": 7})
        self.assertEqual(changed["chipChannel"], 0)
        self.assertEqual(changed["ch1Ctrl"] & ~0x003c, initial["ch1Ctrl"] & ~0x003c)
        self.assertEqual(changed["glbCtrl1"], initial["glbCtrl1"])
        self.assertNotIn("ch0Ctrl", changed)

    def test_batch_non_one_is_rejected_before_loading_queue_or_instruments(self):
        with patch("asc_test.automation.t06_baseline.BatchStore") as store:
            messages = self.call([self.command(0, batchContext={"batchId": "unused", "jobId": "job_001"})])
        store.assert_not_called()
        self.assertEqual(messages[-1]["state"], "error")
        self.assertIn("only support ASC CH1", messages[-1]["message"])

    def test_saved_zero_resume_info_rejects_wrong_channel_without_writes(self):
        run = self.new_run(0)
        run.end("aborted", "pause")
        before = (run.path / "run.json").read_bytes()
        commands = [{"type": "resume-info", "protocol": 8, "resumeRun": run.run_name}]
        self.assertEqual(self.call(commands)[-1]["chipChannel"], 0)
        mismatch = {**commands[0], "type": "start", "chipChannel": 1}
        messages = self.call([mismatch])
        self.assertEqual(messages[-1]["state"], "error")
        self.assertIn("differs from the saved", messages[-1]["message"])
        self.assertEqual((run.path / "run.json").read_bytes(), before)

    def test_latest_resume_info_filters_selected_channel_and_ignores_skipped(self):
        first = self.new_run(0)
        first.end("aborted", "channel zero paused")
        other = self.new_run(1)
        other.end("aborted", "newer channel one paused")
        skipped = self.new_run(0, settings={**SETTINGS, "gainCode": 7, "amplitudeVpp": 4},
                               pruningPolicy=DEFAULT_PRUNING_POLICY)
        skipped.skip_condition(job_pruning(skipped.settings, DEFAULT_PRUNING_POLICY))
        self.assertEqual(load_checkpoint(self.root, channel=0)[0], first.path)
        self.assertEqual(load_checkpoint(self.root, channel=1)[0], other.path)
        self.assertEqual(load_checkpoint(self.root)[0], other.path)
        messages = self.call([{"type": "resume-info", "protocol": 8, "chipChannel": 0}])
        self.assertEqual(messages[-1]["runName"], first.run_name)
        self.assertEqual(messages[-1]["chipChannel"], 0)

    def test_standalone_peak_skip_records_skipped_without_acquisition_or_archive(self):
        command = self.command(0, settings={**SETTINGS, "gainCode": 7, "amplitudeVpp": 4},
                               pruningPolicy=DEFAULT_PRUNING_POLICY)
        messages = self.call([command])
        self.assertEqual(messages[-1]["state"], "skipped")
        self.assertEqual(messages[-1]["chipChannel"], 0)
        self.assertEqual(messages[-1]["skipReason"], "estimated-peak-above-limit")
        folder = Path(messages[-1]["savedPath"])
        saved = json.loads((folder / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["status"], "skipped")
        self.assertEqual(saved["captures"], [])
        self.assertEqual(saved["pruning"]["skippedRanges"][0]["firstCode"], 1)
        self.assertFalse((folder / "INCOMPLETE.txt").exists())
        self.assertEqual(list(folder.glob("code_*")), [])

    def test_all_requested_codes_above_input_limit_skip_without_instruments(self):
        command = self.command(2, settings={**SETTINGS, "gainCode": 0, "amplitudeVpp": .1},
                               startCode=10, endCode=20, pruningPolicy=DEFAULT_PRUNING_POLICY)
        messages = self.call([command])
        self.assertEqual(messages[-1]["state"], "skipped")
        self.assertEqual(messages[-1]["skipReason"], "threshold-above-input-limit")
        self.assertEqual(messages[-1]["nextCode"], 21)

    def test_standalone_pruning_can_be_disabled_and_five_empty_evidence_is_kept(self):
        disabled = self.new_run(0)
        self.assertNotIn("pruningPolicy", disabled.manifest)
        run = self.new_run(0, pruningPolicy=DEFAULT_PRUNING_POLICY)
        run.manifest["captures"] = [{"code": c, "assessmentStatus": "insufficient",
            "pulseCounts": {"valid": True, "up": 0, "down": 0}} for c in range(1, 6)]
        tail = run.update_pruning()
        self.assertEqual(tail["firstCode"], 6)
        self.assertEqual(tail["reason"], "five-consecutive-empty-captures")
        self.assertEqual([v["code"] for v in run.manifest["captures"]], list(range(1, 6)))
        self.assertEqual(len(tail["evidence"]), 5)

    def test_probe_options_default_ten_and_allow_mixed_one_and_ten(self):
        channels, _ = read_scope_options(SCOPE)
        self.assertEqual([c["probeRatio"] for c in channels], [10] * 4)
        mixed = {**SCOPE, "channels": [{**c, "probeRatio": 1 if c["channel"] <= 2 else 10} for c in SCOPE["channels"]]}
        channels, _ = read_scope_options(mixed)
        self.assertEqual([c["probeRatio"] for c in channels], [1, 1, 10, 10])
        for invalid in [True, 0, 100, 1.0, "10"]:
            config = {**SCOPE, "channels": [{**c, "probeRatio": invalid} for c in SCOPE["channels"]]}
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "probeRatio"):
                read_scope_options(config)


if __name__ == '__main__':
    unittest.main()
