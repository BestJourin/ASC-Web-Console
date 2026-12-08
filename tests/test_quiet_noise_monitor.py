"""Offline automatic VDIFF monitor preflight and metadata regressions."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from asc_test.automation.quiet_noise import CAPABILITIES, _monitor_preparation, serve_quiet_noise
from test_quiet_noise import FakeBridge, FakeClient, FakeScope, vout_command


def monitor_command(channel=1):
    command = vout_command(channel=channel, sample_pd=1)
    command["settings"].update(blocks=1, inputCondition="periodic-input", inputFrequencyHz=1000, inputAmplitudeVpp=1)
    command["operatorConfirmation"] = {"inputConditionConfirmed": True, "triggerLevelVolts": 1.2}
    initial = {**command["chip"], "glbCtrl0": 0x13ac, "glbCtrl1": 0xf655}
    prepared = {**initial, "glbCtrl0": (initial["glbCtrl0"] & ~0xe000) | ((4 + channel) << 13),
                "glbCtrl1": (initial["glbCtrl1"] & ~0xba00) | 0x0800}
    command["chip"] = prepared
    command["monitorPreparation"] = {"status": "verified", "autoConfigured": True,
        "initialChip": initial, "preparedChip": prepared, "restorePolicy": "keep-monitor-enabled"}
    return command


class AutomaticMonitorTests(unittest.TestCase):
    def setUp(self):
        FakeScope.instances = []
        FakeScope.mode = "NORM"
        FakeScope.missing_image = FakeScope.mismatch = FakeScope.fail_second = False
        FakeScope.dt = 10e-9

    def serve(self, root, messages):
        client, bridge = FakeClient(messages), FakeBridge(root)
        with (patch("asc_test.automation.quiet_noise.time.sleep"),
              patch("asc_test.automation.quiet_noise.capture_save_policy", return_value={"requireScreenshot": False}),
              patch("asc_test.automation.quiet_noise.request_archive") as archive,
              patch("asc_test.automation.quiet_noise.preflight_storage") as preflight):
            serve_quiet_noise(client, bridge, FakeScope, "offline-monitor")
        self.assertTrue(client.closed)
        self.assertFalse(any(lock.locked() for lock in (bridge.scope_control_lock, bridge.generator_control_lock, bridge.supply_control_lock)))
        return client, archive, preflight

    def test_capability_only_disconnect_and_abort_have_no_capture_side_effects(self):
        self.assertTrue(CAPABILITIES["quietNoiseAutoMonitorSupported"])
        for tail in ([], [{"type": "abort"}]):
            with self.subTest(tail=tail), tempfile.TemporaryDirectory() as root:
                client, archive, preflight = self.serve(root, [{"type": "capabilities", "protocol": 1}, *tail])
                self.assertEqual(client.responses[0]["state"], "capabilities")
                self.assertTrue(client.responses[0]["quietNoiseAutoMonitorSupported"])
                self.assertEqual([r["state"] for r in client.responses], ["capabilities", "aborted"] if tail else ["capabilities"])
                self.assertEqual(list(Path(root).iterdir()), [])
                self.assertEqual(FakeScope.instances, [])
                archive.assert_not_called(); preflight.assert_not_called()

    def test_preflight_then_start_saves_verified_before_after_in_all_outputs(self):
        command = monitor_command()
        with tempfile.TemporaryDirectory() as root:
            client, archive, _ = self.serve(root, [
                {"type": "capabilities", "protocol": 1}, command,
                {"type": "capture", "index": 1, "chip": command["chip"]}, {"type": "finish"}])
            self.assertEqual([r["state"] for r in client.responses if r["state"] in ("capabilities", "ready", "complete")], ["capabilities", "ready", "complete"])
            path = next(Path(root).glob("*/run.json")).parent
            for file in [path / "run.json", path / "summary.json", *path.glob("第*块*/capture.json")]:
                data = json.loads(file.read_text(encoding="utf-8"))
                proof = data["monitorPreparation"]
                self.assertEqual(proof["initialChip"], command["monitorPreparation"]["initialChip"])
                self.assertEqual(proof["preparedChip"], command["chip"])
                self.assertEqual(proof["targetSamplePd"], 1)
                self.assertEqual(proof["targetToutSelect"], 5)
                self.assertEqual(proof["restorePolicy"], "keep-monitor-enabled")
                self.assertTrue(data["monitorConfiguredBeforeCapture"])
            manifest = json.loads((path / "run.json").read_text(encoding="utf-8"))
            self.assertTrue(manifest["chipModified"])
            self.assertTrue(manifest["chipWriteAttempted"])
            self.assertFalse(manifest["captureBackendWritesChip"])
            archive.assert_called_once_with(path)

    def test_already_prepared_monitor_is_still_verified_and_not_claimed_modified(self):
        command = monitor_command()
        command["monitorPreparation"]["initialChip"] = command["chip"].copy()
        normalized = _monitor_preparation(command["monitorPreparation"], command["chip"], command["settings"])
        self.assertEqual(normalized["initialChip"], normalized["preparedChip"])
        with tempfile.TemporaryDirectory() as root:
            _, _, _ = self.serve(root, [command, {"type": "abort"}])
            manifest = json.loads(next(Path(root).glob("*/run.json")).read_text(encoding="utf-8"))
            self.assertFalse(manifest["chipModified"])
            self.assertTrue(manifest["chipWriteAttempted"])

    def test_invalid_proof_is_rejected_before_scope_or_storage(self):
        mutations = [
            lambda c: c["monitorPreparation"].update(status="requested"),
            lambda c: c["monitorPreparation"].update(autoConfigured=1),
            lambda c: c["monitorPreparation"].update(restorePolicy="restore-normal"),
            lambda c: c["monitorPreparation"]["initialChip"].update(glbCtrl0=True),
            lambda c: c["monitorPreparation"]["initialChip"].update(chipChannel=2),
            lambda c: c["monitorPreparation"]["initialChip"].update(ch1Ctrl=c["chip"]["ch1Ctrl"] ^ 4),
            lambda c: c["monitorPreparation"]["initialChip"].update(pwCtrl=c["chip"]["pwCtrl"] ^ 1),
            lambda c: c["monitorPreparation"]["initialChip"].update(glbCtrl0=c["monitorPreparation"]["initialChip"]["glbCtrl0"] ^ 1),
            lambda c: c["monitorPreparation"]["initialChip"].update(glbCtrl1=c["monitorPreparation"]["initialChip"]["glbCtrl1"] ^ 1),
            lambda c: c["monitorPreparation"].update(preparedChip={**c["chip"], "pwCtrl": 0}),
            lambda c: (c["settings"].update(voutSamplePd=0), c["chip"].update(glbCtrl1=c["chip"]["glbCtrl1"] & ~0x0800)),
        ]
        for index, mutate in enumerate(mutations):
            with self.subTest(index=index), tempfile.TemporaryDirectory() as root:
                command = copy.deepcopy(monitor_command()); mutate(command)
                client, archive, preflight = self.serve(root, [command])
                self.assertEqual(client.responses[-1]["state"], "error")
                self.assertEqual(list(Path(root).iterdir()), [])
                self.assertEqual(FakeScope.instances, [])
                archive.assert_not_called(); preflight.assert_not_called()

    def test_wrong_or_repeated_preflight_protocol_has_no_side_effects(self):
        for messages in ([{"type": "capabilities", "protocol": True}],
                         [{"type": "capabilities", "protocol": 1}, {"type": "capabilities", "protocol": 1}]):
            with self.subTest(messages=messages), tempfile.TemporaryDirectory() as root:
                client, archive, preflight = self.serve(root, messages)
                self.assertEqual(client.responses[-1]["state"], "error")
                self.assertFalse(FakeScope.instances)
                self.assertEqual(list(Path(root).iterdir()), [])
                archive.assert_not_called(); preflight.assert_not_called()


if __name__ == "__main__":
    unittest.main()
