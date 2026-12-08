"""Offline regressions for one sixteen-PGA VOUT campaign."""
import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from asc_test.automation.quiet_noise import CAPABILITIES, serve_quiet_noise, validate_settings, _vdiff_preview
from asc_test.automation.quiet_noise_pga import GAIN_MASK, validate_pga_sweep
from asc_test.storage.run_storage import configure_storage, run_folder_name
from test_quiet_noise import FakeBridge, FakeClient, FakeScope, vout_command


def start():
    command = vout_command(channel=1, sample_pd=0)
    command["settings"].update(blocks=1, inputCondition="periodic-input", inputFrequencyHz=1000, inputAmplitudeVpp=1)
    command["operatorConfirmation"] = {"inputConditionConfirmed": True, "triggerLevelVolts": 2.7}
    command["pgaSweep"] = {"gainCodes": list(range(16)), "settleSeconds": 1}
    return command


def gain_chip(command, code):
    return {**command["chip"], "ch1Ctrl": (command["chip"]["ch1Ctrl"] & ~GAIN_MASK) | code << 2}


def group(command, code):
    chip = gain_chip(command, code)
    return [{"type": "gain-start", "gainCode": code, "chip": chip},
            *[{"type": "capture", "index": index, "chip": chip} for index in range(1, command["settings"]["blocks"] + 1)],
            {"type": "gain-finish"}]


class PgaNoiseTests(unittest.TestCase):
    def setUp(self):
        FakeScope.instances = []
        FakeScope.mode = "NORM"
        FakeScope.missing_image = FakeScope.mismatch = FakeScope.fail_second = False
        FakeScope.dt = 10e-9

    def serve(self, root, command, messages):
        client, bridge = FakeClient([command, *messages]), FakeBridge(root)
        with (patch("asc_test.automation.quiet_noise.time.sleep") as sleep,
              patch("asc_test.automation.quiet_noise.capture_save_policy", return_value={"requireScreenshot": False}),
              patch("asc_test.automation.quiet_noise.request_archive") as child_archive,
              patch("asc_test.automation.quiet_noise_pga.request_archive", return_value={"state": "queued"}) as archive):
            serve_quiet_noise(client, bridge, FakeScope, "offline-pga")
        self.assertTrue(client.closed)
        self.assertTrue(all(not lock.locked() for lock in (bridge.scope_control_lock,
                          bridge.generator_control_lock, bridge.supply_control_lock)))
        child_archive.assert_not_called()
        roots = list(Path(root).glob("*/run.json"))
        path = roots[0].parent if roots else None
        manifest = json.loads(roots[0].read_text(encoding="utf-8")) if roots else None
        return client, path, manifest, archive, sleep

    def test_all_sixteen_groups_restore_then_archive_parent_exactly_once(self):
        command = start()
        messages = [item for code in range(16) for item in group(command, code)]
        messages.append({"type": "finish", "restoration": {"status": "restored", "chip": command["chip"]}})
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "source"
            configure_storage(root, Path(temporary) / "archive")
            client, path, manifest, archive, sleep = self.serve(root, command, messages)
            self.assertEqual(client.responses[-1]["state"], "complete")
            self.assertEqual(manifest["status"], "complete")
            self.assertEqual(manifest["pgaSweep"]["restoration"]["status"], "restored")
            self.assertEqual(manifest["pgaSweep"]["completedGains"], 16)
            self.assertEqual([row["gainCode"] for row in manifest["pgaSweep"]["results"]], list(range(16)))
            self.assertEqual(len(list(path.glob("第*档*/第*块*/CH*.csv"))), 48)
            self.assertEqual(len(list(path.glob("第*档*/run.json"))), 16)
            self.assertFalse(list(path.rglob("INCOMPLETE.txt")))
            self.assertTrue(path.name.startswith("16档PGA_VDIFF工作波形_"))
            self.assertIn("ASC-CH1_1块每档_每块1ms", path.name)
            with (path / "summary.csv").open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(len(rows), 16)
            self.assertEqual(rows[0]["gainCode"], "0")
            self.assertEqual(rows[-1]["gainCode"], "15")
            self.assertTrue(all(row["withinBlockAcRmsVolts"] for row in rows))
            archive.assert_called_once_with(path)
            self.assertEqual(sum(call.args == (1.0,) for call in sleep.call_args_list), 16)
            ready = next(reply for reply in client.responses if reply["state"] == "ready")
            self.assertTrue(ready["quietNoisePgaSweepSupported"])
            self.assertTrue(all(reply.get("savedPath") == str(path) for reply in client.responses))
            self.assertTrue(all(json.loads(file.read_text(encoding="utf-8"))["chipModified"] is False
                                for file in path.glob("第*档*/run.json")))

    def test_abort_after_complete_group_keeps_parent_incomplete_and_no_archive(self):
        command = start()
        tail = [*group(command, 0), {"type": "abort", "reason": "user stop",
                "restoration": {"status": "restored", "chip": command["chip"]}}]
        with tempfile.TemporaryDirectory() as root:
            client, path, manifest, archive, _ = self.serve(root, command, tail)
            self.assertEqual(client.responses[-1]["state"], "aborted")
            self.assertEqual(manifest["status"], "aborted")
            self.assertEqual(manifest["pgaSweep"]["completedGains"], 1)
            self.assertEqual(manifest["pgaSweep"]["restoration"]["status"], "restored")
            self.assertTrue((path / "INCOMPLETE.txt").exists())
            self.assertEqual(len(list(path.rglob("CH*.csv"))), 3)
            archive.assert_not_called()

    def test_disconnect_after_capture_preserves_raw_and_marks_restoration_unknown(self):
        command = start()
        with tempfile.TemporaryDirectory() as root:
            client, path, manifest, archive, _ = self.serve(root, command, group(command, 0)[:2])
            self.assertEqual(client.responses[-1]["state"], "error")
            self.assertEqual(manifest["status"], "failed")
            self.assertEqual(manifest["pgaSweep"]["restoration"]["status"], "unknown")
            self.assertEqual(len(list(path.rglob("CH*.csv"))), 3)
            self.assertTrue((path / "INCOMPLETE.txt").exists())
            archive.assert_not_called()

    def test_abort_before_first_group_records_possible_browser_write_honestly(self):
        command = start()
        for restoration_status in ("restored", "failed", "disconnected", "unknown", "not-attempted"):
            with self.subTest(restoration_status=restoration_status), tempfile.TemporaryDirectory() as root:
                proof = {"status": restoration_status}
                if restoration_status == "restored":
                    proof["chip"] = command["chip"]
                tail = [{"type": "abort", "reason": "first gain write/readback failed", "restoration": proof}]
                client, path, manifest, archive, _ = self.serve(root, command, tail)
                self.assertEqual(client.responses[-1]["state"], "aborted")
                self.assertEqual(manifest["pgaSweep"]["completedGains"], 0)
                self.assertEqual(manifest["pgaSweep"]["restoration"]["status"], restoration_status)
                if restoration_status == "not-attempted":
                    self.assertIs(manifest["chipWriteAttempted"], False)
                    self.assertIs(manifest["chipModified"], False)
                else:
                    self.assertIs(manifest["chipWriteAttempted"], None if restoration_status == "unknown" else True)
                    self.assertIsNone(manifest["chipModified"])
                self.assertEqual(manifest["finalChipState"],
                                 "original-verified" if restoration_status == "restored" else "unverified")
                self.assertTrue((path / "INCOMPLETE.txt").exists())
                self.assertFalse(list(path.glob("第*档*")))
                archive.assert_not_called()

    def test_premature_finish_and_unverified_restoration_never_archive(self):
        command = start()
        with tempfile.TemporaryDirectory() as root:
            client, path, manifest, archive, _ = self.serve(root, command, [
                {"type": "finish", "restoration": {"status": "restored", "chip": command["chip"]}}])
            self.assertEqual(client.responses[-1]["state"], "error")
            self.assertEqual(manifest["status"], "failed")
            archive.assert_not_called()
        for restoration in (None, {"status": "failed"}, {"status": "restored", "chip": gain_chip(command, 1)}):
            with self.subTest(restoration=restoration), tempfile.TemporaryDirectory() as root:
                tail = [item for code in range(16) for item in group(command, code)]
                tail.append({"type": "finish", "restoration": restoration})
                client, path, manifest, archive, _ = self.serve(root, command, tail)
                self.assertEqual(client.responses[-1]["state"], "error")
                self.assertEqual(manifest["status"], "failed")
                self.assertTrue((path / "INCOMPLETE.txt").exists())
                archive.assert_not_called()

    def test_gain_order_non_gain_chip_changes_and_missing_blocks_are_rejected(self):
        command = start()
        bad_chips = [gain_chip(command, 0), gain_chip(command, 0)]
        bad_chips[0]["ch1Ctrl"] ^= 0x100
        bad_chips[1]["pwCtrl"] ^= 1
        tails = [[{"type": "gain-start", "gainCode": 1, "chip": gain_chip(command, 1)}]]
        tails += [[{"type": "gain-start", "gainCode": 0, "chip": bad}] for bad in bad_chips]
        tails += [[group(command, 0)[0], {"type": "gain-finish"}],
                  [{"type": "capture", "index": 1, "chip": gain_chip(command, 0)}]]
        for tail in tails:
            with self.subTest(tail=tail), tempfile.TemporaryDirectory() as root:
                client, _, manifest, archive, _ = self.serve(root, command, tail)
                self.assertEqual(client.responses[-1]["state"], "error")
                self.assertEqual(manifest["status"], "failed")
                archive.assert_not_called()

    def test_invalid_plan_is_rejected_before_creating_run_or_touching_scope(self):
        self.assertTrue(CAPABILITIES["quietNoisePgaSweepSupported"])
        for plan in (None, {}, {"gainCodes": list(range(15))},
                     {"gainCodes": list(reversed(range(16)))},
                     {"gainCodes": [False, *range(1, 16)]},
                     {"gainCodes": list(range(16)), "settleSeconds": float("nan")},
                     {"gainCodes": list(range(16)), "settleSeconds": True}):
            with self.subTest(plan=plan), tempfile.TemporaryDirectory() as root:
                command = start(); command["pgaSweep"] = plan
                client, path, _, archive, _ = self.serve(root, command, [])
                self.assertIsNone(path)
                self.assertEqual(client.responses[-1]["state"], "error")
                self.assertFalse(FakeScope.instances)
                archive.assert_not_called()
        with self.assertRaisesRegex(ValueError, "VOUT"):
            validate_pga_sweep(start()["pgaSweep"], {"measurementMode": "events"})

    def test_managed_naming_does_not_claim_single_pga_or_event_threshold_sweep(self):
        command = start()
        name = run_folder_name("20261203_152224_000001_PGA16_VOUT",
            {"testItem": "quiet_noise_pga", "chipChannel": 1, "noiseSettings": command["settings"]})
        self.assertIn("16档PGA_VDIFF工作波形", name)
        self.assertIn("ASC-CH1", name)
        self.assertNotIn("PGA待确认", name)
        self.assertNotIn("阈值01-FF", name)

    def test_three_repeated_waveforms_keep_full_raw_previews_and_declared_stimulus(self):
        command = start(); command["settings"]["blocks"] = 3
        tail = [*group(command, 0), {"type": "abort", "reason": "one-group verification",
                "restoration": {"status": "restored", "chip": command["chip"]}}]
        with tempfile.TemporaryDirectory() as root:
            _, path, manifest, archive, _ = self.serve(root, command, tail)
            row = manifest["pgaSweep"]["results"][0]
            self.assertEqual(row["completedBlocks"], 3)
            self.assertEqual([block["index"] for block in row["blockResults"]], [1, 2, 3])
            self.assertEqual(len(list(path.rglob("CH*.csv"))), 9)
            stimulus = manifest["inputStimulus"]
            self.assertEqual(stimulus["generatorAmplitudeVpp"], 1)
            self.assertEqual(stimulus["frequencyHz"], 1000)
            self.assertEqual(stimulus["source"], "operator-declared-not-independent-measurement")
            self.assertFalse(manifest["generatorModified"])
            for record in row["blockResults"]:
                self.assertGreater(len(record["preview"]["points"]), 0)
                self.assertLessEqual(len(record["preview"]["points"]), 240)
                self.assertTrue(record["preview"]["statisticsUseFullRaw"])
                self.assertEqual(record["preview"]["rawSampleCount"], 10000)
            for file in path.glob("第*档*/第*块*/analysis.json"):
                analysis = json.loads(file.read_text(encoding="utf-8"))
                self.assertNotIn("commonModeExpectation", analysis)
                self.assertEqual(analysis["triggerLevelSetting"]["levelVolts"], 2.7)
                self.assertEqual(analysis["inputStimulus"], stimulus)
                self.assertIn("VDIFF operating waveforms", analysis["measurementInterpretation"])
                self.assertNotIn("小信号", str(file.relative_to(path)))
            archive.assert_not_called()

    def test_periodic_input_validation_keeps_legacy_and_never_invents_amplitude(self):
        settings = start()["settings"]
        self.assertTrue(CAPABILITIES["quietNoisePeriodicInputSupported"])
        self.assertEqual(validate_settings(settings)["inputCondition"], "periodic-input")
        without_amplitude = {key: value for key, value in settings.items() if key != "inputAmplitudeVpp"}
        self.assertNotIn("inputAmplitudeVpp", validate_settings(without_amplitude))
        self.assertEqual(validate_settings({**without_amplitude, "inputCondition": "small-signal"})["inputCondition"], "small-signal")
        for invalid in (True, 0, -1, 21, float("nan"), "1"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate_settings({**settings, "inputAmplitudeVpp": invalid})

    def test_preview_preserves_real_extrema_actual_time_and_never_exceeds_240(self):
        values = [2.5 + (index % 17) * .001 for index in range(10000)]
        values[1001], values[7001] = 1.0, 4.0
        preview = _vdiff_preview(values, 1e-7, -.005)
        points = preview["points"]
        self.assertLessEqual(len(points), 240)
        self.assertEqual(min(point["volts"] for point in points), 1.0)
        self.assertEqual(max(point["volts"] for point in points), 4.0)
        self.assertEqual(points[0]["timeSeconds"], -.005)
        self.assertAlmostEqual(points[-1]["timeSeconds"], -.005 + 9999e-7)
        self.assertTrue(all(left["timeSeconds"] < right["timeSeconds"] for left, right in zip(points, points[1:])))
        for point in points:
            index = round((point["timeSeconds"] + .005) / 1e-7)
            self.assertEqual(point["volts"], values[index])

    def test_new_periodic_folder_guide_has_no_quiet_or_small_input_requirement(self):
        from asc_test.storage.run_folder_guide import _render
        command = start()
        guide = _render(Path("C:/temporary/VDIFF"), "periodic-guide", {
            "testItem": "quiet_noise", "chipChannel": 1, "noiseSettings": command["settings"],
            "settings": {"gainCode": 3, "nominalGain": 1}}, "run")
        self.assertIn("VDIFF工作波形", guide)
        self.assertIn("用户声明发生器幅值：1 Vpp", guide)
        self.assertIn("不是输入共模目标", guide)
        self.assertNotIn("小信号", guide)
        self.assertNotIn("安静输入", guide)

    def test_auto_monitor_proof_survives_all_gains_and_restores_prepared_baseline(self):
        from test_quiet_noise_monitor import monitor_command
        command = monitor_command()
        command["pgaSweep"] = {"gainCodes": list(range(16)), "settleSeconds": 0}
        tail = [item for code in range(16) for item in group(command, code)]
        tail.append({"type": "finish", "restoration": {"status": "restored", "chip": command["chip"]}})
        with tempfile.TemporaryDirectory() as root:
            client, path, manifest, archive, _ = self.serve(root, command, tail)
            self.assertEqual(client.responses[-1]["state"], "complete")
            self.assertEqual(manifest["initialChipBeforeMonitor"], command["monitorPreparation"]["initialChip"])
            self.assertEqual(manifest["initialChip"], command["chip"])
            self.assertEqual(manifest["pgaSweep"]["restoration"]["chip"]["glbCtrl1"] & 0x0800, 0x0800)
            self.assertTrue(manifest["monitorConfiguredBeforeCapture"])
            files = [path / "summary.json", *path.glob("第*档*/run.json"), *path.glob("第*档*/summary.json"),
                     *path.glob("第*档*/第*块*/capture.json")]
            self.assertEqual(len(files), 49)
            for file in files:
                data = json.loads(file.read_text(encoding="utf-8"))
                self.assertEqual(data["monitorPreparation"]["targetSamplePd"], 1)
                self.assertEqual(data["monitorPreparation"]["restorePolicy"], "keep-monitor-enabled")
                self.assertTrue(data["monitorConfiguredBeforeCapture"])
            archive.assert_called_once_with(path)


if __name__ == "__main__":
    unittest.main()
