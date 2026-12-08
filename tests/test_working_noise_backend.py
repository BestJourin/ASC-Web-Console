"""Small-signal acquisition integration, without hardware or source changes."""
import json
import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from asc_test.automation.quiet_noise import CAPABILITIES, serve_quiet_noise, validate_settings
from test_quiet_noise import FakeBridge, FakeClient, FakeScope, start_command, vout_command


def working_command(**settings):
    command = start_command()
    command["settings"].update(measurementMode="working", inputCondition="small-signal",
                               inputFrequencyHz=1000, stepSource="nominal", **settings)
    command["operatorConfirmation"] = {"inputConditionConfirmed": True,
                                         "expectedCommonModeVolts": 2.7}
    return command


class NoEventScope(FakeScope):
    def capture_stopped(self, emit, **options):
        def without_events(event):
            if event.get("state") == "capture-chunk" and event["channel"] in (3, 4):
                event = {**event, "csv": "".join(line.split(",", 1)[0] + ",0\r\n"
                    for line in event["csv"].splitlines())}
            emit(event)
        return super().capture_stopped(without_events, **options)


class PeriodicVoutScope(FakeScope):
    dt = 1e-6

    def capture_stopped(self, emit, **options):
        def periodic_vout(event):
            if event.get("state") == "capture-chunk" and event["channel"] == 3:
                rows = []
                for i, line in enumerate(event["csv"].splitlines()):
                    phase = (i % 1000) / 1000
                    triangle = 1 - 4 * abs(phase - .5)
                    offset = (-1 if (i // 1000) % 2 == 0 else 1) * .001 * self.capture_count
                    rows.append(line.split(",", 1)[0] + f",{2.6 + .02 * triangle + offset:.17g}\r\n")
                event = {**event, "csv": "".join(rows)}
            emit(event)
        return super().capture_stopped(periodic_vout, **options)


class StuckDownScope(FakeScope):
    def capture_stopped(self, emit, **options):
        def stuck_down(event):
            if event.get("state") == "capture-chunk" and event["channel"] == 4:
                event = {**event, "csv": "".join(line.split(",", 1)[0] + ",5\r\n"
                    for line in event["csv"].splitlines())}
            emit(event)
        return super().capture_stopped(stuck_down, **options)


class WorkingNoiseBackendTests(unittest.TestCase):
    def setUp(self):
        for scope in (FakeScope, NoEventScope):
            scope.instances = []
            scope.mode = "NORM"
            scope.missing_image = scope.mismatch = scope.fail_second = False
            scope.dt = 10e-9

    def run_protocol(self, root, command, tail=None, scope_class=FakeScope):
        tail = tail if tail is not None else [
            {"type": "capture", "index": index, "chip": command["chip"]} for index in (1, 2)] + [{"type": "finish"}]
        client, bridge = FakeClient([command, *tail]), FakeBridge(root)
        with patch("asc_test.automation.quiet_noise.time.sleep"), patch("asc_test.automation.quiet_noise.capture_save_policy", return_value={"requireScreenshot": False}), patch("asc_test.automation.quiet_noise.request_archive") as archive:
            serve_quiet_noise(client, bridge, scope_class, "small-signal-test")
        paths = list(Path(root).glob("*/run.json"))
        manifest = json.loads(paths[0].read_text(encoding="utf-8")) if paths else None
        self.assertTrue(client.closed)
        self.assertTrue(all(not lock.locked() for lock in (
            bridge.scope_control_lock, bridge.generator_control_lock, bridge.supply_control_lock)))
        return client, manifest, paths[0].parent if paths else None, archive.call_count

    def test_capability_and_validation_reject_mislabeled_or_invalid_small_input(self):
        self.assertTrue(CAPABILITIES["quietNoiseSmallSignalSupported"])
        self.assertTrue(CAPABILITIES["quietNoiseWorkingSupported"])
        settings = working_command()["settings"]
        self.assertEqual(validate_settings(settings)["inputFrequencyHz"], 1000)
        for changes in ({"inputCondition": "quiet"}, {"inputCondition": "unknown"},
                        {"inputFrequencyHz": float("nan")}, {"inputFrequencyHz": True},
                        {"inputFrequencyHz": 0}, {"inputFrequencyHz": 1_000_001},
                        {"stepSource": "fit-this-record"},
                        {"stepSource": "preset", "upStepMillivolts": 10},
                        {"stepSource": "preset", "upStepMillivolts": 0, "downStepMillivolts": 10}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                validate_settings({**settings, **changes})

    def test_small_input_confirmation_cannot_be_replaced_by_quiet_checkbox(self):
        command = working_command()
        command["operatorConfirmation"] = {"quietInputConfirmed": True, "expectedCommonModeVolts": 2.7}
        with tempfile.TemporaryDirectory() as root:
            client, manifest, path, archives = self.run_protocol(root, command)
            self.assertIsNone(manifest)
            self.assertFalse(FakeScope.instances)
            self.assertEqual(archives, 0)
            self.assertIn("retained small-signal", client.responses[-1]["message"])

    def test_nominal_working_run_preserves_raw_decoder_actual_input_and_archives_after_finish(self):
        command = working_command()
        with tempfile.TemporaryDirectory() as root:
            client, manifest, path, archives = self.run_protocol(root, command)
            self.assertEqual(client.responses[-1]["state"], "complete", client.responses[-1])
            self.assertEqual(archives, 1)
            self.assertEqual(manifest["measurementMode"], "working")
            self.assertEqual(manifest["inputCondition"], "small-signal")
            self.assertEqual(manifest["inputFrequencyHz"], 1000)
            self.assertEqual(manifest["decoder"]["stepSource"], "nominal")
            self.assertEqual(manifest["decoder"]["upStepMillivolts"], 64)
            self.assertTrue(manifest["decoder"]["frozenBeforeAcquisition"])
            self.assertFalse(manifest["generatorModified"])
            self.assertFalse(manifest["chipModified"])
            self.assertFalse(manifest["supplyModified"])
            result = manifest["summary"]
            self.assertEqual(result["measurementMode"], "working")
            self.assertEqual(result["inputCondition"], "small-signal")
            self.assertEqual(result["working"]["status"], "available")
            self.assertTrue(math.isfinite(result["working"]["rmseVolts"]))
            self.assertEqual(result["working"]["periodic"]["status"], "unavailable")
            self.assertAlmostEqual(result["inputObservation"]["commonModeMeanVolts"], 2.7)
            self.assertIn("deliberate small input", result["diagnostics"]["inputRmsMeaning"])
            for capture in manifest["captures"]:
                folder = path / capture["folder"]
                self.assertIn("工作输入", folder.name)
                self.assertEqual(len(list(folder.glob("CH*.csv"))), 4)
                self.assertEqual(len((folder / "CH1.csv").read_text().splitlines()), 10001)
                metadata = json.loads((folder / "capture.json").read_text(encoding="utf-8"))
                self.assertEqual(metadata["inputCondition"], "small-signal")
                self.assertEqual(metadata["decoder"]["upStepMillivolts"], 64)
                analysis = json.loads((folder / "analysis.json").read_text(encoding="utf-8"))
                self.assertEqual(analysis["working"]["upStepVolts"], .064)
                self.assertEqual(analysis["working"]["status"], "available")
                self.assertTrue(analysis["working"]["measurementQualified"])
                self.assertFalse((folder / "INCOMPLETE.txt").exists())

    def test_preset_steps_are_frozen_and_not_fitted_to_this_record(self):
        command = working_command()
        command["settings"].update(stepSource="preset", upStepMillivolts=90.5, downStepMillivolts=85.4)
        with tempfile.TemporaryDirectory() as root:
            client, manifest, path, archives = self.run_protocol(root, command)
            self.assertEqual(client.responses[-1]["state"], "complete", client.responses[-1])
            for block in manifest["captures"]:
                analysis = json.loads((path / block["folder"] / "analysis.json").read_text(encoding="utf-8"))
                self.assertEqual(analysis["working"]["stepSource"], "preset")
                self.assertEqual(analysis["working"]["upStepVolts"], .0905)
                self.assertEqual(analysis["working"]["downStepVolts"], .0854)

    def test_no_events_still_saves_all_raw_without_inventing_zero_rmse(self):
        with tempfile.TemporaryDirectory() as root:
            client, manifest, path, archives = self.run_protocol(root, working_command(), scope_class=NoEventScope)
            self.assertEqual(client.responses[-1]["state"], "complete", client.responses[-1])
            self.assertEqual(archives, 1)
            self.assertEqual(manifest["summary"]["working"]["status"], "unavailable")
            self.assertIsNone(manifest["summary"]["working"]["rmseVolts"])
            self.assertFalse(manifest["summary"]["working"]["measurementQualified"])
            self.assertTrue((path / manifest["captures"][0]["folder"] / "CH4.csv").is_file())

    def test_normal_sampling_required_and_nominal_zero_code_has_explicit_raw_alternative(self):
        for field, value, expected in (("glbCtrl1", 0x0800, "normal sampling"),
                                       ("ch1Ctrl", 0x000d, "use events or VOUT")):
            command = working_command()
            command["chip"][field] = value
            with self.subTest(field=field), tempfile.TemporaryDirectory() as root:
                client, manifest, path, archives = self.run_protocol(root, command)
                self.assertEqual(client.responses[-1]["state"], "error")
                self.assertIn(expected, client.responses[-1]["message"])
                self.assertIsNone(manifest)
                self.assertFalse(FakeScope.instances)

    def test_working_rejects_temperature_calibration_and_bypass_before_capture(self):
        for bit in (9, 12, 13, 15):
            command = working_command()
            command["chip"]["glbCtrl1"] = 1 << bit
            with self.subTest(bit=bit), tempfile.TemporaryDirectory() as root:
                client, manifest, path, archives = self.run_protocol(root, command)
                self.assertEqual(client.responses[-1]["state"], "error")
                self.assertIn("calibration/bypass", client.responses[-1]["message"])
                self.assertIsNone(manifest)
                self.assertFalse(FakeScope.instances)
                self.assertEqual(archives, 0)

    def test_small_signal_vout_and_events_keep_intentional_waveform_labels(self):
        for mode in ("vout", "events"):
            command = vout_command(sample_pd=0) if mode == "vout" else start_command()
            command["settings"].update(measurementMode=mode, inputCondition="small-signal", inputFrequencyHz=1000)
            command["operatorConfirmation"] = {"inputConditionConfirmed": True, "expectedCommonModeVolts": 2.7}
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as root:
                client, manifest, path, archives = self.run_protocol(root, command)
                self.assertEqual(client.responses[-1]["state"], "complete", client.responses[-1])
                self.assertIn("小信号输入", manifest["captures"][0]["folder"])
                self.assertEqual(manifest["summary"]["inputCondition"], "small-signal")
                self.assertFalse(manifest["summary"]["diagnostics"]["quietInputVerified"])
                self.assertIn("intentional input waveform", manifest["summary"]["measurementInterpretation"])
                if mode == "vout":
                    self.assertIn("deliberate input", manifest["summary"]["diagnostics"]["voutRmsMeaning"])
                    self.assertNotIn("up", manifest["summary"])
                else:
                    self.assertIn("not quiet-input false-trigger", manifest["summary"]["diagnostics"]["rateMeaning"])

    def test_vout_small_signal_periodic_scatter_is_saved_and_power_pooled_without_events(self):
        command = vout_command(sample_pd=0)
        command["settings"].update(inputCondition="small-signal", inputFrequencyHz=1000)
        command["operatorConfirmation"] = {"inputConditionConfirmed": True, "expectedCommonModeVolts": 2.7}
        with tempfile.TemporaryDirectory() as root:
            client, manifest, path, archives = self.run_protocol(root, command, scope_class=PeriodicVoutScope)
            self.assertEqual(client.responses[-1]["state"], "complete", client.responses[-1])
            self.assertEqual(archives, 1)
            rows = []
            for capture in manifest["captures"]:
                analysis = json.loads((path / capture["folder"] / "analysis.json").read_text(encoding="utf-8"))
                periodic = analysis["voutRepeatability"]
                self.assertEqual(periodic["status"], "available")
                self.assertEqual(periodic["completeCycles"], 9)
                self.assertTrue(periodic["measurementQualified"])
                self.assertFalse(periodic["pureNoiseCalculated"])
                self.assertGreater(analysis["signals"]["vout"]["acRmsVolts"], periodic["withinPhaseRmsVolts"] * 3)
                self.assertNotIn("up", analysis)
                rows.append(periodic)
            summary = manifest["summary"]["voutRepeatability"]
            self.assertEqual(summary["status"], "available")
            self.assertEqual(summary["availableBlocks"], 2)
            self.assertEqual(summary["unavailableBlocks"], 0)
            self.assertFalse(summary["crossBlockPhaseMeansJoined"])
            self.assertEqual(summary["periodBasis"], "operator-declared-frequency")
            self.assertFalse(summary["periodicInputVerified"])
            expected = math.sqrt(sum(row["withinPhaseSquaredErrorVolts2"] for row in rows)
                                 / sum(row["contributingSamples"] for row in rows))
            self.assertAlmostEqual(summary["withinPhaseRmsVolts"], expected, places=12)
            self.assertAlmostEqual(expected, math.sqrt(2.5 * 80 / 81) * .001, places=10)

    def test_non_normal_scope_keeps_raw_and_disqualifies_working_measurement(self):
        FakeScope.mode = "AVER"
        with tempfile.TemporaryDirectory() as root:
            client, manifest, path, archives = self.run_protocol(root, working_command())
            self.assertEqual(client.responses[-1]["state"], "complete", client.responses[-1])
            working = manifest["summary"]["working"]
            self.assertFalse(working["scopeModeNormal"])
            self.assertFalse(working["measurementQualified"])
            self.assertTrue(any("Non-Normal" in warning for warning in working["warnings"]))
            self.assertIsNone(manifest["summary"]["up"]["ratePerSecond"])
            self.assertTrue((path / manifest["captures"][0]["folder"] / "CH1.csv").is_file())

    def test_output_that_never_arms_low_cannot_qualify_available_reconstruction(self):
        with tempfile.TemporaryDirectory() as root:
            client, manifest, path, archives = self.run_protocol(root, working_command(), scope_class=StuckDownScope)
            self.assertEqual(client.responses[-1]["state"], "complete", client.responses[-1])
            self.assertEqual(manifest["summary"]["working"]["status"], "available")
            self.assertFalse(manifest["summary"]["resolution"]["rateReliable"])
            self.assertFalse(manifest["summary"]["working"]["measurementQualified"])
            block = json.loads((path / manifest["captures"][0]["folder"] / "analysis.json").read_text(encoding="utf-8"))
            self.assertFalse(block["down"]["everArmedLow"])
            self.assertFalse(block["working"]["measurementQualified"])

    def test_transfer_failure_preserves_first_working_block_without_archive(self):
        FakeScope.fail_second = True
        with tempfile.TemporaryDirectory() as root:
            client, manifest, path, archives = self.run_protocol(root, working_command())
            self.assertEqual(client.responses[-1]["state"], "error")
            self.assertEqual(manifest["status"], "failed")
            self.assertEqual(len(manifest["captures"]), 1)
            self.assertEqual(archives, 0)
            self.assertTrue((path / manifest["captures"][0]["folder"] / "analysis.json").is_file())
            self.assertTrue((path / "第002块_工作输入" / "CH2.csv").is_file())
            self.assertTrue((path / "第002块_工作输入" / "INCOMPLETE.txt").is_file())


if __name__ == "__main__":
    unittest.main()
