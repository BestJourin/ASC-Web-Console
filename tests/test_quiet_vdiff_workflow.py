"""Offline protocol-to-RAW coverage for the one-record quiet VDIFF test."""
import base64
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from asc_test.automation.quiet_noise import serve_quiet_noise
from asc_test.storage.run_storage import configure_storage
from test_quiet_noise import FakeBridge, FakeClient, FakeScope
from test_quiet_noise_monitor import monitor_command


def quiet_command():
    command = monitor_command(channel=1)
    command["settings"] = {"measurementMode": "vout", "inputCondition": "quiet",
                           "voutSamplePd": 1, "blocks": 1, "windowSeconds": .001}
    command["operatorConfirmation"] = {"inputConditionConfirmed": True,
        "quietInputConfirmed": True, "expectedCommonModeVolts": 2.85}
    command["scope"]["timebaseSeconds"] = .0001
    command["scope"]["trigger"]["levelVolts"] = 1.2
    return command


class KnownQuietScope(FakeScope):
    """Real RAW transport; P=N=2.85 V, VDIFF=2.6 V +/-2 mV."""
    dt = 1e-7

    def capture_stopped(self, emit, **options):
        self.calls.append(("capture_stopped", {}, options))
        self.capture_count += 1
        count = 10000
        capture = {"identity": "RIGOL,MHO5054,OFFLINE,1", "enabledChannels": [1, 2, 3],
            "memoryDepth": count, "sampleRate": 1 / self.dt, "timebaseSeconds": .0001,
            "acquisitionType": "NORM", "screenshotStatus": "saved",
            "screenshotJpeg": base64.b64encode(b"\xff\xd8\xffoffline").decode()}
        emit({"state": "capture-start", "capture": dict(capture)})
        capture.pop("screenshotJpeg")
        for channel in (1, 2, 3):
            emit({"state": "capture-channel", "channel": {"channel": channel,
                "points": count, "xIncrement": self.dt, "xOrigin": 0, "xReference": 0}})
            values = [2.85 if channel < 3 else 2.6 + (.002 if index % 2 else -.002)
                      for index in range(count)]
            emit({"state": "capture-chunk", "channel": channel, "start": 1, "points": count,
                "csv": "".join(f"{index * self.dt:.17g},{value:.17g}\r\n"
                                for index, value in enumerate(values))})
        return capture


class QuietVdiffWorkflowTests(unittest.TestCase):
    def setUp(self):
        KnownQuietScope.instances = []

    def serve(self, root, command, tail):
        client = FakeClient([{"type": "capabilities", "protocol": 1}, command, *tail])
        bridge = FakeBridge(root)
        with (patch("asc_test.automation.quiet_noise.time.sleep"),
              patch("asc_test.automation.quiet_noise.capture_save_policy", return_value={"requireScreenshot": True}),
              patch("asc_test.automation.quiet_noise.request_archive", return_value={"state": "queued"}) as archive):
            serve_quiet_noise(client, bridge, KnownQuietScope, "offline-quiet-vdiff")
        self.assertTrue(client.closed)
        self.assertFalse(any(lock.locked() for lock in (bridge.scope_control_lock,
            bridge.generator_control_lock, bridge.supply_control_lock)))
        return client, archive

    def test_one_capture_computes_mean_removed_rms_and_saves_all_raw(self):
        command = quiet_command()
        original = copy.deepcopy(command["chip"])
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "source"
            configure_storage(root, Path(temporary) / "archive")
            client, archive = self.serve(root, command, [
                {"type": "capture", "index": 1, "chip": original}, {"type": "finish"}])
            self.assertEqual(client.responses[-1]["state"], "complete", client.responses[-1])
            self.assertEqual([item["state"] for item in client.responses
                if item["state"] in ("capabilities", "ready", "block-saved", "complete")],
                ["capabilities", "ready", "block-saved", "complete"])
            path = next(root.glob("*/run.json")).parent
            self.assertTrue(path.name.startswith("零差分VDIFF波动_"))
            manifest = json.loads((path / "run.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["status"], "complete")
            self.assertEqual(manifest["noiseSettings"]["blocks"], 1)
            self.assertEqual(manifest["inputCondition"], "quiet")
            self.assertEqual(manifest["chip"], original)
            self.assertNotIn("pgaSweep", manifest)
            self.assertFalse(manifest["generatorModified"])
            self.assertFalse(manifest["supplyModified"])
            self.assertFalse(manifest["captureBackendWritesChip"])
            self.assertEqual(manifest["voutMonitor"]["samplePd"], 1)
            self.assertEqual(manifest["monitorPreparation"]["restorePolicy"], "keep-monitor-enabled")
            self.assertEqual(manifest["operatorConfirmation"]["expectedCommonModeVolts"], 2.85)
            self.assertEqual(manifest["scopeSetup"]["trigger"]["levelVolts"], 1.2)
            self.assertEqual(manifest["scopeReadback"]["timebaseSeconds"], .0001)
            self.assertNotIn("inputAmplitudeVpp", manifest["noiseSettings"])
            self.assertNotIn("inputFrequencyHz", manifest["noiseSettings"])
            block_path = path / manifest["captures"][0]["folder"]
            record = json.loads((block_path / "capture.json").read_text(encoding="utf-8"))
            analysis = json.loads((block_path / "analysis.json").read_text(encoding="utf-8"))
            summary = manifest["summary"]
            for data in (analysis, summary):
                self.assertAlmostEqual(data["signals"]["vout"]["meanVolts"], 2.6)
                self.assertAlmostEqual(data["signals"]["vout"]["acRmsVolts"], .002)
                self.assertAlmostEqual(data["signals"]["vout"]["rawVppVolts"], .004)
                self.assertEqual(data["signals"]["differential"]["acRmsVolts"], 0)
                self.assertAlmostEqual(data["signals"]["commonMode"]["meanVolts"], 2.85)
                self.assertNotIn("voutRepeatability", data)
                self.assertNotIn("up", data)
                self.assertNotIn("down", data)
                self.assertFalse(data["resolution"]["pulseDetectionApplicable"])
                self.assertFalse(data["resolution"]["noiseFloorVerified"])
                self.assertIn("not intrinsic", data["measurementInterpretation"])
            self.assertAlmostEqual(summary["signals"]["vout"]["withinBlockAcRmsVolts"], .002)
            self.assertEqual(summary["signals"]["vout"]["betweenBlockMeanRmsVolts"], 0)
            self.assertEqual(analysis["commonModeExpectation"]["operatorDeclaredVolts"], 2.85)
            self.assertTrue(analysis["vdiffPreview"]["statisticsUseFullRaw"])
            self.assertEqual(analysis["vdiffPreview"]["rawSampleCount"], 10000)
            self.assertEqual(record["scope"]["enabledChannels"], [1, 2, 3])
            self.assertEqual(record["monitorPreparation"]["targetSamplePd"], 1)
            for name in ("CH1.csv", "CH2.csv", "CH3.csv", "analysis.json", "scope.jpg"):
                raw = (block_path / name).read_bytes()
                self.assertEqual(record["files"][name]["sha256"], hashlib.sha256(raw).hexdigest())
                self.assertEqual(record["files"][name]["bytes"], len(raw))
            self.assertEqual(len(list(block_path.glob("CH*.csv"))), 3)
            self.assertEqual(len((block_path / "CH3.csv").read_text().splitlines()), 10001)
            guide = (path / "README_文件说明.txt").read_text(encoding="utf-8")
            self.assertIn("零差分下的 VDIFF 波动", guide)
            self.assertIn("只采一条，不切换PGA", guide)
            self.assertFalse(list(path.rglob("INCOMPLETE.txt")))
            archive.assert_called_once_with(path)
            self.assertEqual(KnownQuietScope.instances[0].capture_count, 1)

    def test_missing_quiet_confirmation_or_invalid_timebase_never_touches_scope(self):
        cases = [quiet_command() for _ in range(3)]
        cases[0]["operatorConfirmation"].pop("expectedCommonModeVolts")
        cases[1]["operatorConfirmation"]["quietInputConfirmed"] = False
        cases[2]["scope"]["timebaseSeconds"] = .002
        for command in cases:
            with self.subTest(command=command), tempfile.TemporaryDirectory() as temporary:
                client, archive = self.serve(Path(temporary), command, [])
                self.assertEqual(client.responses[-1]["state"], "error")
                self.assertFalse(KnownQuietScope.instances)
                self.assertFalse(list(Path(temporary).glob("*/run.json")))
                archive.assert_not_called()


if __name__ == "__main__":
    unittest.main()
