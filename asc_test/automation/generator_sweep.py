"""Stepped generator amplitude/frequency sweeps with simultaneous pulse evidence."""
from __future__ import annotations

import base64
from contextlib import ExitStack
from datetime import datetime
import csv
import logging
import math
import os
import time

from asc_test.analysis.generator_sweep_analysis import (FAILURE_VERDICTS, assess_point, build_plan,
                                      summarize_results, validate_settings)
from asc_test.automation.quiet_noise import QUIET_TIMEZONE, RawQuietBlock, _derived_settings, _fingerprint
from asc_test.storage.run_storage import create_run_path, preflight_storage, request_archive
from asc_test.storage.save_policy import capture_save_policy
from asc_test.automation.t06_baseline import (channel_signals, chip_channel, chip_readback, instrument_address,
                          read_scope_options, receive, round_scope_timebase, write_json)

CAPABILITIES = {"generatorSweepSupported": True, "generatorSweepProtocol": 1}


def _now():
    return datetime.now(QUIET_TIMEZONE).isoformat()


def _chip(value, channel):
    result = chip_readback(value, require_power=True, channel=channel)
    if result["glbCtrl1"] & 0xb200:
        raise ValueError("Restore normal sampling and disable temperature/calibration test paths before sweeping")
    return {**result, "chipChannel": channel}


def _selected(snapshot, channel):
    return next(row for row in snapshot["channels"] if row["channel"] == channel)


def _verify_output_ranges(channels, settings):
    for channel in channels:
        if channel["channel"] not in (3, 4):
            continue
        center = -channel["offsetVolts"]
        margin = 3.5 * channel["scaleVolts"]
        if not (center - margin < settings["eventLowVolts"]
                < settings["eventHighVolts"] < center + margin):
            raise ValueError(f"CH{channel['channel']} scope range must include both pulse thresholds with margin; increase V/div or recenter its offset")


def _same_source(actual, expected):
    for key in ("waveform", "amplitudeUnit"):
        if actual.get(key) != expected.get(key):
            raise ValueError(f"Generator {key} changed unexpectedly")
    if (actual.get("output") in ("ON", "1")) != (expected.get("output") in ("ON", "1")):
        raise ValueError("Generator output state changed unexpectedly")
    for key in ("amplitudeVpp", "frequencyHz", "offsetVolts", "symmetryPercent"):
        absolute = .001 if key == "amplitudeVpp" else 1e-6
        if not math.isclose(actual[key], expected[key], rel_tol=1e-5, abs_tol=absolute):
            raise ValueError(f"Generator {key} readback mismatch: {actual[key]} vs {expected[key]}")
    if _normalized_load(actual["load"]) != _normalized_load(expected["load"]):
        raise ValueError("Generator output load changed unexpectedly")


def _normalized_load(value):
    text = str(value).strip().upper()
    if text.startswith("INF"):
        return "INF"
    try:
        return "50" if math.isclose(float(text), 50) else text
    except ValueError:
        return text


def set_source(generator, channel, amplitude, frequency, expected, output):
    generator.deadline = None
    # Keep the fixture's waveform, offset, load, and unselected physical output.
    commands = [f":SOURce{channel}:VOLTage {amplitude:.12g}",
                f":SOURce{channel}:FREQuency {frequency:.12g}"]
    for command in commands:
        generator.connection.sendall((command + "\n").encode("ascii"))
    if generator.query("*OPC?") != "1":
        raise RuntimeError("Generator did not acknowledge the sweep setpoint")
    generator.set_output(channel, output)
    snapshot = generator.snapshot()
    actual = _selected(snapshot, channel)
    wanted = {**expected, "amplitudeVpp": amplitude, "amplitude": amplitude,
              "frequencyHz": frequency, "output": "ON" if output else "OFF"}
    _same_source(actual, wanted)
    return snapshot


def restore_source(generator, channel, initial):
    """Restore the selected output even if setpoint coupling changed its offset."""
    generator.deadline = None
    load = _normalized_load(initial["load"])
    if load not in ("INF", "50"):
        raise ValueError(f"Unsupported initial generator load {initial['load']}")
    commands = [
        f":OUTPut{channel}:LOAD {'INFinity' if load == 'INF' else '50'}",
        f":SOURce{channel}:FUNCtion:SHAPe RAMP",
        f":SOURce{channel}:VOLTage:UNIT VPP",
        f":SOURce{channel}:VOLTage {initial['amplitudeVpp']:.12g}",
        f":SOURce{channel}:FREQuency {initial['frequencyHz']:.12g}",
        f":SOURce{channel}:VOLTage:OFFSet {initial['offsetVolts']:.12g}",
        f":SOURce{channel}:FUNCtion:RAMP:SYMMetry {initial['symmetryPercent']:.12g}",
    ]
    for command in commands:
        generator.connection.sendall((command + "\n").encode("ascii"))
    if generator.query("*OPC?") != "1":
        raise RuntimeError("Generator did not acknowledge restoration")
    generator.set_output(channel, initial["output"] in ("ON", "1"))
    snapshot = generator.snapshot()
    _same_source(_selected(snapshot, channel), initial)
    return snapshot


def _clip_channels(traces):
    clipped = []
    for channel in (1, 2):
        values = traces.values[channel]
        preamble = traces.channels[channel].get("preamble", [])
        if len(preamble) != 10 or preamble[7] <= 0:
            continue
        # RIGOL ASCII preamble reports the 16-bit conversion rails.
        low = (0 - preamble[9] - preamble[8]) * preamble[7]
        high = (65535 - preamble[9] - preamble[8]) * preamble[7]
        # The scope rounds preamble scale values. Require a substantial flat
        # plateau near an estimated rail, not a single sample near that rail.
        tolerance = max(abs(preamble[7]) * (abs(preamble[8]) + 65536) * .06, 1e-9)
        lo, hi = min(values), max(values)
        plateau = max(8, math.ceil(len(values) * .005))
        low_flat = sum(abs(value - lo) <= abs(preamble[7]) for value in values) >= plateau
        high_flat = sum(abs(value - hi) <= abs(preamble[7]) for value in values) >= plateau
        if (low_flat and abs(lo - low) <= tolerance) or (high_flat and abs(hi - high) <= tolerance):
            clipped.append(channel)
    return clipped


def _point_verdict(records, settings):
    verdicts = [record["verdict"] for record in records]
    consecutive = 0
    for verdict in verdicts:
        consecutive = consecutive + 1 if verdict in FAILURE_VERDICTS else 0
    if consecutive >= settings["failureConfirmations"]:
        failed = verdicts[-consecutive:]
        return "no-pulses" if all(v == "no-pulses" for v in failed) else "abnormal"
    if len(verdicts) >= settings["repeats"] and all(v == "normal" for v in verdicts):
        return "normal"
    return "unresolved"


class GeneratorSweepRun:
    def __init__(self, root, command, settings, plan, chip, baseline, build):
        self.settings, self.plan, self.chip = settings, plan, chip
        self.baseline = baseline
        self.channel = command["generator"]["selectedChannel"]
        self.reference_density = None
        self.expected_source = _selected(baseline, self.channel)
        self.run_name = datetime.now(QUIET_TIMEZONE).strftime("%Y%m%d_%H%M%S_%f") + "_generator_sweep"
        self.manifest = {"version": 1, "protocol": 1, "testItem": "generator_sweep",
            "runName": self.run_name, "startedAt": _now(), "status": "running",
            "chipChannel": chip["chipChannel"], "chip": chip, "settings": _derived_settings(chip),
            "sweepSettings": settings, "plan": plan, "scopeChannels": channel_signals(chip["chipChannel"]),
            "requestedScope": command["scope"], "generator": command["generator"],
            "initialGenerator": baseline, "generatorRestored": False,
            "operatorConfirmation": command["operatorConfirmation"],
            "webBuild": str(command.get("webBuild", ""))[:100], "bridgeBuild": build,
            "captureSavePolicy": capture_save_policy(root), "points": [],
            "timingMeaning": "Discrete setpoints with fixed settle waits; capture/export add variable time.",
            "boundaryMeaning": "Observed normal-to-failed bracket under selected criteria; unresolved data are retained."}
        self.path = create_run_path(root, self.run_name, self.manifest)
        self.marker = self.path / "INCOMPLETE.txt"
        self.marker.write_text("Sweep incomplete. See run.json.\n", encoding="utf-8")
        self.save()

    def save(self):
        self.manifest["summary"] = summarize_results(self.manifest["points"], self.settings)
        write_json(self.path / "run.json", self.manifest)
        write_json(self.path / "summary.json", {"runName": self.run_name,
            "status": self.manifest["status"], "settings": self.settings,
            "summary": self.manifest["summary"], "points": self.manifest["points"],
            "generatorRestored": self.manifest["generatorRestored"],
            "restorationError": self.manifest.get("restorationError")})
        columns = ["index", "value", "frequencyHz", "amplitudeVpp", "differentialVpp",
                   "upCount", "downCount", "verdict", "reason"]
        temporary = self.path / "results.csv.tmp"
        with temporary.open("w", encoding="utf-8-sig", newline="") as output:
            writer = csv.DictWriter(output, fieldnames=columns)
            writer.writeheader()
            for point in self.manifest["points"]:
                writer.writerow({**{key: point.get(key) for key in columns},
                                 "reason": " | ".join(point["reasons"])})
        os.replace(temporary, self.path / "results.csv")

    def capture_record(self, scope, folder, index, frequency, generator_snapshot, progress):
        folder.mkdir(exist_ok=False)
        marker = folder / "INCOMPLETE.txt"
        marker.write_text("RAW record incomplete.\n", encoding="utf-8")
        traces = RawQuietBlock(folder)
        try:
            verification = scope.configure(self.setup, t06=True, verify_only=True)
            if verification.get("mismatches") or verification["settings"].get("enabledChannels") != [1, 2, 3, 4]:
                raise ValueError("Scope settings changed before a repeated sweep record")
            progress(stage="acquiring", index=index)
            started = scope.acquisition({"type": "acquisition-read"}, auto_run=True,
                depth_candidates=(self.manifest["requestedScope"]["memoryDepth"],))["acquisition"]
            if started.get("triggerStatus") == "STOP":
                raise RuntimeError("Scope did not start a fresh sweep record")
            rate, depth = started.get("sampleRate"), started.get("memoryDepth")
            if type(rate) not in (int, float) or not math.isfinite(rate) or rate <= 0 or type(depth) is not int or depth < 2:
                raise ValueError("Invalid scope sample rate or depth")
            wait = max(.05, 25 * self.setup["timebaseSeconds"], 2 * depth / rate)
            remaining = wait
            while remaining > 0:
                tick = min(remaining, .5)
                time.sleep(tick)
                remaining -= tick
                if wait > 1:
                    progress(stage="acquiring", index=index, remainingSeconds=max(0, remaining))
            paused = scope.acquisition({"type": "stop"})["acquisition"]
            if paused.get("triggerStatusBefore") == "STOP" or paused.get("triggerStatus") != "STOP":
                raise RuntimeError("Cannot confirm a fresh sweep acquisition")
            previous = 0.0
            def emit(event):
                nonlocal previous
                traces.emit(event)
                if event.get("state") == "capture-chunk" and time.monotonic() - previous > .4:
                    previous = time.monotonic()
                    progress(stage="exporting", index=index, channel=event["channel"],
                             pointsReceived=traces.counts[event["channel"]])
            capture = dict(scope.capture_stopped(emit=emit, include_screenshot=True,
                require_already_stopped=True, screenshot_attempts=2, screenshot_timeout_s=1.5, adaptive_chunks=True))
            window = traces.finish(capture)
            if not math.isclose(capture.get("timebaseSeconds", 0), self.setup["timebaseSeconds"], rel_tol=1e-6):
                raise ValueError("Scope timebase changed during sweep acquisition")
            capture["clippedChannels"] = _clip_channels(traces)
            capture["clippingAssessment"] = "Repeated plateau near estimated RAW ADC rail; limited by preamble rounding"
            result = assess_point(traces.values, window["sampleIntervalSeconds"], frequency,
                self.settings, self.reference_density, capture)
            write_json(folder / "analysis.json", result)
            encoded = capture.pop("screenshotJpeg", None) or traces.capture.get("screenshotJpeg")
            required = [f"CH{channel}.csv" for channel in range(1, 5)] + ["analysis.json"]
            if encoded:
                image = base64.b64decode(encoded, validate=True)
                if not image.startswith(b"\xff\xd8\xff"):
                    raise ValueError("Invalid sweep screenshot")
                (folder / "scope.jpg").write_bytes(image)
                required.append("scope.jpg")
            elif self.manifest["captureSavePolicy"].get("requireScreenshot"):
                raise ValueError("Required screenshot missing; sweep RAW retained")
            write_json(folder / "capture.json", {"complete": True, "chip": self.chip,
                "scope": capture, "window": window, "generator": generator_snapshot,
                "scopeSettingsReadback": self.scope_readback, "capturedAt": _now(),
                "requiredFiles": required, "files": {name: _fingerprint(folder / name) for name in required}})
            marker.unlink()
            return {"folder": str(folder.relative_to(self.path)), "verdict": result["verdict"],
                **{key: value for key, value in result.items() if key != "analysis"}, "window": window}
        finally:
            traces.close()

    def step(self, scope, generator, index, fresh_chip, channels, trigger, progress):
        if index != len(self.manifest["points"]) + 1 or index > len(self.plan):
            raise ValueError("Sweep index must be the next unsaved point")
        if fresh_chip != self.chip:
            raise ValueError("Chip settings changed during sweep")
        _same_source(_selected(generator.snapshot(), self.channel), self.expected_source)
        value = self.plan[index - 1]
        amplitude = value if self.settings["axis"] == "amplitude" else self.settings["fixedAmplitudeVpp"]
        frequency = value if self.settings["axis"] == "frequency" else self.settings["fixedFrequencyHz"]
        source = set_source(generator, self.channel, amplitude, frequency, self.expected_source, True)
        self.expected_source = _selected(source, self.channel)
        requested_amplitude, requested_frequency = amplitude, frequency
        amplitude, frequency = self.expected_source["amplitudeVpp"], self.expected_source["frequencyHz"]
        remaining = self.settings["settleSeconds"]
        while remaining > 0:
            tick = min(remaining, .5)
            time.sleep(tick)
            remaining -= tick
            progress(stage="settling", index=index, remainingSeconds=max(0, remaining))
        self.setup = {"type": "t06-setup", "channels": channels, "trigger": trigger,
            "enabledChannels": [1, 2, 3, 4],
            "timebaseSeconds": round_scope_timebase(self.settings["cycles"] / frequency / 10)}
        configured = scope.configure(self.setup, t06=True)
        if configured.get("mismatches") or configured["settings"].get("enabledChannels") != [1, 2, 3, 4]:
            raise ValueError("Scope sweep setting mismatch: " + " | ".join(configured.get("mismatches", [])))
        self.scope_readback = configured["settings"]
        _verify_output_ranges(self.scope_readback["channels"], self.settings)
        point_folder = self.path / f"第{index:03d}档_{value:.9g}{'Vpp' if self.settings['axis'] == 'amplitude' else 'Hz'}"
        point_folder.mkdir(exist_ok=False)
        records = []
        limit = self.settings["repeats"] + self.settings["failureConfirmations"] - 1
        for repeat in range(1, limit + 1):
            if repeat > self.settings["repeats"] and not any(r["verdict"] in FAILURE_VERDICTS for r in records):
                break
            _same_source(_selected(generator.snapshot(), self.channel), self.expected_source)
            progress(stage="acquiring", index=index, repeat=repeat)
            record = self.capture_record(scope, point_folder / f"第{repeat:02d}条", index,
                                         frequency, source, progress)
            records.append(record)
            write_json(point_folder / "point.json", {"index": index, "value": value, "records": records})
            if _point_verdict(records, self.settings) in FAILURE_VERDICTS:
                break
        _same_source(_selected(generator.snapshot(), self.channel), self.expected_source)
        verdict = _point_verdict(records, self.settings)
        reason = sorted({reason for record in records for reason in record["reasons"]})
        if verdict == "unresolved" and any(r["verdict"] in FAILURE_VERDICTS for r in records):
            reason.append("Repeated records disagree or did not confirm a pulse boundary")
        if verdict == "unresolved" and not reason:
            reason = ["Repeated records disagree or did not confirm a pulse boundary"]
        last = records[-1]
        point = {"index": index, "value": value, "frequencyHz": frequency, "amplitudeVpp": amplitude,
            "requestedFrequencyHz": requested_frequency, "requestedAmplitudeVpp": requested_amplitude,
            "differentialVpp": last["differentialVpp"], "upCount": last["upCount"],
            "downCount": last["downCount"], "verdict": verdict, "reasons": reason,
            "generatorReadback": source, "records": records, "savedAt": _now()}
        if verdict == "normal" and self.reference_density is None:
            self.reference_density = {direction: sum(record["density"][direction] for record in records) / len(records)
                                      for direction in ("up", "down")}
            self.manifest["referenceDensity"] = self.reference_density
        write_json(point_folder / "point.json", point)
        self.manifest["points"].append(point)
        self.save()
        return point

    def restore(self, generator, reconnect=None):
        initial = _selected(self.baseline, self.channel)
        candidate = generator
        for attempt in range(2 if reconnect is not None else 1):
            try:
                if attempt:
                    candidate = reconnect()
                restored = restore_source(candidate, self.channel, initial)
                self.manifest["restoredGenerator"] = restored
                self.manifest["generatorRestored"] = True
                self.manifest.pop("restorationError", None)
                break
            except Exception as error:
                self.manifest["restorationError"] = str(error) or type(error).__name__
                self.manifest["generatorRestored"] = False
            finally:
                if attempt and candidate is not generator:
                    candidate.close()
        self.save()

    def end(self, status, reason):
        self.manifest.update(status=status, endedAt=_now(), endReason=reason)
        self.save()
        if status == "complete":
            self.marker.unlink(missing_ok=True)
            try:
                archive = request_archive(self.path)
                if isinstance(archive, dict) and archive.get("state") in ("error", "suspended", "deferred"):
                    self.manifest["archiveRequestError"] = archive.get("error") or archive["state"]
            except Exception as error:
                self.manifest["archiveRequestError"] = str(error)
            if self.manifest.get("archiveRequestError"):
                self.save()


def serve_generator_sweep(client, bridge, scope_class, generator_class, build):
    run = scope = generator = None
    restored = False
    with ExitStack() as locks:
        def restore():
            run.restore(generator, reconnect=lambda: generator_class(generator_ip, generator_port))

        def reply(state, **extra):
            saved = {} if run is None else {"runName": run.run_name, "savedPath": str(run.path),
                "completed": len(run.manifest["points"]), "total": len(run.plan),
                "summary": run.manifest["summary"],
                "generatorRestored": run.manifest["generatorRestored"],
                "restorationError": run.manifest.get("restorationError"),
                "archiveRequestError": run.manifest.get("archiveRequestError")}
            client.send_json({"type": "generator-sweep", "state": state, **CAPABILITIES, **saved, **extra})
        try:
            client.connection.settimeout(60)
            command = receive(client)
            if command.get("type") != "start" or type(command.get("protocol")) is not int or command["protocol"] != 1:
                raise ValueError("Expected generator sweep protocol 1")
            settings = validate_settings(command.get("settings"))
            plan = build_plan(settings)
            channel = chip_channel(command.get("chipChannel"))
            chip = _chip(command.get("chip"), channel)
            if command.get("operatorConfirmation", {}).get("wiringConfirmed") is not True:
                raise ValueError("Confirm P/N/UP/DOWN wiring and the planned input range")
            scope_config = command.get("scope")
            scope_ip, scope_port = instrument_address(scope_config)
            channels, trigger = read_scope_options(scope_config)
            _verify_output_ranges(channels, settings)
            if trigger["levelVolts"] is None:
                raise ValueError("Set a scope trigger voltage")
            depth = scope_config.get("memoryDepth")
            if type(depth) is not int or depth not in (10000, 100000, 1000000):
                raise ValueError("Select 10000, 100000 or 1000000 scope memory points")
            generator_ip, generator_port = instrument_address(command.get("generator"))
            selected = command["generator"].get("selectedChannel")
            if type(selected) is not int or selected not in (1, 2):
                raise ValueError("Select generator channel 1 or 2")
            preflight_storage(bridge.runs_directory)
            for lock in (bridge.scope_control_lock, bridge.generator_control_lock, bridge.supply_control_lock):
                if not lock.acquire(timeout=1):
                    raise RuntimeError("Instruments busy; finish the current operation first")
                locks.callback(lock.release)
            generator = generator_class(generator_ip, generator_port)
            baseline = generator.snapshot()
            initial = _selected(baseline, selected)
            if initial.get("amplitudeUnit") != "VPP" or not str(initial.get("waveform", "")).startswith("RAMP"):
                raise ValueError("Set the selected generator channel to a symmetric triangle in Vpp units before starting")
            if not math.isclose(initial.get("symmetryPercent", 0), 50, abs_tol=1e-6):
                raise ValueError("Pulse boundary sweep requires a 50 percent symmetric triangle")
            run = GeneratorSweepRun(bridge.runs_directory, command, settings, plan, chip, baseline, build)
            scope = scope_class(scope_ip, scope_port)
            reply("ready", plan=plan)
            while not bridge.stopping.is_set():
                message = receive(client)
                action = message.get("type")
                if action in ("abort", "finish"):
                    boundary_stop = (run.manifest["points"] and settings["stopOnFailure"]
                                     and run.manifest["points"][-1]["verdict"] in FAILURE_VERDICTS)
                    if action == "finish" and len(run.manifest["points"]) != len(plan) and not boundary_stop:
                        raise ValueError("Sweep cannot finish before all points or a confirmed failure")
                    restore()
                    restored = True
                    status = "aborted" if action == "abort" else "complete"
                    if not run.manifest["generatorRestored"]:
                        status = "failed"
                    reason = message.get("reason") or ("confirmed-boundary" if boundary_stop else "range-complete")
                    run.end(status, reason)
                    if status == "failed":
                        reply("error", message="Sweep records saved but generator restoration failed", endReason=reason)
                    else:
                        reply("aborted" if action == "abort" else "complete", endReason=reason)
                    return
                if action != "step" or type(message.get("index")) is not int:
                    raise ValueError("Expected next sweep step, finish, or abort")
                if settings["stopOnFailure"] and run.manifest["points"] and run.manifest["points"][-1]["verdict"] in FAILURE_VERDICTS:
                    raise ValueError("A failure was confirmed; finish the sweep before another step")
                point = run.step(scope, generator, message["index"], _chip(message.get("chip"), channel),
                                 channels, trigger, lambda **progress: reply("progress", **progress))
                reply("point-saved", point=point, shouldStop=settings["stopOnFailure"] and point["verdict"] in FAILURE_VERDICTS)
            raise RuntimeError("Bridge stopping; partial sweep preserved")
        except Exception as error:
            detail = str(error) or type(error).__name__
            if run is not None:
                try:
                    if not restored:
                        restore()
                        restored = True
                    run.end("failed", detail)
                except Exception:
                    logging.exception("Could not persist sweep failure")
            try:
                reply("error", message=detail)
            except (OSError, ValueError):
                pass
        finally:
            if run is not None and not restored:
                try:
                    restore()
                except Exception:
                    logging.exception("Sweep restoration could not be persisted")
            if scope is not None:
                try:
                    scope.acquisition({"type": "stop"})
                except Exception:
                    logging.warning("Sweep scope STOP could not be confirmed")
            if generator is not None:
                try:
                    generator.close()
                except OSError:
                    pass
            try:
                client.close()
            except OSError:
                pass
