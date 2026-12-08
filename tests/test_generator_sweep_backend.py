"""Offline protocol regressions with real RAW parsing and pulse qualification."""
import copy
import hashlib
import json
import math
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

from asc_test.automation.generator_sweep import serve_generator_sweep
from test_quiet_noise import FakeBridge, FakeClient, start_command


def command(**changes):
    result = start_command(chipChannel=0)
    result["settings"] = {"axis": "amplitude", "spacing": "linear",
        "start": 1, "end": .5, "step": .5, "fixedFrequencyHz": 100_000,
        "fixedAmplitudeVpp": 1, "settleSeconds": 0, "cycles": 4,
        "repeats": 2, "failureConfirmations": 2, "stopOnFailure": True,
        "minPulseWidthNs": 100, "minPointsPerPulse": 8}
    result["settings"].update(changes)
    result["scope"]["trigger"]["levelVolts"] = 2.7
    result["operatorConfirmation"] = {"wiringConfirmed": True}
    result["generator"] = {"ip": "127.0.0.1", "port": 5555, "selectedChannel": 1}
    return result


class GeneratorConnection:
    def __init__(self, source):
        self.source = source

    def sendall(self, data):
        text = data.decode("ascii").strip()
        match = re.fullmatch(r":(SOURce|OUTPut)([12]):([^ ]+) ([^ ]+)", text)
        if not match:
            raise AssertionError(f"Unexpected generator write {text!r}")
        prefix, channel, field, text_value = match[1], int(match[2]), match[3], match[4]
        self.source.writes.append(text)
        if self.source.fail_frequency_once and field == "FREQuency":
            self.source.fail_frequency_once = False
            raise ConnectionError("simulated failure after amplitude write")
        target = self.source.channels[channel - 1]
        if prefix == "OUTPut" and field == "LOAD":
            target["load"] = "INFINITY" if text_value.upper().startswith("INF") else text_value
            return
        literal_fields = {"FUNCtion:SHAPe": "waveform", "VOLTage:UNIT": "amplitudeUnit"}
        if field in literal_fields:
            target[literal_fields[field]] = text_value.upper()
            return
        numeric_fields = {"VOLTage": "amplitude", "FREQuency": "frequencyHz",
                          "VOLTage:OFFSet": "offsetVolts", "FUNCtion:RAMP:SYMMetry": "symmetryPercent"}
        if field not in numeric_fields:
            raise AssertionError(f"Unexpected generator field {field!r}")
        value = float(text_value)
        target[numeric_fields[field]] = value
        if field == "VOLTage":
            target["amplitudeVpp"] = value
            if self.source.coerce_offset and value != self.source.initial[channel - 1]["amplitudeVpp"]:
                target["offsetVolts"] = 0


class SimGenerator:
    instances = []
    start_output = "OFF"
    fail_frequency_once = False
    fail_restore = False
    coerce_offset = False

    def __init__(self, ip, port):
        self.channels = [
            {"channel": 1, "waveform": "RAMP", "amplitudeUnit": "VPP",
             "amplitude": 2.5, "amplitudeVpp": 2.5, "frequencyHz": 1000,
             "offsetVolts": .3, "symmetryPercent": 50,
             "output": self.start_output, "load": "INFINITY"},
            {"channel": 2, "waveform": "SIN", "amplitudeUnit": "VPP",
             "amplitude": 5, "amplitudeVpp": 5, "frequencyHz": 2000,
             "offsetVolts": -.1, "output": "ON", "load": "50"},
        ]
        self.initial = copy.deepcopy(self.channels)
        self.connection = GeneratorConnection(self)
        self.closed = False
        self.writes = []
        self.output_writes = []
        self.fail_frequency_once = type(self).fail_frequency_once
        type(self).instances.append(self)

    def query(self, text):
        if text != "*OPC?":
            raise AssertionError(text)
        if self.fail_restore and self.channels[0]["amplitudeVpp"] == 2.5 and self.writes:
            raise ConnectionError("simulated restoration acknowledgement failure")
        return "1"

    def snapshot(self):
        return {"identity": "RIGOL,DG4102,SIM,1", "channels": copy.deepcopy(self.channels)}

    def set_output(self, channel, enabled):
        output = "ON" if enabled else "OFF"
        self.channels[channel - 1]["output"] = output
        self.output_writes.append((channel, output))
        return output

    def close(self):
        self.closed = True


class SimScope:
    instances = []
    record_outcomes = []
    fail_capture = None
    mode = "NORM"

    def __init__(self, ip, port):
        self.calls = []
        self.capture_number = 0
        self.n = 10000
        type(self).instances.append(self)

    def configure(self, setup, **options):
        self.setup = copy.deepcopy(setup)
        self.dt = 10 * setup["timebaseSeconds"] / (self.n - 1)
        self.calls.append(("configure", copy.deepcopy(setup)))
        return {"mismatches": [], "settings": {**copy.deepcopy(setup),
            "enabledChannels": [1, 2, 3, 4]}}

    def acquisition(self, message, **options):
        self.calls.append((message["type"], copy.deepcopy(options)))
        stop = message["type"] == "stop"
        return {"acquisition": {"triggerStatusBefore": "RUN" if stop else "STOP",
            "triggerStatus": "STOP" if stop else "AUTO",
            "memoryDepth": self.n, "sampleRate": 1 / getattr(self, "dt", 1e-8)}}

    def capture_stopped(self, emit, **options):
        self.capture_number += 1
        source = SimGenerator.instances[-1].channels[0]
        frequency, amplitude = source["frequencyHz"], source["amplitudeVpp"]
        outcome = (self.record_outcomes[self.capture_number - 1]
                   if self.capture_number <= len(self.record_outcomes) else "normal")
        count = 2 if outcome == "reduced" else 4
        raw = {channel: [] for channel in range(1, 5)}
        for index in range(self.n):
            phase = (index * self.dt * frequency) % 1
            differential = amplitude * (.5 - 2 * abs(phase - .5))
            raw[1].append(2.7 + differential / 2)
            raw[2].append(2.7 - differential / 2)
            up_phase = phase
            down_phase = phase - .5
            width = self.dt * 32 * frequency
            raw[3].append(5 if outcome != "no-pulses" and any(0 <= up_phase - (p + 1) / (2 * (count + 1)) < width for p in range(count)) else 0)
            raw[4].append(5 if outcome != "no-pulses" and any(0 <= down_phase - (p + 1) / (2 * (count + 1)) < width for p in range(count)) else 0)
        capture = {"identity": "RIGOL,MHO5054,SIM,1", "enabledChannels": [1, 2, 3, 4],
            "memoryDepth": self.n, "sampleRate": 1 / self.dt,
            "timebaseSeconds": self.setup["timebaseSeconds"],
            "acquisitionType": self.mode, "screenshotStatus": "missing"}
        emit({"state": "capture-start", "capture": capture})
        for channel in range(1, 5):
            emit({"state": "capture-channel", "channel": {"channel": channel,
                "points": self.n, "xIncrement": self.dt, "xOrigin": 0, "xReference": 0,
                "preamble": [2, 2, self.n, 1, self.dt, 0, 0, .001, 0, 32768]}})
            emit({"state": "capture-chunk", "channel": channel, "start": 1,
                "points": self.n, "csv": "".join(f"{index * self.dt:.17g},{value:.17g}\r\n"
                    for index, value in enumerate(raw[channel]))})
            if self.fail_capture == self.capture_number and channel == 2:
                raise ConnectionError("simulated interrupted RAW transfer")
        return capture


class GeneratorSweepBackendTests(unittest.TestCase):
    def setUp(self):
        SimGenerator.instances = []
        SimGenerator.start_output = "OFF"
        SimGenerator.fail_frequency_once = SimGenerator.fail_restore = False
        SimGenerator.coerce_offset = False
        SimScope.instances = []
        SimScope.record_outcomes = []
        SimScope.fail_capture = None
        SimScope.mode = "NORM"

    def run_protocol(self, directory, start=None, tail=None):
        start = start or command()
        tail = tail if tail is not None else [
            {"type": "step", "index": 1, "chip": start["chip"]},
            {"type": "step", "index": 2, "chip": start["chip"]}, {"type": "finish"}]
        client, bridge = FakeClient([start, *tail]), FakeBridge(directory)
        with patch("asc_test.automation.generator_sweep.time.sleep"), patch("asc_test.automation.generator_sweep.capture_save_policy", return_value={"requireScreenshot": False}), patch("asc_test.automation.generator_sweep.request_archive", return_value={"state": "queued"}) as archive:
            serve_generator_sweep(client, bridge, SimScope, SimGenerator, "sweep-test")
        files = list(Path(directory).glob("*/run.json"))
        manifest = json.loads(files[0].read_text(encoding="utf-8")) if files else None
        self.assertTrue(client.closed)
        self.assertTrue(all(not lock.locked() for lock in (bridge.scope_control_lock, bridge.generator_control_lock, bridge.supply_control_lock)))
        if SimGenerator.instances:
            self.assertTrue(SimGenerator.instances[-1].closed)
        return client, manifest, files[0].parent if files else None, archive.call_count

    def assert_source_restored(self):
        source = SimGenerator.instances[-1]
        self.assertEqual(source.channels, source.initial)
        self.assertTrue(all(text.startswith((":SOURce1:", ":OUTPut1:")) for text in source.writes))

    def test_complete_sweep_uses_real_raw_analysis_and_restores_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            client, manifest, directory, archived = self.run_protocol(tmp)
            self.assertEqual(client.responses[-1]["state"], "complete", client.responses[-1])
            self.assertEqual(manifest["status"], "complete")
            self.assertTrue(manifest["generatorRestored"])
            self.assertEqual([point["verdict"] for point in manifest["points"]], ["normal", "normal"])
            self.assertEqual([len(point["records"]) for point in manifest["points"]], [2, 2])
            self.assertEqual(len(list(directory.glob("第*/第*/CH*.csv"))), 16)
            self.assertFalse((directory / "INCOMPLETE.txt").exists())
            self.assertEqual(archived, 1)
            self.assert_source_restored()

    def test_managed_storage_has_readable_name_guide_and_result_files(self):
        from asc_test.storage.run_storage import configure_storage
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "source"
            configure_storage(root, Path(tmp) / "archives")
            start = command(start=1, end=1, repeats=1)
            tail = [{"type": "step", "index": 1, "chip": start["chip"]}, {"type": "finish"}]
            client, manifest, directory, archived = self.run_protocol(root, start, tail)
            self.assertEqual(manifest["status"], "complete", client.responses[-1])
            self.assertIn("脉冲边界扫描", directory.name)
            self.assertIn("ASC-CH0", directory.name)
            self.assertTrue((directory / "results.csv").is_file())
            self.assertTrue((directory / "summary.json").is_file())
            guide = (directory / "README_文件说明.txt").read_text(encoding="utf-8")
            self.assertIn("CH3=UP", guide)
            self.assertIn("results.csv", guide)
            self.assertEqual(len(list(directory.glob("第*/第*/capture.json"))), 1)
            self.assertEqual(archived, 1)

    def test_offset_coerced_by_amplitude_change_is_restored_after_readback_failure(self):
        SimGenerator.coerce_offset = True
        with tempfile.TemporaryDirectory() as tmp:
            client, manifest, directory, archived = self.run_protocol(tmp)
            self.assertEqual(client.responses[-1]["state"], "error")
            self.assertIn("offsetVolts", client.responses[-1]["message"])
            self.assertTrue(manifest["generatorRestored"])
            self.assertEqual(manifest["points"], [])
            self.assertEqual(archived, 0)
            self.assert_source_restored()
            self.assertTrue(any("VOLTage:OFFSet 0.3" in text for text in SimGenerator.instances[-1].writes))

    def test_successful_archive_request_receives_final_stable_source_files(self):
        def fingerprints(root):
            return {str(path.relative_to(root)): (path.stat().st_mtime_ns, hashlib.sha256(path.read_bytes()).hexdigest())
                    for path in root.rglob("*") if path.is_file()}
        at_request = {}
        def archive_request(root):
            root = Path(root)
            self.assertFalse((root / "INCOMPLETE.txt").exists())
            at_request.update(fingerprints(root))
            return {"state": "queued"}
        start = command(start=1, end=1, repeats=1)
        tail = [{"type": "step", "index": 1, "chip": start["chip"]}, {"type": "finish"}]
        with tempfile.TemporaryDirectory() as tmp:
            client, bridge = FakeClient([start, *tail]), FakeBridge(tmp)
            with patch("asc_test.automation.generator_sweep.time.sleep"), patch("asc_test.automation.generator_sweep.capture_save_policy", return_value={"requireScreenshot": False}), patch("asc_test.automation.generator_sweep.request_archive", side_effect=archive_request) as archived:
                serve_generator_sweep(client, bridge, SimScope, SimGenerator, "sweep-test")
            self.assertEqual(client.responses[-1]["state"], "complete", client.responses[-1])
            archived.assert_called_once()
            directory = next(Path(tmp).glob("*/run.json")).parent
            self.assertEqual(at_request, fingerprints(directory))

    def test_dropped_generator_tcp_is_reconnected_and_physical_source_restored(self):
        class DroppedGenerator(SimGenerator):
            physical = None
            clients = []

            def __init__(self, ip, port):
                super().__init__(ip, port)
                if type(self).physical is None:
                    type(self).physical = self.channels
                else:
                    self.channels = type(self).physical
                type(self).clients.append(self)

            def query(self, text):
                if (len(type(self).clients) == 1 and self.writes
                        and self.channels[0]["amplitudeVpp"] == 2.5):
                    raise ConnectionError("original generator TCP was dropped")
                return super().query(text)

        start = command(start=1, end=1, repeats=1)
        tail = [{"type": "step", "index": 1, "chip": start["chip"]}, {"type": "finish"}]
        with tempfile.TemporaryDirectory() as tmp:
            client, bridge = FakeClient([start, *tail]), FakeBridge(tmp)
            with patch("asc_test.automation.generator_sweep.time.sleep"), patch("asc_test.automation.generator_sweep.capture_save_policy", return_value={"requireScreenshot": False}), patch("asc_test.automation.generator_sweep.request_archive", return_value={"state": "queued"}):
                serve_generator_sweep(client, bridge, SimScope, DroppedGenerator, "sweep-test")
            self.assertEqual(client.responses[-1]["state"], "complete", client.responses[-1])
            manifest = json.loads(next(Path(tmp).glob("*/run.json")).read_text(encoding="utf-8"))
            self.assertTrue(manifest["generatorRestored"])
            self.assertNotIn("restorationError", manifest)
            self.assertEqual(len(DroppedGenerator.clients), 2)
            self.assertEqual(DroppedGenerator.physical, DroppedGenerator.clients[0].initial)
            self.assertTrue(all(source.closed for source in DroppedGenerator.clients))

    def test_abort_and_browser_disconnect_restore_initial_on_and_off_states(self):
        for output in ("ON", "OFF"):
            for ending in ({"type": "abort", "reason": "user stop"}, EOFError("browser lost")):
                self.setUp()
                SimGenerator.start_output = output
                start = command()
                tail = [{"type": "step", "index": 1, "chip": start["chip"]}, ending]
                with self.subTest(output=output, ending=str(ending)), tempfile.TemporaryDirectory() as tmp:
                    client, manifest, directory, archived = self.run_protocol(tmp, start, tail)
                    self.assertEqual(manifest["status"], "aborted" if isinstance(ending, dict) else "failed")
                    self.assertTrue(manifest["generatorRestored"])
                    self.assertEqual(len(manifest["points"]), 1)
                    self.assertTrue((directory / "INCOMPLETE.txt").exists())
                    self.assertEqual(archived, 0)
                    self.assert_source_restored()

    def test_partial_setpoint_write_restores_baseline_and_keeps_failed_manifest(self):
        SimGenerator.fail_frequency_once = True
        with tempfile.TemporaryDirectory() as tmp:
            client, manifest, directory, archived = self.run_protocol(tmp)
            self.assertEqual(client.responses[-1]["state"], "error")
            self.assertIn("after amplitude write", client.responses[-1]["message"])
            self.assertEqual(manifest["points"], [])
            self.assertEqual(archived, 0)
            self.assert_source_restored()

    def test_transfer_failure_retains_completed_and_partial_records_then_restores(self):
        SimScope.fail_capture = 2
        with tempfile.TemporaryDirectory() as tmp:
            client, manifest, directory, archived = self.run_protocol(tmp)
            self.assertEqual(client.responses[-1]["state"], "error")
            self.assertEqual(manifest["status"], "failed")
            self.assertEqual(len(manifest["points"]), 0)
            self.assertEqual(len(list(directory.glob("第*/第01条/capture.json"))), 1)
            self.assertEqual(len(list(directory.glob("第*/第02条/INCOMPLETE.txt"))), 1)
            self.assertEqual(archived, 0)
            self.assert_source_restored()

    def test_confirmed_failure_can_finish_before_range_end(self):
        SimScope.record_outcomes = ["normal", "normal", "no-pulses", "no-pulses"]
        start = command(start=1, end=.1, step=.3)
        with tempfile.TemporaryDirectory() as tmp:
            client, manifest, directory, archived = self.run_protocol(tmp, start)
            self.assertEqual(client.responses[-1]["state"], "complete", client.responses[-1])
            self.assertEqual([point["verdict"] for point in manifest["points"]], ["normal", "no-pulses"])
            saved = [response for response in client.responses if response["state"] == "point-saved"]
            self.assertTrue(saved[-1]["shouldStop"])
            self.assertEqual(manifest["summary"]["boundary"]["bracket"], [1, .7])
            self.assertEqual(manifest["endReason"], "confirmed-boundary")
            self.assertEqual(archived, 1)
            self.assert_source_restored()

    def test_repeat_disagreement_is_unresolved_and_not_a_false_boundary(self):
        SimScope.record_outcomes = ["no-pulses", "normal", "normal"]
        start = command(start=1, end=1)
        tail = [{"type": "step", "index": 1, "chip": start["chip"]}, {"type": "finish"}]
        with tempfile.TemporaryDirectory() as tmp:
            client, manifest, directory, archived = self.run_protocol(tmp, start, tail)
            point = manifest["points"][0]
            self.assertEqual(point["verdict"], "unresolved")
            self.assertEqual(len(point["records"]), 3)
            saved = next(response for response in client.responses if response["state"] == "point-saved")
            self.assertFalse(saved["shouldStop"])
            self.assertIsNone(manifest["summary"]["boundary"]["bracket"])
            self.assert_source_restored()

    def test_frequency_reference_is_frozen_after_first_normal_point(self):
        SimScope.record_outcomes = ["normal", "normal", "reduced", "reduced"]
        start = command(axis="frequency", start=100_000, end=200_000, step=100_000,
                        minPulseWidthNs=50)
        with tempfile.TemporaryDirectory() as tmp:
            client, manifest, directory, archived = self.run_protocol(tmp, start)
            self.assertEqual(client.responses[-1]["state"], "complete")
            first, second = manifest["points"]
            self.assertEqual(first["verdict"], "normal")
            self.assertEqual(second["verdict"], "abnormal")
            self.assertAlmostEqual(second["records"][0]["countRatios"]["up"], .5, places=2)
            self.assertEqual(manifest["referenceDensity"], first["records"][0]["density"])
            self.assert_source_restored()

    def test_chip_change_and_premature_finish_do_not_commit_fake_points(self):
        for tail_kind in ("chip-change", "finish"):
            self.setUp()
            start = command()
            changed = {**start["chip"], "pwCtrl": 0}
            tail = [{"type": "step", "index": 1, "chip": changed}] if tail_kind == "chip-change" else [{"type": "finish"}]
            with self.subTest(tail=tail_kind), tempfile.TemporaryDirectory() as tmp:
                client, manifest, directory, archived = self.run_protocol(tmp, start, tail)
                self.assertEqual(client.responses[-1]["state"], "error")
                self.assertEqual(manifest["points"], [])
                self.assertEqual(archived, 0)
                self.assert_source_restored()

    def test_restoration_failure_is_persisted_and_sent_to_client(self):
        SimGenerator.fail_restore = True
        with tempfile.TemporaryDirectory() as tmp:
            client, manifest, directory, archived = self.run_protocol(tmp)
            self.assertEqual(manifest["status"], "failed")
            self.assertEqual(client.responses[-1]["state"], "error")
            self.assertFalse(manifest["generatorRestored"])
            self.assertIn("restoration", manifest["restorationError"])
            self.assertFalse(client.responses[-1]["generatorRestored"])
            self.assertTrue((directory / "INCOMPLETE.txt").exists())
            self.assertEqual(archived, 0)


if __name__ == "__main__":
    unittest.main()
