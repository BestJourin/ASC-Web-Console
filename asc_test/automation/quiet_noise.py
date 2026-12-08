"""Sampled-window acquisition; BLE chip preparation remains browser-owned.

A sequence of full RAW records is deliberately NOT described as a continuous
wall-clock observation. Dead time and unobserved gaps are retained in metadata.
"""
from __future__ import annotations

import base64
from array import array
from contextlib import ExitStack
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import socket
import time
from datetime import datetime, timezone, timedelta

from asc_test.analysis.quiet_noise_analysis import analyze_quiet_waveforms, aggregate_quiet_blocks
from asc_test.storage.run_storage import create_run_path, preflight_storage, request_archive
from asc_test.storage.save_policy import capture_save_policy
from asc_test.automation.t06_baseline import (PGA_GAINS, POWER_FIELDS, channel_signals, chip_channel,
                          chip_readback, instrument_address, read_scope_options,
                          round_scope_timebase, write_json, receive)
from asc_test.automation.threshold_encoding import THRESHOLD_ENCODING

PROTOCOL = 1
QUIET_TIMEZONE = timezone(timedelta(hours=8))
SESSION_TIMEOUT_SECONDS = 60
CAPABILITIES = {"quietNoiseSupported": True, "quietNoiseProtocol": PROTOCOL,
                "quietNoiseExplicitTimebaseSupported": True,
                "quietNoiseAutoMonitorSupported": True,
                "quietNoisePgaSweepSupported": True,
                "quietNoisePeriodicInputSupported": True,
                "quietNoiseVoutSupported": True,
                "quietNoiseWorkingSupported": True, "quietNoiseSmallSignalSupported": True,
                "continuousObservation": False, "unknownBetweenWindows": True}


def _number(value, name, low, high):
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"{name} must be finite in {low:g}..{high:g}")
    return float(value)


def validate_settings(value):
    if not isinstance(value, dict):
        raise ValueError("Missing quiet-noise settings")
    blocks = value.get("blocks")
    if type(blocks) is not int or not 1 <= blocks <= 200:
        raise ValueError("Quiet-noise blocks must be an integer from 1 to 200")
    mode = value.get("measurementMode", "events")
    if mode not in ("events", "vout", "working"):
        raise ValueError("Quiet-noise measurementMode must be events, vout or working")
    condition = value.get("inputCondition", "small-signal" if mode == "working" else "quiet")
    if condition not in ("quiet", "small-signal", "periodic-input"):
        raise ValueError("inputCondition must be quiet, periodic-input, or legacy small-signal")
    periodic = condition in ("small-signal", "periodic-input")
    if mode == "working" and not periodic:
        raise ValueError("Working reconstruction requires an externally supplied periodic input")
    condition_settings = {}
    if "inputCondition" in value or periodic:
        condition_settings["inputCondition"] = condition
    if periodic:
        condition_settings["inputFrequencyHz"] = _number(
            value.get("inputFrequencyHz"), "Declared input frequency Hz", 1, 1_000_000)
        if "inputAmplitudeVpp" in value:
            condition_settings["inputAmplitudeVpp"] = _number(
                value["inputAmplitudeVpp"], "Operator-declared generator amplitude Vpp", .000001, 20)
    window_seconds = _number(value.get("windowSeconds"), "Window seconds", 1e-5,
                             1.0 if periodic else .01)
    if mode == "vout":
        sample_pd = value.get("voutSamplePd", 1)
        if type(sample_pd) is not int or sample_pd not in (0, 1):
            raise ValueError("VOUT voutSamplePd must be integer 0 or 1")
        return {"blocks": blocks, "windowSeconds": window_seconds,
                "measurementMode": mode, "voutSamplePd": sample_pd, **condition_settings}
    points = value.get("minimumPointsPerPulse", 8)
    if type(points) is not int or not 2 <= points <= 100:
        raise ValueError("minimumPointsPerPulse must be an integer from 2 to 100")
    result = {"blocks": blocks,
              "windowSeconds": window_seconds,
              "eventHighVolts": _number(value.get("eventHighVolts", 2.5), "Event high level", -1000, 1000),
              "eventLowVolts": _number(value.get("eventLowVolts", 1.0), "Event low level", -1000, 1000),
              "minimumPulseWidthSeconds": _number(value.get("minimumPulseWidthSeconds", 100e-9),
                                                   "Minimum pulse width seconds", 1e-9, 1e-3),
              "minimumPointsPerPulse": points, "measurementMode": mode, **condition_settings}
    if result["eventLowVolts"] >= result["eventHighVolts"]:
        raise ValueError("Event low level must be below the high level")
    if mode == "working":
        source = value.get("stepSource", "nominal")
        if source not in ("nominal", "preset"):
            raise ValueError("Working stepSource must be nominal or preset")
        result["stepSource"] = source
        if source == "preset":
            for key in ("upStepMillivolts", "downStepMillivolts"):
                result[key] = _number(value.get(key), key, .000001, 1_000_000)
    return result


def _input_condition(settings):
    return settings.get("inputCondition", "small-signal" if settings.get("measurementMode") == "working" else "quiet")


def _periodic_input(settings):
    return _input_condition(settings) in ("small-signal", "periodic-input")


def _requested_timebase(config, settings):
    """Use operator scope settings verbatim; retain old window-only clients."""
    if "timebaseSeconds" not in config:
        return round_scope_timebase(settings["windowSeconds"] / 10), "legacy-window-derived"
    scale = _number(config["timebaseSeconds"], "Scope timebase seconds/div",
                    1e-6, .1 if _periodic_input(settings) else .001)
    if not math.isclose(settings["windowSeconds"], scale * 10, rel_tol=1e-9, abs_tol=1e-15):
        raise ValueError("Capture window must equal ten divisions of the explicit scope timebase")
    return scale, "operator-scope-settings"


def _verify_timebase_readback(settings, requested):
    actual = settings.get("timebaseSeconds")
    if (type(actual) not in (int, float) or not math.isfinite(actual) or actual <= 0
            or not math.isclose(actual, requested, rel_tol=1e-6, abs_tol=1e-15)):
        raise ValueError(f"Scope timebase readback differs from requested {requested:.12g} s/div: {actual!r}")


def _input_stimulus(settings):
    return {"condition": _input_condition(settings), "frequencyHz": settings.get("inputFrequencyHz"),
            "generatorAmplitudeVpp": settings.get("inputAmplitudeVpp"),
            "source": "operator-declared-not-independent-measurement",
            "generatorModified": False, "actualChipInputSource": "simultaneously saved P/N RAW"}


def _vdiff_preview(values, sample_interval_seconds, first_sample_time_seconds):
    """Select real extrema in time order for plotting; never alter RAW or statistics."""
    count = len(values)
    if count <= 240:
        indices = range(count)
    else:
        selected = {0, count - 1}
        for bucket in range(119):
            start, end = bucket * count // 119, (bucket + 1) * count // 119
            span = range(start, end)
            selected.add(min(span, key=values.__getitem__))
            selected.add(max(span, key=values.__getitem__))
        indices = sorted(selected)
    return {"points": [{"timeSeconds": first_sample_time_seconds + index * sample_interval_seconds,
                         "volts": values[index]} for index in indices],
            "source": "real-RAW-minmax-decimation", "maxPoints": 240,
            "rawSampleCount": count, "statisticsUseFullRaw": True,
            "timeBasis": "saved RAW first timestamp and sample interval; no phase alignment"}


def _decoder_settings(chip, settings):
    if settings.get("measurementMode") != "working":
        return None
    nominal = ((chip["ch1Ctrl"] >> 8) & 255) * 8 / PGA_GAINS[(chip["ch1Ctrl"] >> 2) & 15]
    source = settings["stepSource"]
    if source == "nominal" and nominal <= 0:
        raise ValueError("Working nominal reconstruction needs a nonzero threshold code; use events or VOUT to retain RAW at code 00")
    return {"stepSource": source,
            "upStepMillivolts": nominal if source == "nominal" else settings["upStepMillivolts"],
            "downStepMillivolts": nominal if source == "nominal" else settings["downStepMillivolts"],
            "frozenBeforeAcquisition": True,
            "initialization": "Reference-assisted first-event anchor once per RAW block; no cycle reset or per-record step fit",
            "inputReference": "Simultaneously acquired AINP minus AINN; includes source/probe/scope error"}


def _chip(value, channel, settings=None):
    if (settings or {}).get("measurementMode") == "vout":
        if not isinstance(value, dict):
            raise ValueError("Missing chip register readback")
        if "chipChannel" in value and chip_channel(value["chipChannel"]) != channel:
            raise ValueError("Chip readback belongs to a different ASC channel")
        result = {key: value.get(key) for key in ("ch1Ctrl", "glbCtrl0", "glbCtrl1", "pwCtrl")}
        if any(type(item) is not int or not 0 <= item <= 0xffff for item in result.values()):
            raise ValueError("Invalid VOUT channel/global/power register readback")
        if not result["ch1Ctrl"] & 1:
            raise ValueError(f"VOUT requires chip CH{channel} enabled")
        if (result["glbCtrl0"] >> 13) & 7 != 4 + channel:
            raise ValueError(f"VOUT TOUT_SEL must select chip CH{channel} ({4 + channel:03b})")
        if (result["glbCtrl1"] >> 11) & 1 != settings["voutSamplePd"]:
            raise ValueError("VOUT T_SAMP_PD readback differs from selected monitor state")
        if result["glbCtrl1"] & 0xB200:
            raise ValueError("VOUT requires TEMP_SENSOR_OUT, VBIAS_SEL, DIFF_SAMP_EN and SAMPAMP_OFFSET_EN all 0")
    else:
        result = chip_readback(value, require_power=True, channel=channel)
        if (settings or {}).get("measurementMode") == "working" and result["glbCtrl1"] & 0xB200:
            raise ValueError("Working reconstruction requires normal operation with temperature output and calibration/bypass paths off; restore normal sampling 0 and read back first")
    return {**result, "chipChannel": channel}


def _monitor_preparation(value, chip, settings):
    """Validate browser BLE proof without issuing any chip/instrument command."""
    if (settings.get("measurementMode") != "vout" or settings.get("voutSamplePd") != 1
            or not isinstance(value, dict) or value.get("status") != "verified"
            or value.get("autoConfigured") is not True
            or value.get("restorePolicy") != "keep-monitor-enabled"):
        raise ValueError("Automatic monitor preparation requires verified VOUT T_SAMP_PD=1 and keep-monitor-enabled policy")
    channel = chip["chipChannel"]
    initial = value.get("initialChip")
    if not isinstance(initial, dict):
        raise ValueError("Missing chip readback before monitor preparation")
    if "chipChannel" in initial and chip_channel(initial["chipChannel"]) != channel:
        raise ValueError("Initial monitor readback belongs to another ASC channel")
    original = {key: initial.get(key) for key in ("ch1Ctrl", "glbCtrl0", "glbCtrl1", "pwCtrl")}
    if any(type(item) is not int or not 0 <= item <= 0xffff for item in original.values()):
        raise ValueError("Invalid initial monitor register readback")
    original["chipChannel"] = channel
    prepared = _chip(value.get("preparedChip"), channel, settings)
    expected = {**original, "glbCtrl0": (original["glbCtrl0"] & ~0xe000) | ((4 + channel) << 13),
                "glbCtrl1": (original["glbCtrl1"] & ~0xba00) | 0x0800}
    if prepared != chip or prepared != expected:
        raise ValueError("Monitor preparation readback changed an unplanned register or differs from acquisition baseline")
    return {"status": "verified", "autoConfigured": True, "initialChip": original,
            "preparedChip": prepared, "restorePolicy": "keep-monitor-enabled",
            "verificationSource": "browser BLE register readback",
            "registerMasks": {"glbCtrl0": 0xe000, "glbCtrl1": 0xba00},
            "targetToutSelect": 4 + channel, "targetSamplePd": 1}


def _monitor_metadata(command):
    proof = command.get("monitorPreparation")
    if proof is None:
        return {}
    return {"monitorPreparation": proof, "monitorConfiguredBeforeCapture": True,
            "chipWriteAttempted": True,
            "chipModified": proof["initialChip"] != proof["preparedChip"],
            "chipModificationMeaning": "Monitor setup was written and read back by browser BLE before capture; capture backend sends no chip writes",
            "captureBackendWritesChip": False}


def _scope_signals(channel, settings):
    if settings.get("measurementMode") == "vout":
        return {1: f"AIN{channel}P", 2: f"AIN{channel}N", 3: "VOUT/VDIFF"}
    return channel_signals(channel)


def _read_scope_options(config, settings):
    if settings.get("measurementMode") != "vout":
        return read_scope_options(config)
    channels = config.get("channels")
    if not isinstance(channels, list) or len(channels) != 3:
        raise ValueError("VOUT requires exactly scope CH1=P, CH2=N and CH3=VOUT")
    # Reuse strict numeric/ratio/ordering validation without changing T06.
    verified, trigger = read_scope_options({**config, "channels": [*channels,
        {"channel": 4, "scaleVolts": 1, "offsetVolts": 0, "probeRatio": 10}]})
    if trigger["sourceChannel"] not in (1, 2, 3):
        raise ValueError("VOUT trigger source must be an acquired scope channel")
    return verified[:3], trigger


def _derived_settings(chip):
    gain = (chip["ch1Ctrl"] >> 2) & 15
    return {"gainCode": gain, "nominalGain": PGA_GAINS[gain],
            "vrhMode": (chip["glbCtrl0"] >> 11) & 3,
            "powerLevels": {key: (chip["pwCtrl"] >> shift) & 7 for key, shift in POWER_FIELDS.items()}}


def _now():
    return datetime.now(QUIET_TIMEZONE).isoformat()


def _normal_capture_type(value):
    return str(value).strip().upper() in ("NORM", "NORMAL")


def _analysis_options(settings):
    if settings.get("measurementMode") == "vout":
        return {"measurement_mode": "vout", "vout_sample_pd": settings["voutSamplePd"]}
    return {"event_high_volts": settings["eventHighVolts"],
            "event_low_volts": settings["eventLowVolts"],
            "minimum_pulse_width_seconds": settings["minimumPulseWidthSeconds"],
            "minimum_points_per_pulse": settings["minimumPointsPerPulse"]}


def _interpretation(settings):
    mode, condition = settings.get("measurementMode", "events"), _input_condition(settings)
    if mode == "working":
        return ("Working event reconstruction error and between-cycle repeatability against simultaneous P-N; "
                "includes deterministic decoder/threshold errors, source and scope contributions; not pure random chip noise or SNR")
    if condition == "periodic-input":
        return ("VDIFF operating waveforms under a user-supplied periodic input; compare repeated records and matched-gain PGA modes. "
                "Mean, Vpp and AC RMS describe the saved waveform, including intended signal and monitor dynamics; no intrinsic-noise ranking is inferred")
    if condition == "small-signal":
        return ("Small-signal input is retained to maintain the actual operating common mode. AC RMS includes the intentional input waveform and fluctuations; "
                + ("VOUT includes normal residual/monitor dynamics, not isolated random noise" if mode == "vout"
                   else "UP/DOWN counts include input responses and are not quiet-input false-trigger counts"))
    return ("Observed VOUT monitor-path AC RMS; includes source, monitor path, probe and scope, not intrinsic/input-referred ASC noise or SNR"
            if mode == "vout" else "Observed input-chain AC RMS and sampled-window background events; not intrinsic ASC noise/SNR")


def _annotate_input(analysis, settings, decoder=None):
    """Keep excitation, measured operating point, and claimed quantity together."""
    condition = _input_condition(settings)
    analysis["inputCondition"] = condition
    analysis["inputFrequencyHz"] = settings.get("inputFrequencyHz")
    analysis["inputStimulus"] = _input_stimulus(settings)
    analysis["measurementInterpretation"] = _interpretation(settings)
    analysis["inputObservation"] = {
        "commonModeMeanVolts": analysis["signals"]["commonMode"]["meanVolts"],
        "differentialMeanVolts": analysis["signals"]["differential"]["meanVolts"],
        "differentialAcRmsVolts": analysis["signals"]["differential"]["acRmsVolts"],
        "differentialVppVolts": analysis["signals"]["differential"]["rawVppVolts"],
        "source": "Actual saved P/N RAW samples, not generator settings",
        "inputWaveformRemoved": False, "safeInputRangeVerified": False}
    if decoder is not None:
        analysis["decoder"] = dict(decoder)
    if _periodic_input(settings):
        diagnostics = analysis.setdefault("diagnostics", {})
        diagnostics["inputRmsMeaning"] = ("Observed AC RMS includes the externally supplied periodic waveform; it describes total waveform variation"
            if condition == "periodic-input" else "Observed AC RMS includes the deliberate small input waveform; it is not random input noise")
        diagnostics["quietInputVerified"] = False
        if settings.get("measurementMode") == "vout":
            diagnostics["voutRmsMeaning"] = "Observed VOUT AC RMS includes deliberate input and monitor dynamics; not isolated random noise"
        else:
            diagnostics["rateMeaning"] = "Observed output event counts include deliberate input responses; not quiet-input false-trigger rates"
    return analysis


def _aggregate_vout_repeatability(blocks, frequency):
    """Pool only independently estimated within-block periodic residual powers."""
    rows = [block["voutRepeatability"] for block in blocks]
    available = [row for row in rows if row["status"] == "available"]
    count = sum(row["contributingSamples"] for row in available)
    squares = math.fsum(row["withinPhaseSquaredErrorVolts2"] for row in available)
    normal = all(block.get("scopeModeNormal") is True for block in blocks)
    return {"status": "available" if available else "unavailable",
            "reason": None if available else "No individual RAW block contains at least three complete, sufficiently resolved declared input periods; transfer gaps are not joined",
            "frequencyHz": frequency, "phaseBins": rows[0]["phaseBins"],
            "completeCycles": sum(row["completeCycles"] for row in available),
            "observedCompleteCycles": sum(row["completeCycles"] for row in rows),
            "contributingSamples": count, "withinPhaseSquaredErrorVolts2": squares,
            "withinPhaseRmsVolts": math.sqrt(squares / count) if count else None,
            "availableBlocks": len(available), "unavailableBlocks": len(rows) - len(available),
            "scopeModeNormal": normal, "measurementQualified": normal and bool(available),
            "quantity": "VOUT周期重复性/含源和仪器", "pureNoiseCalculated": False,
            "averagePeriodicWaveformRemoved": True,
            "periodBasis": "operator-declared-frequency", "periodicInputVerified": False,
            "crossBlockPhaseMeansJoined": False, "derivedNearestRawSamples": True,
            "warning": ("Within-phase VOUT scatter after subtracting each block's fixed-period mean; "
                        "includes input/source, monitor, timing, drift and scope contributions, not intrinsic chip noise. "
                        "Periods use the declared input frequency; no per-cycle fitting or cross-block alignment.")}


class RawQuietBlock:
    """Write unmodified streamed CSVs and verify every selected real time grid."""
    def __init__(self, path, channels=(1, 2, 3, 4)):
        self.path = Path(path)
        self.expected_channels = tuple(channels)
        if self.expected_channels not in ((1, 2, 3), (1, 2, 3, 4)):
            raise ValueError("Unsupported quiet RAW channel mapping")
        self.writer = None
        self.current_channel = None
        self.capture = None
        self.channels = {}
        self.values = {i: array("d") for i in self.expected_channels}
        self.times = array("d")
        self.counts = {i: 0 for i in self.expected_channels}

    def close(self):
        if self.writer is not None:
            try:
                self.writer.flush()
                os.fsync(self.writer.fileno())
            finally:
                self.writer.close()
                self.writer = None

    def emit(self, event):
        state = event.get("state")
        if state == "capture-start":
            if self.capture is not None:
                raise ValueError("Duplicate quiet capture header")
            capture = event["capture"]
            if capture.get("enabledChannels") != list(self.expected_channels):
                raise ValueError("Quiet-input capture enabled channels differ from the selected signal mapping")
            self.capture = dict(capture)
        elif state == "capture-channel":
            self.close()
            channel = event["channel"]
            number = channel.get("channel")
            if number not in self.values or number in self.channels:
                raise ValueError("Duplicate or invalid quiet-input scope channel")
            if number != len(self.channels) + 1:
                raise ValueError("Quiet-input scope channels must stream in declared order")
            n = channel.get("points")
            dt = channel.get("xIncrement")
            if type(n) is not int or not 2 <= n <= 1_000_000:
                raise ValueError("Quiet-input RAW point count must be 2..1000000")
            _number(dt, "RAW sample interval", 1e-15, 1)
            if self.channels:
                first = self.channels[1]
                if (n != first["points"] or not math.isclose(dt, first["xIncrement"], rel_tol=1e-10, abs_tol=1e-18)
                        or channel.get("xOrigin") != first.get("xOrigin")
                        or channel.get("xReference") != first.get("xReference")):
                    raise ValueError("Quiet-input RAW time grids differ")
            self.channels[number] = channel
            self.current_channel = number
            self.writer = (self.path / f"CH{number}.csv").open("x", encoding="ascii", newline="")
            self.writer.write("time_s,voltage_V\r\n")
        elif state == "capture-chunk":
            number = event.get("channel")
            if number != self.current_channel or self.writer is None:
                raise ValueError("Quiet-input chunk belongs to another channel")
            start = event.get("start")
            if type(start) is not int or start != self.counts[number] + 1:
                raise ValueError("Non-contiguous quiet-input RAW data")
            lines = event.get("csv", "").splitlines()
            if type(event.get("points")) is not int or len(lines) != event["points"] or not lines:
                raise ValueError("Quiet-input chunk line count differs from RAW point count")
            dt = self.channels[number]["xIncrement"]
            offset = self.counts[number]
            for i, line in enumerate(lines):
                parts = line.split(",")
                if len(parts) != 2:
                    raise ValueError("Invalid quiet-input RAW CSV row")
                t, v = map(float, parts)
                if not math.isfinite(t) or not math.isfinite(v):
                    raise ValueError("Nonfinite quiet-input RAW voltage or time")
                index = offset + i
                if number == 1:
                    if self.times and not math.isclose(t - self.times[-1], dt, rel_tol=1e-7, abs_tol=1e-17):
                        raise ValueError("Quiet-input RAW timestamps are not evenly increasing")
                    self.times.append(t)
                elif index >= len(self.times) or not math.isclose(t, self.times[index], rel_tol=1e-12, abs_tol=max(1e-17, dt * 1e-8)):
                    raise ValueError("Quiet-input channel timestamps differ")
                self.values[number].append(v)
            self.writer.write(event["csv"])
            self.counts[number] += len(lines)
            if self.counts[number] > self.channels[number]["points"]:
                raise ValueError("Quiet-input RAW contains more points than declared")

    def finish(self, capture):
        self.close()
        if self.capture is None or set(self.channels) != set(self.expected_channels):
            raise ValueError("Quiet-input export lacks a complete channel header")
        n = self.channels[1]["points"]
        if any(self.counts[ch] != n for ch in self.expected_channels):
            raise ValueError("Quiet-input export ended before all RAW points were saved")
        if capture.get("enabledChannels") != list(self.expected_channels) or capture.get("memoryDepth") != n:
            raise ValueError("Quiet-input capture memory changed during RAW export")
        dt = self.channels[1]["xIncrement"]
        if not math.isclose(capture.get("sampleRate", 0), 1 / dt, rel_tol=1e-6):
            raise ValueError("Quiet-input sample-rate and RAW interval differ")
        return {"pointsPerChannel": n, "sampleIntervalSeconds": dt,
                "recordDurationSeconds": n * dt, "observationDurationSeconds": (n - 1) * dt,
                "firstSampleTimeSeconds": self.times[0], "lastSampleTimeSeconds": self.times[-1],
                "interpolation": False, "continuousObservation": False,
                "scopeMemoryDepth": capture["memoryDepth"], "sampleRateSaPerSecond": 1 / dt}


def _fingerprint(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while block := source.read(1024 * 1024):
            digest.update(block)
    return {"bytes": path.stat().st_size, "sha256": digest.hexdigest()}


class QuietNoiseRun:
    def __init__(self, root, command, chip, noise_settings, bridge_build, *, path=None, batch_context=None):
        now = datetime.now(QUIET_TIMEZONE)
        mode = noise_settings.get("measurementMode", "events")
        condition = _input_condition(noise_settings)
        test_label = ("vdiff_working_waveform" if mode == "vout" and condition == "periodic-input" else
                      "working_signal" if mode == "working" else "small_signal" if condition == "small-signal" else "quiet_noise")
        self.run_name = now.strftime("%Y%m%d_%H%M%S_%f") + f"_{test_label}_CH{chip['chipChannel']}" + ("_VOUT" if mode == "vout" else "")
        self.settings = noise_settings
        self.decoder = _decoder_settings(chip, noise_settings)
        code = (chip["ch1Ctrl"] >> 8) & 255
        self.manifest = {"version": 1, "testItem": "quiet_noise", "protocol": PROTOCOL,
                         "runName": self.run_name, "status": "running", "startedAt": now.isoformat(),
                         "chipChannel": chip["chipChannel"], "chip": chip,
                         "measurementMode": mode,
                         "inputCondition": condition, "inputFrequencyHz": noise_settings.get("inputFrequencyHz"),
                         "inputStimulus": _input_stimulus(noise_settings),
                         "measurementInterpretation": _interpretation(noise_settings), "decoder": self.decoder,
                         "scopeChannels": _scope_signals(chip["chipChannel"], noise_settings),
                         "settings": _derived_settings(chip), "noiseSettings": noise_settings,
                         "firstCode": code, "lastCode": code,
                         "thresholdEncoding": THRESHOLD_ENCODING,
                         "nominalThresholdMillivolts": code * 8,
                         "nominalInputThresholdMillivolts": code * 8 / PGA_GAINS[(chip["ch1Ctrl"] >> 2) & 15],
                         "requestedScope": command["scope"], "operatorConfirmation": command["operatorConfirmation"],
                         "webBuild": str(command.get("webBuild", ""))[:100], "bridgeBuild": bridge_build,
                         "captureSavePolicy": capture_save_policy(root), "captures": [], "summary": None,
                         "continuousObservation": False, "unknownBetweenWindows": True,
                         "inputNoiseBasis": "VP-VN and (VP+VN)/2 observed through source/probes/scope; not intrinsic chip noise",
                         "unmeasuredScopeSettings": ["input coupling", "bandwidth limit", "vertical ADC quantization and instrument noise floor"],
                         "generatorModified": False, "chipModified": False, "supplyModified": False}
        if mode == "vout":
            self.manifest["voutMonitor"] = {"samplePd": noise_settings["voutSamplePd"],
                "monitorMode": "continuous" if noise_settings["voutSamplePd"] else "normal-residual",
                "expectedToutSelect": 4 + chip["chipChannel"], "temperatureAndCalibrationPathsDisabled": True,
                "noiseBasis": "VOUT monitor-path noise includes source, monitor path, probe and scope; not intrinsic or input-referred ASC noise"}
        if batch_context is not None:
            self.manifest["pgaSweepContext"] = batch_context
        self.manifest.update(_monitor_metadata(command))
        if path is None:
            self.path = create_run_path(root, self.run_name, self.manifest)
        else:
            self.path = Path(path)
            self.path.mkdir(exist_ok=False)
        self.marker = self.path / "INCOMPLETE.txt"
        self.marker.write_text("Quiet-input automation is incomplete; see run.json.\n", encoding="utf-8")
        self.analyses = []
        self.save()

    def save(self):
        write_json(self.path / "run.json", self.manifest)
        write_json(self.path / "summary.json", {"runName": self.run_name, "status": self.manifest["status"],
                    "measurementMode": self.manifest["measurementMode"],
                    "inputCondition": self.manifest["inputCondition"], "inputFrequencyHz": self.manifest["inputFrequencyHz"],
                    "inputStimulus": self.manifest["inputStimulus"],
                    **({"monitorPreparation": self.manifest["monitorPreparation"],
                        "monitorConfiguredBeforeCapture": True} if "monitorPreparation" in self.manifest else {}),
                    "decoder": self.decoder, "measurementInterpretation": self.manifest["measurementInterpretation"],
                    "completedBlocks": len(self.manifest["captures"]), "requestedBlocks": self.settings["blocks"],
                    "continuousObservation": False, "unknownBetweenWindows": True,
                    "summary": self.manifest.get("summary")})

    def summary(self):
        if not self.analyses:
            return None
        if self.settings.get("measurementMode") == "working":
            from asc_test.analysis.working_signal_analysis import aggregate_working_blocks
            result = aggregate_working_blocks(self.analyses)
            result["scopeModeNormal"] = all(block.get("scopeModeNormal") is True for block in self.analyses)
            result["working"]["scopeModeNormal"] = result["scopeModeNormal"]
            result["working"]["measurementQualified"] = (result["scopeModeNormal"]
                and result["working"]["status"] == "available"
                and result["resolution"].get("sampleSpacingAdequate", False)
                and result["resolution"].get("rateReliable", False))
            if not result["scopeModeNormal"]:
                result["working"].setdefault("warnings", []).append("Non-Normal scope records are included; not a qualified Normal-acquisition working measurement")
        else:
            result = aggregate_quiet_blocks(self.analyses)
            if self.settings.get("measurementMode") == "vout" and _periodic_input(self.settings):
                result["voutRepeatability"] = _aggregate_vout_repeatability(self.analyses, self.settings["inputFrequencyHz"])
        return _annotate_input(result, self.settings, self.decoder)

    def capture(self, scope, index, chip, progress):
        if index != len(self.manifest["captures"]) + 1 or index > self.settings["blocks"]:
            raise ValueError("Quiet-input block index must be the next unsaved block")
        if chip != self.manifest["chip"]:
            raise ValueError("Chip configuration changed; prior RAW retained, new block not acquired")
        condition = _input_condition(self.settings)
        label = ("外部周期输入" if condition == "periodic-input" else "工作输入" if self.settings.get("measurementMode") == "working"
                 else "小信号输入" if condition == "small-signal" else "静态输入")
        folder = self.path / f"第{index:03d}块_{label}"
        folder.mkdir(exist_ok=False)
        marker = folder / "INCOMPLETE.txt"
        marker.write_text("Quiet-input RAW block not committed.\n", encoding="utf-8")
        expected_channels = list(self.manifest["scopeChannels"])
        traces = RawQuietBlock(folder, expected_channels)
        try:
            verification = scope.configure(self.manifest["scopeSetup"], t06=True, verify_only=True)
            if verification.get("mismatches") or verification.get("settings", {}).get("enabledChannels") != expected_channels:
                raise ValueError("Quiet-input scope settings changed before capture: " + " | ".join(verification.get("mismatches", [])))
            _verify_timebase_readback(verification.get("settings", {}), self.manifest["scopeSetup"]["timebaseSeconds"])
            progress("acquiring", index=index)
            started = scope.acquisition({"type": "acquisition-read"}, auto_run=True,
                                        depth_candidates=(self.manifest["requestedScope"]["memoryDepth"],))["acquisition"]
            if started.get("triggerStatus") == "STOP":
                raise RuntimeError("Scope did not start a fresh quiet-input acquisition")
            timebase = self.manifest["scopeReadback"]["timebaseSeconds"]
            # Fill more than one displayed record after explicit AUTO/RUN. This
            # wait is settling time, never counted as a measured observation.
            actual_rate = _number(started.get("sampleRate"), "Acquisition sample rate", 1, 1e12)
            actual_depth = started.get("memoryDepth") or self.manifest["requestedScope"]["memoryDepth"]
            fill_seconds = max(.05, 25 * timebase, 2 * actual_depth / actual_rate)
            if fill_seconds > 5:
                raise ValueError("Scope record is unexpectedly long; no quiet exposure claimed")
            time.sleep(fill_seconds)
            paused = scope.acquisition({"type": "stop"})["acquisition"]
            if paused.get("triggerStatusBefore") == "STOP" or paused.get("triggerStatus") != "STOP":
                raise RuntimeError("Cannot prove a fresh quiet-input record was paused from RUN")
            last_progress = 0.0
            def emit(event):
                nonlocal last_progress
                traces.emit(event)
                now = time.monotonic()
                if event.get("state") == "capture-chunk" and now - last_progress > .4:
                    last_progress = now
                    progress("exporting", index=index, channel=event["channel"],
                             pointsReceived=traces.counts[event["channel"]],
                             totalPoints=traces.channels[event["channel"]]["points"])
            capture = scope.capture_stopped(emit=emit, include_screenshot=True,
                                           require_already_stopped=True, screenshot_attempts=2,
                                           screenshot_timeout_s=1.5, adaptive_chunks=True)
            window = traces.finish(capture)
            if not math.isclose(capture.get("timebaseSeconds", 0), timebase, rel_tol=1e-6, abs_tol=1e-15):
                raise ValueError("Quiet-input timebase changed during acquisition/export; RAW kept incomplete")
            # Keep every real RAW sample, even when actual rate/duration differs.
            if self.settings.get("measurementMode") == "working":
                from asc_test.analysis.working_signal_analysis import analyze_working_waveforms
                analysis = analyze_working_waveforms(traces.values, window["sampleIntervalSeconds"],
                    input_frequency_hz=self.settings["inputFrequencyHz"],
                    up_step_volts=self.decoder["upStepMillivolts"] / 1000,
                    down_step_volts=self.decoder["downStepMillivolts"] / 1000,
                    step_source=self.decoder["stepSource"], **_analysis_options(self.settings))
            else:
                analysis = analyze_quiet_waveforms(traces.values, window["sampleIntervalSeconds"],
                                                   **_analysis_options(self.settings))
                if self.settings.get("measurementMode") == "vout" and _periodic_input(self.settings):
                    from asc_test.analysis.working_signal_analysis import analyze_periodic_repeatability
                    analysis["voutRepeatability"] = analyze_periodic_repeatability(
                        traces.values[3], window["sampleIntervalSeconds"], self.settings["inputFrequencyHz"])
                if self.settings.get("measurementMode") == "vout":
                    analysis["vdiffPreview"] = _vdiff_preview(traces.values[3], window["sampleIntervalSeconds"],
                                                               window["firstSampleTimeSeconds"])
            capture = dict(capture)
            encoded_image = capture.pop("screenshotJpeg", None) or traces.capture.get("screenshotJpeg")
            screenshot = "missing"
            if encoded_image is not None:
                image = base64.b64decode(encoded_image, validate=True)
                if not image.startswith(b"\xff\xd8\xff"):
                    raise ValueError("Invalid quiet-input screenshot JPEG")
                with (folder / "scope.jpg").open("xb") as output:
                    output.write(image); output.flush(); os.fsync(output.fileno())
                screenshot = "saved"
            analysis["acquisitionType"] = capture.get("acquisitionType")
            analysis["scopeModeNormal"] = _normal_capture_type(capture.get("acquisitionType"))
            if "voutRepeatability" in analysis:
                analysis["voutRepeatability"]["scopeModeNormal"] = analysis["scopeModeNormal"]
                analysis["voutRepeatability"]["measurementQualified"] = (analysis["scopeModeNormal"]
                    and analysis["voutRepeatability"]["status"] == "available")
            analysis["windowRequest"] = {"requestedSeconds": self.settings["windowSeconds"],
                "actualRecordSeconds": window["recordDurationSeconds"],
                "actualObservationSeconds": window["observationDurationSeconds"],
                "requestedDurationMet": window["recordDurationSeconds"] >= self.settings["windowSeconds"] * (1 - 1e-6),
                "usedRequestedDurationAsExposure": False}
            if condition == "periodic-input":
                analysis["triggerLevelSetting"] = {"levelVolts": self.manifest["operatorConfirmation"]["triggerLevelVolts"],
                    "meaning": "scope trigger setting only; not an input common-mode target"}
            else:
                analysis["commonModeExpectation"] = {"operatorDeclaredVolts": self.manifest["operatorConfirmation"]["expectedCommonModeVolts"],
                    "voltageSource": "operator-declared-not-verified", "safeInputRangeVerified": False}
            if not analysis["scopeModeNormal"]:
                analysis["acquisitionModeWarning"] = "Non-normal scope mode changes raw noise/pulse statistics; RAW retained, not a Normal acquisition noise measurement"
                if self.settings.get("measurementMode") != "vout":
                    analysis.setdefault("resolution", {})["rateReliable"] = False
                    for direction in ("up", "down"):
                        analysis[direction]["ratePerSecond"] = None
                        analysis[direction]["rateReliable"] = False
            if self.settings.get("measurementMode") == "working":
                analysis["working"]["scopeModeNormal"] = analysis["scopeModeNormal"]
                analysis["working"]["measurementQualified"] = (analysis["scopeModeNormal"]
                    and analysis["working"]["status"] == "available"
                    and analysis["resolution"].get("sampleSpacingAdequate", False)
                    and analysis["resolution"].get("rateReliable", False))
                if not analysis["scopeModeNormal"]:
                    analysis["working"].setdefault("warnings", []).append(analysis["acquisitionModeWarning"])
            _annotate_input(analysis, self.settings, self.decoder)
            write_json(folder / "analysis.json", analysis)
            required = [f"CH{ch}.csv" for ch in expected_channels] + ["analysis.json"]
            if screenshot == "saved":
                required.append("scope.jpg")
            missing_required_image = screenshot != "saved" and self.manifest["captureSavePolicy"].get("requireScreenshot")
            fingerprints = {name: _fingerprint(folder / name) for name in required}
            if missing_required_image:
                required.append("scope.jpg")
            capture_record = {"complete": not missing_required_image, "index": index, "folder": folder.name,
                              "chip": chip, "chipChannel": chip["chipChannel"],
                              "measurementMode": self.manifest["measurementMode"], "scopeChannels": self.manifest["scopeChannels"],
                              "inputCondition": condition, "inputFrequencyHz": self.settings.get("inputFrequencyHz"),
                              "inputStimulus": _input_stimulus(self.settings),
                              **({"monitorPreparation": self.manifest["monitorPreparation"],
                                  "monitorConfiguredBeforeCapture": True} if "monitorPreparation" in self.manifest else {}),
                              "decoder": self.decoder, "measurementInterpretation": self.manifest["measurementInterpretation"],
                              "window": window, "scope": capture, "screenshotStatus": screenshot,
                              "analysisFile": "analysis.json", "requiredFiles": required,
                              "files": fingerprints,
                              "captureCommitVersion": 1, "scopeSettingsReadback": self.manifest["scopeReadback"],
                              "couplingAndBandwidth": "not independently queried; do not compare unexplained scope front-end settings",
                              "capturedAt": _now()}
            write_json(folder / "capture.json", capture_record)
            if missing_required_image:
                raise ValueError("Required quiet-input screenshot missing; RAW retained, block incomplete")
            marker.unlink()
            self.analyses.append(analysis)
            entry = {"index": index, "folder": folder.name, "analysisFile": "analysis.json",
                     "window": window, "analysis": analysis}
            self.manifest["captures"].append({k: v for k, v in entry.items() if k != "analysis"})
            self.manifest["summary"] = self.summary()
            self.save()
            return entry
        finally:
            traces.close()

    def end(self, status, message=None, *, queue_archive=True):
        if status == "complete" and len(self.manifest["captures"]) != self.settings["blocks"]:
            raise ValueError("Quiet-input automation cannot finish with missing blocks")
        self.manifest.update(status=status, endedAt=_now(), summary=self.summary())
        if message:
            self.manifest["message"] = str(message)[:2000]
        self.save()
        if status == "complete":
            self.marker.unlink(missing_ok=True)
            if not queue_archive:
                return
            try:
                archive = request_archive(self.path)
                if isinstance(archive, dict) and archive.get("state", archive.get("status")) in ("error", "suspended", "deferred"):
                    self.manifest["archiveRequestError"] = str(
                        archive.get("error") or archive.get("message") or archive.get("state") or archive.get("status"))[:2000]
                    self.save()
            except Exception as error:
                self.manifest["archiveRequestError"] = str(error)[:2000]
                self.save()


def serve_quiet_noise(client, bridge, scope_class, bridge_build):
    """Protocol1: start, then capture(index, fresh read-only chip), finish/abort."""
    run = scope = None
    locks = ExitStack()
    operation = "receive start"
    def reply(state, **extra):
        saved = ({"runName": run.run_name, "savedPath": str(run.path),
                  "chipChannel": run.manifest["chipChannel"], "completed": len(run.manifest["captures"]),
                  "total": run.settings["blocks"], "settings": run.settings,
                  "summary": run.manifest.get("summary"),
                  "archiveRequestError": run.manifest.get("archiveRequestError")} if run else {})
        client.send_json({"type": "quiet-noise", "state": state, **CAPABILITIES, **saved, **extra})
    try:
        client.connection.settimeout(SESSION_TIMEOUT_SECONDS)
        command = receive(client)
        if command.get("type") == "capabilities":
            if type(command.get("protocol")) is not int or command["protocol"] != PROTOCOL:
                raise ValueError("Expected capabilities protocol1")
            reply("capabilities")
            try:
                command = receive(client)
            except EOFError:
                return
            if command.get("type") == "abort":
                reply("aborted", message="Stopped before monitor acquisition start", rawDataPreserved=False)
                return
        if command.get("type") != "start" or type(command.get("protocol")) is not int or command["protocol"] != PROTOCOL:
            raise ValueError("Expected quiet-noise start protocol1; refresh page/restart bridge")
        channel = chip_channel(command.get("chipChannel"))
        settings = validate_settings(command.get("settings"))
        if "pgaSweep" in command:
            from asc_test.automation.quiet_noise_pga import validate_pga_sweep
            validate_pga_sweep(command["pgaSweep"], settings)
        chip = _chip(command.get("chip"), channel, settings)
        if "monitorPreparation" in command:
            command["monitorPreparation"] = _monitor_preparation(command["monitorPreparation"], chip, settings)
        confirmation = command.get("operatorConfirmation")
        small_signal = _periodic_input(settings)
        confirmed_key = "inputConditionConfirmed" if small_signal else "quietInputConfirmed"
        if not isinstance(confirmation, dict) or confirmation.get(confirmed_key) is not True:
            raise ValueError("Confirm the user-supplied periodic input and probe wiring before starting"
                if _input_condition(settings) == "periodic-input" else
                "Confirm the retained small-signal input, actual P/N common mode and probe wiring before starting"
                if small_signal else "Confirm P/N are connected to an allowed quiet same-common-mode input before starting")
        if _input_condition(settings) == "periodic-input":
            confirmation = {confirmed_key: True, "inputCondition": "periodic-input", "triggerLevelVolts": _number(
                confirmation.get("triggerLevelVolts"), "Scope trigger level volts", -1000, 1000)}
        else:
            confirmation = {confirmed_key: True, "inputCondition": _input_condition(settings), "expectedCommonModeVolts": _number(
                confirmation.get("expectedCommonModeVolts"), "Expected common-mode volts", -1000, 1000)}
        command["operatorConfirmation"] = confirmation
        config = command.get("scope")
        ip, port = instrument_address(config)
        channels, trigger = _read_scope_options(config, settings)
        scale, timebase_source = _requested_timebase(config, settings)
        depth = config.get("memoryDepth")
        if type(depth) is not int or depth not in (10000, 100000, 1000000):
            raise ValueError("Quiet-noise memory depth must be10000,100000,or1000000")
        if trigger["levelVolts"] is None:
            trigger = {**trigger, "levelVolts": (confirmation.get("triggerLevelVolts", confirmation.get("expectedCommonModeVolts"))
                       if settings.get("measurementMode") == "vout" else settings["eventHighVolts"])}
        preflight_storage(bridge.runs_directory)
        # Holding generator lock blocks other automations/manual actions from
        # changing the input while observing; this backend sends it no command.
        for lock in (bridge.scope_control_lock, bridge.generator_control_lock, bridge.supply_control_lock):
            if not lock.acquire(timeout=1):
                raise RuntimeError("Scope/generator/supply busy; finish existing operation first")
            locks.callback(lock.release)
        if "pgaSweep" in command:
            from asc_test.automation.quiet_noise_pga import serve_pga_noise
            serve_pga_noise(client, bridge, scope_class, bridge_build, command, chip, settings, channels, trigger, ip, port)
            return
        run = QuietNoiseRun(bridge.runs_directory, command, chip, settings, bridge_build)
        scope = scope_class(ip, port)
        operation = "configure and verify quiet-input scope settings"
        setup = {"type": "t06-setup", "channels": channels, "trigger": trigger, "timebaseSeconds": scale}
        expected_channels = list(_scope_signals(channel, settings))
        if settings.get("measurementMode") == "vout":
            setup["enabledChannels"] = expected_channels
        result = scope.configure(setup, t06=True)
        if result.get("mismatches"):
            raise ValueError("Quiet-input scope readback mismatch: " + " | ".join(result["mismatches"]))
        actual = result["settings"]
        _verify_timebase_readback(actual, scale)
        if actual.get("enabledChannels") != expected_channels:
            raise ValueError("Quiet-input measurement requires verified scope channels matching the chosen signal mapping")
        run.manifest["scopeReadback"] = actual
        run.manifest["scopeSetup"] = setup
        run.manifest["scopeMeasurementPolicy"] = {"sweep": "AUTO", "fullRawRecords": True,
            "requestedTimebaseSeconds": scale, "requestedTimebaseSource": timebase_source, "recordsDisjoint": True,
            "durationSource": "sum of actual RAW timestamp spans, not wall time or requested time"}
        run.save()
        reply("ready", scopeReadback=actual)
        while not bridge.stopping.is_set():
            client.connection.settimeout(SESSION_TIMEOUT_SECONDS)
            message = receive(client)
            action = message.get("type")
            if action == "abort":
                run.end("aborted", message.get("reason") or "Stopped by user")
                reply("aborted", message=run.manifest["message"])
                return
            if action == "finish":
                operation = "finish quiet-input automation"
                run.end("complete")
                reply("complete")
                return
            if action != "capture" or type(message.get("index")) is not int:
                raise ValueError("Expected capture(index,chip), finish, or abort")
            fresh = _chip(message.get("chip"), channel, settings)
            operation = f"capture quiet-input block{message['index']}"
            def progress(stage, **extra):
                reply("progress", stage=stage, **extra)
            entry = run.capture(scope, message["index"], fresh, progress)
            reply("block-saved", index=entry["index"], block=entry)
        raise RuntimeError("Bridge stopping; partial quiet-input run preserved")
    except Exception as error:
        detail = str(error) or type(error).__name__
        if run is not None:
            try:
                run.end("failed", detail)
            except Exception:
                logging.exception("Could not persist quiet-input failure status")
        try:
            reply("error", message=detail, operation=operation, rawDataPreserved=run is not None)
        except (OSError, ValueError):
            pass
    finally:
        if scope is not None:
            try:
                scope.acquisition({"type": "stop"})
            except Exception:
                logging.warning("Could not confirm STOP after quiet-input session", exc_info=True)
        locks.close()
        try:
            client.close()
        except OSError:
            pass
