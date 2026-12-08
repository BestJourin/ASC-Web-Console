"""T06 selected-channel baseline and two-period RAW waveform export."""

import base64
import ipaddress
import json
import logging
import math
import os
import re
import time
from array import array
from contextlib import ExitStack, closing
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from asc_test.storage.save_policy import capture_save_policy
from asc_test.storage.run_storage import (create_run_path, resolve_id, iter_runs, logical_id,
                         request_archive, preflight_storage, sync_run_group)

from asc_test.analysis.t06_threshold import assess_threshold
from asc_test.automation.threshold_encoding import (LEGACY_THRESHOLD_ENCODING, THRESHOLD_ENCODING,
                                threshold_encoding, threshold_millivolts)
from asc_test.automation.t06_sampling import (SAMPLING_POLICY, SAMPLING_MAX_ATTEMPTS, SamplingTargetMismatch,
                          sampling_plan, require_sampling_target, adjusted_timebase)
from asc_test.automation.t06_batch import BatchStore, validate_batch_child, register_batch_child, check_job_chip
from asc_test.automation.t06_supply_campaign import verify_supply, validate_supply_measurement
from asc_test.automation.t06_instrument_read import retry_instrument_read
from asc_test.automation.t06_pruning import (job_pruning, pruning_policy, pruning_state, pulse_evidence,
                         tail_pruning, validate_pruned_completion)


CYCLES = 2
SCOPE_SETTLE_SECONDS = 0.5
SCOPE_SCREENSHOT_ATTEMPTS = 4  # Total requests, including the initial request (was 2).
SCOPE_SCREENSHOT_TIMEOUT_SECONDS = 1.5
T06_CAPTURE_ATTEMPTS = 4  # Total acquisitions, including the initial acquisition (was 2).
T06_RETRY_CHUNK_POINTS = 2500
T06_CONTROL_ATTEMPTS = 6
MEMORY_DEPTHS = (1_000_000, 100_000, 10_000)
DEFAULT_MEMORY_DEPTH = 100_000
CHANNELS = {1: "AIN1P", 2: "AIN1N", 3: "AIN1UP", 4: "AIN1DP"}
PGA_GAINS = (0.5, 2 / 3, 0.8, 1, 4 / 3, 2, 8 / 3, 4, 0.25, 1 / 3, 0.4, 0.5, 2 / 3, 1, 4 / 3, 2)
VRH_MODES = ("internal-default", "internal-01", "external-input", "internal-output")
PGA_MASK = 0x003c
VRH_MASK = 0x1800
POWER_MASK = 0x7fff
POWER_FIELDS = {"pwrCtl": 0, "ampIn": 3, "pga": 6, "sampAmp": 9, "comp": 12}
RUN_TIMEZONE = timezone(timedelta(hours=8))
RUN_NAME = re.compile(r"\d{8}_\d{6}_\d{6}_T06_CH[0-3]_baseline")
CAPABILITIES = {"chipChannelSupported": True, "perChannelProbeRatiosSupported": True,
                "standalonePruningSupported": True}


def applied_probe_ratios(manifest):
    """Return verified/saved scope readback only; never infer historic ratios."""
    readback = manifest.get("scopeReadback")
    channels = readback.get("channels") if isinstance(readback, dict) else None
    if not isinstance(channels, list):
        return None
    values = {str(row.get("channel")): row.get("probeRatio") for row in channels if isinstance(row, dict)}
    if set(values) != {"1", "2", "3", "4"} or any(type(value) not in (int, float) or value not in (1, 10) for value in values.values()):
        return None
    return values


def chip_channel(value=1):
    if type(value) is not int or not 0 <= value <= 3:
        raise ValueError("ASC chipChannel must be an integer from 0 to 3")
    return value


def channel_signals(channel):
    channel = chip_channel(channel)
    return {1: f"AIN{channel}P", 2: f"AIN{channel}N", 3: f"AIN{channel}UP", 4: f"AIN{channel}DP"}


def saved_chip_channel(manifest):
    channel = chip_channel(manifest.get("chipChannel", 1))
    if manifest.get("testItem") != f"T06_CH{channel}_baseline":
        raise ValueError("T06 saved chip channel and test identity differ")
    if manifest.get("batchContext") is not None and channel != 1:
        raise ValueError("Saved T06 batches only support ASC CH1")
    if "scopeChannels" in manifest and {str(k): v for k, v in manifest["scopeChannels"].items()} != {str(k): v for k, v in channel_signals(channel).items()}:
        raise ValueError("T06 saved signal mapping differs from its ASC channel")
    return channel


def instrument_address(config):
    if not isinstance(config, dict):
        raise ValueError("Missing instrument connection settings")
    ip = str(ipaddress.ip_address(config.get("ip", "")))
    port = config.get("port")
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Invalid instrument port")
    return ip, port


def read_scope_options(config):
    channels = config.get("channels")
    if not isinstance(channels, list) or len(channels) != len(CHANNELS):
        raise ValueError("T06 requires scale and offset settings for scope CH1–CH4")
    verified = []
    for number, channel in enumerate(channels, 1):
        if not isinstance(channel, dict) or type(channel.get("channel")) is not int or channel["channel"] != number:
            raise ValueError("T06 scope channel settings must be ordered CH1–CH4")
        values = {field: channel.get(field) for field in ("scaleVolts", "offsetVolts")}
        for field, value in values.items():
            if type(value) not in (int, float) or abs(value) > 1_000_000 or not math.isfinite(value):
                raise ValueError(f"Invalid CH{number} {field}")
        if values["scaleVolts"] <= 0:
            raise ValueError(f"CH{number} vertical scale must be positive")
        probe = channel.get("probeRatio", 10)
        if type(probe) is not int or probe not in (1, 10):
            raise ValueError(f"CH{number} probeRatio must be 1 or 10")
        verified.append({"channel": number, **values, "probeRatio": probe})
    trigger = config.get("trigger")
    if not isinstance(trigger, dict):
        raise ValueError("Missing T06 scope edge trigger settings")
    source, slope, level = (trigger.get(field) for field in ("sourceChannel", "slope", "levelVolts"))
    if type(source) is not int or source not in CHANNELS or slope not in ("rising", "falling"):
        raise ValueError("Invalid scope trigger source or slope")
    if level is not None and (type(level) not in (int, float) or abs(level) > 1_000_000 or not math.isfinite(level)):
        raise ValueError("Trigger level must be a finite voltage")
    return verified, {"sourceChannel": source, "slope": slope, "levelVolts": level}


def chip_readback(message, *, require_power=False, channel=1):
    if not isinstance(message, dict):
        raise ValueError("Missing chip register readback")
    channel = chip_channel(channel)
    if "chipChannel" in message and chip_channel(message["chipChannel"]) != channel:
        raise ValueError("Chip readback belongs to a different ASC channel")
    registers = {key: message.get(key) for key in ("ch1Ctrl", "glbCtrl0", "glbCtrl1")}
    if require_power or "pwCtrl" in message:
        registers["pwCtrl"] = message.get("pwCtrl")
    if any(type(value) is not int or not 0 <= value <= 0xffff for value in registers.values()):
        raise ValueError(f"Invalid CH{channel}_CTRL, global register, or PW_CTRL readback")
    if not registers["ch1Ctrl"] & 1 or registers["glbCtrl1"] & 0x0800:
        raise ValueError(f"T06 requires chip CH{channel} enabled and normal sampling (T_SAMP_PD=0)")
    if channel != 1:
        registers["chipChannel"] = channel
    return registers


def run_settings(value):
    if not isinstance(value, dict):
        raise ValueError("Missing T06 sweep settings")
    settings = {key: value.get(key) for key in ("gainCode", "vrhMode", "frequencyHz", "amplitudeVpp")}
    gain, vrh, frequency, amplitude = settings.values()
    if type(gain) is not int or not 0 <= gain < len(PGA_GAINS):
        raise ValueError("T06 PGA code must be 0–15")
    if type(vrh) is not int or not 0 <= vrh < len(VRH_MODES):
        raise ValueError("T06 VRH mode must be 0–3")
    if type(frequency) not in (int, float) or not 0.001 <= frequency <= 50_000_000:
        raise ValueError("T06 frequency must be 0.001–50000000 Hz; the DG4102 will verify triangle support")
    if type(amplitude) not in (int, float) or not 0.001 <= amplitude <= 8:
        raise ValueError("T06 input amplitude must be 0.001–8 Vpp")
    if "powerLevels" in value:
        levels = value["powerLevels"]
        if (not isinstance(levels, dict) or levels.keys() != POWER_FIELDS.keys()
                or any(type(level) is not int or not 0 <= level <= 7 for level in levels.values())):
            raise ValueError("T06 requires five power level codes from 0 to 7")
        settings["powerLevels"] = dict(levels)
    return settings


def triangle_slope(frequency, amplitude):
    """Return the signed slopes of a symmetric differential triangle."""
    rising = 2 * frequency * amplitude
    return {"frequencyHz": frequency, "amplitudeVpp": amplitude,
            "risingVoltsPerSecond": rising, "fallingVoltsPerSecond": -rising,
            "risingMillivoltsPerMicrosecond": rising / 1000,
            "fallingMillivoltsPerMicrosecond": -rising / 1000}


def signal_slopes(settings, generator_snapshot=None, assessment=None):
    slopes = {"waveform": "triangle", "symmetryPercent": 50,
              "voltageBasis": "CH1-minus-CH2", "formula": "2*frequencyHz*amplitudeVpp",
              "requested": triangle_slope(settings["frequencyHz"], settings["amplitudeVpp"]),
              "generatorReadback": None}
    if generator_snapshot is not None:
        selected = generator_snapshot["selectedChannel"]
        source = next(channel for channel in generator_snapshot["channels"] if channel["channel"] == selected)
        slopes["generatorReadback"] = triangle_slope(source["frequencyHz"], source["amplitudeVpp"])
    if assessment is not None:
        measured = {}
        for direction, field in (("up", "rising"), ("down", "falling")):
            values = [fit["slopeMillivoltsPerMicrosecond"] for fit in assessment.get("rampFits", [])
                      if fit["status"] == "ok" and fit["direction"] == direction]
            measured[f"{field}MillivoltsPerMicrosecond"] = math.fsum(values) / len(values) if values else None
        slopes["measured"] = measured
    return slopes


def configured_chip(chip, settings):
    configured = {**chip, "ch1Ctrl": (chip["ch1Ctrl"] & ~PGA_MASK) | (settings["gainCode"] << 2),
                  "glbCtrl0": (chip["glbCtrl0"] & ~VRH_MASK) | (settings["vrhMode"] << 11)}
    if "powerLevels" in settings:
        if "pwCtrl" not in chip:
            raise ValueError("PW_CTRL readback is required for T06 power settings")
        bits = sum(settings["powerLevels"][key] << shift for key, shift in POWER_FIELDS.items())
        configured["pwCtrl"] = (chip["pwCtrl"] & ~POWER_MASK) | bits
    return configured


def power_control(chip):
    value = chip["pwCtrl"]
    levels = {key: (value >> shift) & 7 for key, shift in POWER_FIELDS.items()}
    return {"register": "PW_CTRL", "address": 0x38, "mask": POWER_MASK,
            "readback": value, "levels": levels,
            "percentages": {key: 25 * (level + 1) for key, level in levels.items()}}


def scope_timebase(frequency):
    return round_scope_timebase(CYCLES / (10 * frequency))


def round_scope_timebase(target):
    decade = 10.0 ** math.floor(math.log10(target))
    for factor in (1, 2, 5):
        scale = factor * decade
        if scale >= target or math.isclose(scale, target, rel_tol=1e-9):
            return scale
    return 10 * decade


def configure_timebase(scope, timebase, *, vernier=False):
    reply = scope.configure({"type": "timebase", "timebaseSeconds": timebase,
                             **({"vernierTimebase": True} if vernier else {})}, t06=vernier)
    if reply["mismatches"]:
        detail = " | ".join(reply["mismatches"])
        raise ValueError(f"Scope did not accept the {timebase:g} s/div T06 timebase. {detail}")
    return reply["settings"]["timebaseSeconds"]


def capture_wait(timebase, frequency):
    return max(SCOPE_SETTLE_SECONDS, 25 * timebase, CYCLES / frequency)


def verified_source(generator, channel, load, settings, output_enabled):
    snapshot = generator.snapshot()
    source = snapshot["channels"][channel - 1]
    actual_load = source["load"].upper()
    high_impedance = actual_load.startswith("INF")
    load_matches = high_impedance if load == "INF" else not high_impedance and float(actual_load) == 50
    if (not source["waveform"].startswith("RAMP") or source["amplitudeUnit"] != "VPP"
            or not math.isclose(source["amplitudeVpp"], settings["amplitudeVpp"], rel_tol=0.001)
            or not math.isclose(source["frequencyHz"], settings["frequencyHz"], rel_tol=0.001)
            or not math.isclose(source["offsetVolts"], 0, abs_tol=0.001)
            or not math.isclose(source["symmetryPercent"], 50, abs_tol=0.01)
            or not load_matches or (source["output"] in ("ON", "1")) != output_enabled):
        raise ValueError("DG4102 readback does not match the T06 triangle, load or output state")
    return {**snapshot, "status": "ok", "selectedChannel": channel, "readAt": time.time()}


def prepare_source(generator, channel, load, settings):
    initial = generator.snapshot()["channels"][channel - 1]
    if initial["output"] in ("ON", "1") and generator.set_output(channel, False) not in ("OFF", "0"):
        raise RuntimeError("Could not turn off DG4102 output for setup")
    generator.apply(channel, "triangle", settings["amplitudeVpp"], settings["frequencyHz"], load, False)
    return verified_source(generator, channel, load, settings, False)


def scope_control(scope, command, *, on_retry=None, **options):
    """Retry reads and explicit RUN targets on fresh connections, never toggles.

    RigolScope.acquisition opens a new socket for every call. AUTO/RUN is an
    explicit target, so repeating it cannot toggle the scope back to STOP.
    STOP acknowledgement failures are handled by reacquiring the uncommitted
    threshold instead, preserving proof that its waveform is fresh.
    """
    if command.get("type") != "acquisition-read":
        raise ValueError("Only acquisition-read or explicit AUTO/RUN may be retried")
    operation = "start AUTO/RUN" if options.get("auto_run") else "read scope identity/status/sample rate"
    for attempt in range(T06_CONTROL_ATTEMPTS):
        try:
            return scope.acquisition(command, **options)
        except (ConnectionError, TimeoutError, EOFError) as error:
            detail = str(error) or type(error).__name__
            if attempt + 1 == T06_CONTROL_ATTEMPTS:
                raise ScopeControlError(f"Scope {operation} failed after {T06_CONTROL_ATTEMPTS} fresh connections: {detail}") from error
            if on_retry is not None:
                on_retry(operation=operation, attempt=attempt + 2, maxAttempts=T06_CONTROL_ATTEMPTS, detail=detail)
            logging.warning("T06 scope %s: %s; fresh connection %d/%d", operation, detail, attempt + 2, T06_CONTROL_ATTEMPTS)
            time.sleep(min(0.25 * (attempt + 1), 1.0))


def start_scope(scope, depth_candidates=(), *, on_retry=None):
    return scope_control(scope, {"type": "acquisition-read"}, auto_run=True,
                         depth_candidates=depth_candidates, on_retry=on_retry)["acquisition"]


def verified_scope_settings(scope, command):
    result = scope.configure(command, t06=True)
    if result["mismatches"]:
        raise ValueError("Scope setting readback mismatch. " + " | ".join(result["mismatches"]))
    return result["settings"]


class InsufficientRawCoverage(ValueError):
    pass


class WaveformReadError(ConnectionError):
    """The paused scope record could not be transferred after block retries."""


class ScopeControlError(ConnectionError):
    """SCPI acquisition control failed, with the exact command retained."""


class TwoPeriodTrace:
    """Keep the same centered, half-open sample window on all four channels."""

    def __init__(self, directory, frequency, timebase, depth, *, sampling_target=None, verified_limited_rate=None):
        self.directory = directory
        self.frequency = frequency
        self.duration = CYCLES / frequency
        self.timebase = timebase
        self.depth = depth
        self.sampling_target = sampling_target
        self.verified_limited_rate = verified_limited_rate
        self.allow_sampling_limit = False
        self.first_point = None
        self.inputs = array("d")
        self.outputs = {3: array("d"), 4: array("d")}
        self.diff_min = math.inf
        self.diff_max = -math.inf
        self.counts = {}
        self.writer = None
        self.screenshot_jpeg = None

    def select_points(self, channel):
        interval = channel["xIncrement"]
        origin = channel["xOrigin"] - channel["xReference"] * interval
        if self.first_point is None:
            if self.sampling_target is not None and not self.allow_sampling_limit:
                if self.verified_limited_rate is not None and math.isclose(
                        1 / interval, self.verified_limited_rate, rel_tol=1e-6):
                    self.allow_sampling_limit = True
                else:
                    require_sampling_target(self.sampling_target, channel)
            points = self.points_for_duration(self.duration, interval)
            if not 2 <= points <= channel["points"]:
                raw_cycles = channel["points"] * interval * self.frequency
                raise InsufficientRawCoverage(f"Scope RAW covers {raw_cycles:.4g} periods at {self.frequency:g} Hz "
                                              f"({channel['points']} points/channel, {interval:.4g} s/point); T06 needs two periods")
            self.raw_points = channel["points"]
            self.first_point = (channel["points"] - points) // 2 + 1
            self.last_point = self.first_point + points - 1
            self.origin, self.interval = origin, interval
        elif (not math.isclose(interval, self.interval, rel_tol=1e-9)
              or not math.isclose(origin, self.origin, rel_tol=0, abs_tol=self.interval * 1e-5)):
            raise ValueError("Scope channels have different time grids; cannot align the four traces")
        return self.first_point, self.last_point

    @staticmethod
    def points_for_duration(duration, interval):
        samples = duration / interval
        nearest = round(samples)
        return nearest if math.isclose(samples, nearest, abs_tol=0.25, rel_tol=1e-9) else math.ceil(samples)

    def write(self, event):
        kind = event["state"]
        if kind == "capture-start":
            capture = event["capture"]
            if capture["enabledChannels"] != list(CHANNELS):
                raise ValueError("T06 requires scope CH1/CH2 for differential VP/VN and CH3/CH4 for UP/DOWN outputs")
            if capture["memoryDepth"] != self.depth or not math.isclose(capture["timebaseSeconds"], self.timebase):
                raise ValueError("Scope memory depth or timebase changed during T06")
            self.screenshot_jpeg = capture.get("screenshotJpeg")
        elif kind == "capture-channel":
            self.close()
            channel = event["channel"]["channel"]
            self.writer = (self.directory / f"CH{channel}.csv").open("x", encoding="ascii", newline="")
            self.writer.write("time_s,voltage_V\r\n")
            self.counts[channel] = 0
        elif kind == "capture-chunk":
            channel = event["channel"]
            offset = event["start"] - self.first_point
            if offset != self.counts[channel]:
                raise ValueError(f"Non-contiguous T06 waveform on CH{channel}")
            self.writer.write(event["csv"])
            self.counts[channel] += event["points"]
            voltages = (float(line.split(",", 1)[1]) for line in event["csv"].splitlines())
            if channel == 1:
                self.inputs.extend(voltages)
            elif channel == 2:
                for index, voltage in enumerate(voltages, offset):
                    difference = self.inputs[index] - voltage
                    self.inputs[index] = difference
                    self.diff_min = min(self.diff_min, difference)
                    self.diff_max = max(self.diff_max, difference)
            else:
                self.outputs[channel].extend(voltages)

    def close(self):
        if self.writer is not None:
            writer, self.writer = self.writer, None
            try:
                writer.flush()
                os.fsync(writer.fileno())
            finally:
                writer.close()

    def file_integrity(self):
        """Record flushed file sizes and the actual emitted point counts."""
        if self.writer is not None:
            raise ValueError("Close T06 waveform writers before committing file metadata")
        return {f"CH{channel}.csv": {"bytes": (self.directory / f"CH{channel}.csv").stat().st_size,
                                      "points": self.counts[channel]} for channel in CHANNELS}

    def result(self):
        points = self.last_point - self.first_point + 1
        if self.counts != dict.fromkeys(CHANNELS, points):
            raise ValueError("Incomplete two-period waveform on one or more scope channels")
        measured_vpp = self.diff_max - self.diff_min
        start = self.origin + (self.first_point - 1) * self.interval
        return {"cycles": CYCLES, "durationSeconds": self.duration, "startSeconds": start,
                "actualSavedDurationSeconds": points * self.interval,
                "actualSavedCycles": points * self.interval * self.frequency,
                **({"targetPointsPerChannel": self.sampling_target["targetPointsPerChannel"],
                    "targetSampleRateSaPerSecond": self.sampling_target["targetSampleRateSaPerSecond"],
                    "pointTargetMet": points == self.sampling_target["targetPointsPerChannel"],
                    "hardwareLimited": self.sampling_target["hardwareLimited"],
                    "scopeRateLimited": self.allow_sampling_limit,
                    "samplingPolicy": SAMPLING_POLICY,
                    "interpolation": False} if self.sampling_target is not None else {}),
                "endSecondsExclusive": start + self.duration, "sampleIntervalSeconds": self.interval,
                "sampleRateSaPerSecond": 1 / self.interval, "rawPointsPerChannel": self.raw_points,
                "rawDurationSeconds": self.raw_points * self.interval,
                "rawCycles": self.raw_points * self.interval * self.frequency,
                "pointsPerChannel": points, "firstRawPoint": self.first_point, "lastRawPoint": self.last_point,
                "inputDifferentialVpp": measured_vpp, "inputDifferentialMinVolts": self.diff_min,
                "inputDifferentialMaxVolts": self.diff_max}


def write_json(path, data):
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8") as output:
        output.write(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
        output.flush()
        os.fsync(output.fileno())
    temporary.replace(path)


def capture_folder(code, encoding=LEGACY_THRESHOLD_ENCODING):
    return f"code_{code:02X}_{threshold_millivolts(code, encoding):04d}mV"


def read_json(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Invalid T06 record: {path.name}")
    return data


def _file_fingerprint(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


@lru_cache(maxsize=4096)
def _validate_legacy_csv(path, points, fingerprint):
    """Scan old files once per file version; manifests cannot mask a changed CSV."""
    with path.open("rb") as waveform:
        if waveform.readline() not in (b"time_s,voltage_V\n", b"time_s,voltage_V\r\n"):
            raise ValueError(f"Invalid T06 waveform CSV header: {path.name}")
        rows, last = 0, b""
        while chunk := waveform.read(1024 * 1024):
            rows += chunk.count(b"\n")
            last = chunk[-1:]
            if rows > points:
                raise ValueError(f"T06 waveform CSV point count changed: {path.name}")
        rows += bool(last and last != b"\n")
    if rows != points or _file_fingerprint(path) != fingerprint:
        raise ValueError(f"T06 waveform CSV point count or file version changed: {path.name}")
    return True


def _validate_raw_files(folder, data, points):
    integrity = data.get("rawFiles")
    version = data.get("rawFileIntegrityVersion")
    if integrity is not None or version is not None:
        if type(version) is not int or version != 1 or not isinstance(integrity, dict) or set(integrity) != {
                f"CH{channel}.csv" for channel in CHANNELS}:
            raise ValueError(f"Invalid T06 waveform file metadata: {folder.name}")
    for channel in CHANNELS:
        path = folder / f"CH{channel}.csv"
        if not path.is_file() or path.is_symlink():
            raise ValueError(f"Missing T06 waveform file: {path.name}")
        fingerprint = _file_fingerprint(path)
        if integrity is None:
            _validate_legacy_csv(path, points, fingerprint)
            continue
        proof = integrity[path.name]
        if (not isinstance(proof, dict) or type(proof.get("bytes")) is not int
                or proof["bytes"] <= len(b"time_s,voltage_V\r\n")
                or type(proof.get("points")) is not int or proof["points"] != points
                or fingerprint[2] != proof["bytes"]):
            raise ValueError(f"T06 waveform file size or point count changed: {path.name}")


def committed_capture(directory, code, encoding=LEGACY_THRESHOLD_ENCODING):
    """Recover a committed step even if power was lost before run.json was updated."""
    folder = directory / capture_folder(code, encoding)
    metadata = folder / "capture.json"
    if not metadata.is_file():
        return None
    if (folder / "INCOMPLETE.txt").exists():
        return None
    data = read_json(metadata)
    if data.get("complete") is False:
        return None
    window, scope = data.get("window"), data.get("scope")
    if (threshold_encoding(data) != encoding
            or data.get("code") != code or data.get("thresholdMillivolts") != threshold_millivolts(code, encoding)
            or data.get("folder") != folder.name or not isinstance(window, dict)
            or window.get("cycles") != CYCLES or type(window.get("pointsPerChannel")) is not int
            or window["pointsPerChannel"] <= 1 or not isinstance(scope, dict)
            or not all((folder / f"CH{channel}.csv").is_file() for channel in CHANNELS)):
        raise ValueError(f"Invalid completed T06 capture: {folder.name}")
    _validate_raw_files(folder, data, window["pointsPerChannel"])
    if data.get("captureSavePolicy", {}).get("requireScreenshot") is True and scope.get("screenshotStatus") != "saved":
        raise ValueError("Required T06 screenshot is missing; retained RAW capture is not complete")
    if data.get("captureCommitVersion") == 1:
        required = {f"CH{channel}.csv" for channel in CHANNELS} | {"assessment.json"}
        if data.get("samplingCheckFile") is not None:
            if data["samplingCheckFile"] != "sampling_check.json":
                raise ValueError("Invalid T06 sampling check filename")
            required.add("sampling_check.json")
        if scope.get("screenshotStatus") == "saved":
            if scope.get("screenshotFile") != "scope.jpg":
                raise ValueError("Invalid T06 screenshot filename")
            required.add("scope.jpg")
        elif scope.get("screenshotStatus") != "missing" or scope.get("screenshotFile") is not None:
            raise ValueError("Invalid T06 screenshot completion state")
        if set(data.get("requiredFiles", [])) != required:
            raise ValueError("Invalid T06 required file manifest")
        for filename in required:
            path = folder / filename
            if not path.is_file() or path.is_symlink() or path.stat().st_size == 0:
                raise ValueError(f"Missing required T06 capture file: {filename}")
        if "scope.jpg" in required:
            with (folder / "scope.jpg").open("rb") as image:
                if image.read(3) != b"\xff\xd8\xff":
                    raise ValueError("Invalid saved T06 screenshot")
    entry = {key: data[key] for key in ("code", "thresholdMillivolts", "folder", "window")}
    if data.get("assessmentFile") == "assessment.json" and (folder / "assessment.json").is_file():
        entry.update(assessmentFile="assessment.json", assessmentStatus=data.get("assessmentStatus"))
    elif isinstance(data.get("assessment"), dict):
        entry["assessment"] = data["assessment"]
    else:
        raise ValueError(f"Missing T06 assessment: {folder.name}")
    entry.update(inputAmplitudeVerified=data.get("inputAmplitudeVerified"),
                 screenshotStatus=scope.get("screenshotStatus"), screenshotFile=scope.get("screenshotFile"))
    if "pulseCounts" in data:
        entry["pulseCounts"] = data["pulseCounts"]
    return entry


def load_checkpoint(root, name=None, *, channel=None):
    if name is not None and (not isinstance(name, str) or not RUN_NAME.fullmatch(name)):
        raise ValueError("Invalid T06 run name")
    if channel is not None:
        channel = chip_channel(channel)
    candidates = ([(name, resolve_id(root, name, kind="run"))] if name is not None
                  else sorted(iter_runs(root, kind="run"), key=lambda item: item[0], reverse=True))
    for run_name, directory in candidates:
        path = directory / "run.json"
        if not RUN_NAME.fullmatch(run_name) or directory.is_symlink() or not path.is_file():
            continue
        manifest = read_json(path)
        stored_channel = saved_chip_channel(manifest)
        if channel is not None and stored_channel != channel:
            if name is not None:
                raise ValueError("Requested ASC channel differs from the saved T06 run")
            continue
        if manifest.get("runName", run_name) != run_name:
            raise ValueError("T06 checkpoint identity differs from its storage record")
        if manifest.get("status") not in ("running", "failed", "aborted"):
            continue
        encoding = threshold_encoding(manifest)
        minimum_code = 1 if encoding == THRESHOLD_ENCODING and not manifest.get("includeZeroDiagnostic") else 0
        first, last, captures = (manifest.get(field) for field in ("firstCode", "lastCode", "captures"))
        if not run_name.endswith(f"_T06_CH{stored_channel}_baseline"):
            raise ValueError("T06 saved run name differs from its ASC channel")
        if (manifest.get("cyclesPerCapture") != CYCLES
                or type(first) is not int or type(last) is not int or not minimum_code <= first <= last <= 255
                or not isinstance(captures, list) or len(captures) > last - first + 1):
            raise ValueError(f"Invalid T06 checkpoint: {directory.name}")
        for code, entry in enumerate(captures, first):
            if (not isinstance(entry, dict) or entry.get("code") != code
                    or entry.get("thresholdMillivolts") != threshold_millivolts(code, encoding)
                    or entry.get("folder") != capture_folder(code, encoding)
                    or committed_capture(directory, code, encoding) is None):
                raise ValueError(f"Invalid or missing completed T06 capture: {capture_folder(code, encoding)}")
        for code in range(first + len(captures), last + 1):
            entry = committed_capture(directory, code, encoding)
            if entry is None:
                break
            captures.append(entry)
        if manifest.get("pruning", {}).get("skippedRanges"):
            validate_pruned_completion(manifest)
        return directory, manifest
    raise ValueError("No interrupted T06 run was found")


def resume_info(path, manifest):
    first, last = manifest["firstCode"], manifest["lastCode"]
    completed = len(manifest["captures"])
    skipped = sum(entry["lastCode"] - entry["firstCode"] + 1
                  for entry in manifest.get("pruning", {}).get("skippedRanges", []))
    channel = saved_chip_channel(manifest)
    return {**CAPABILITIES, "appliedProbeRatios": applied_probe_ratios(manifest),
            "savedPath": str(path), "runName": logical_id(path, manifest), "chipChannel": channel,
            "scopeChannels": channel_signals(channel),
            "completed": completed, "total": last - first + 1,
            "firstCode": first, "lastCode": last, "nextCode": first + completed + skipped,
            "skippedCodeCount": skipped, "pruning": manifest.get("pruning"),
            "thresholdEncoding": threshold_encoding(manifest),
            "samplingPolicy": manifest.get("samplingPolicy"),
            "samplingPlan": manifest.get("samplingPlan"),
            **{key: manifest[key] for key in ("settings", "scope", "generator", "initialChip")}}


class BaselineRun:
    def __init__(self, root, command, chip, settings, first_code, last_code, bridge_build):
        self.threshold_encoding = threshold_encoding(command)
        self.chip_channel = chip_channel(command.get("chipChannel", 1))
        initial_chip = chip_readback(chip, channel=self.chip_channel)
        if command.get("batchContext") is not None and self.chip_channel != 1:
            raise ValueError("Saved T06 batches only support ASC CH1")
        if "chipChannel" in chip and chip_channel(chip["chipChannel"]) != self.chip_channel:
            raise ValueError("Chip readback belongs to a different ASC channel")
        started = datetime.now(RUN_TIMEZONE)
        self.run_name = started.strftime("%Y%m%d_%H%M%S_%f") + f"_T06_CH{self.chip_channel}_baseline"
        self.restore_acquisition = False
        self.sampling_limit = None
        self.settings = {**settings, "nominalGain": PGA_GAINS[settings["gainCode"]],
                         "vrhModeName": VRH_MODES[settings["vrhMode"]]}
        self.manifest = {
            "schemaVersion": 6 if self.threshold_encoding == THRESHOLD_ENCODING else 5,
            "thresholdEncoding": self.threshold_encoding,
            "testItem": f"T06_CH{self.chip_channel}_baseline", "chipChannel": self.chip_channel,
            "runName": self.run_name, "startedAt": started.isoformat(),
            "status": "running", "firstCode": first_code, "lastCode": last_code,
            "frequencyHz": settings["frequencyHz"], "amplitudeVpp": settings["amplitudeVpp"], "waveform": "triangle",
            "settings": self.settings, "signalSlope": signal_slopes(self.settings), "thresholdKind": "nominal",
            "cyclesPerCapture": CYCLES, "scopeChannels": channel_signals(self.chip_channel), "scope": command["scope"],
            "generator": command["generator"], "initialChip": initial_chip,
            "gainCode": settings["gainCode"], "vrhMode": settings["vrhMode"], "bandwidthCode": (chip["glbCtrl0"] >> 9) & 3,
            "bridgeBuild": bridge_build, "webBuild": str(command.get("build", ""))[:100], "captures": [],
            "captureSavePolicy": capture_save_policy(root),
        }
        if command.get("samplingPolicy") == SAMPLING_POLICY:
            self.manifest["samplingPolicy"] = SAMPLING_POLICY
            self.manifest["samplingPlan"] = sampling_plan(settings["frequencyHz"], command["scope"]["memoryDepth"])
        if command.get("batchContext") is not None:
            self.manifest["batchContext"] = command["batchContext"]
            self.manifest["includeZeroDiagnostic"] = first_code == 0
            self.manifest["fixedPowerPolicy"] = "read-only-abort-on-change"
            if command.get("campaignCondition") is not None:
                self.manifest["campaignCondition"] = command["campaignCondition"]
                self.manifest["supplyReadback"] = command["supplyReadback"]
                self.manifest["supplyMeasurement"] = command.get("supplyMeasurement")
                if command["campaignCondition"].get("phase") in ("power-single", "power-all"):
                    self.manifest["fixedPowerPolicy"] = "planned-phase-levels-verified-each-capture"
        if command.get("pruningPolicy") is not None:
            if self.threshold_encoding != THRESHOLD_ENCODING:
                raise ValueError("T06 pruning requires the code-times-8mv-v2 threshold encoding")
            policy = pruning_policy(command["pruningPolicy"])
            self.manifest["pruningPolicy"] = policy
            self.manifest["pruning"] = {"policy": policy, "skippedRanges": [],
                                         "consecutiveEmptyCaptures": 0}
        self.path = create_run_path(root, self.run_name, self.manifest)
        self.marker = self.path / "INCOMPLETE.txt"
        self.marker.write_text("T06 sweep in progress.\n", encoding="utf-8")
        self.save()

    @classmethod
    def resume(cls, path, manifest, bridge_build, web_build):
        run = cls.__new__(cls)
        run.chip_channel = saved_chip_channel(manifest)
        run.path = path
        run.run_name = logical_id(path, manifest)
        run.marker = path / "INCOMPLETE.txt"
        run.manifest = manifest
        run.threshold_encoding = threshold_encoding(manifest)
        manifest["thresholdEncoding"] = run.threshold_encoding
        run.settings = manifest["settings"]
        manifest["signalSlope"] = signal_slopes(run.settings, manifest.get("generatorReadback"))
        run.restore_acquisition = True
        run.sampling_limit = None
        resumed_at = datetime.now(RUN_TIMEZONE).isoformat()
        manifest.setdefault("resumes", []).append({
            "resumedAt": resumed_at, "nextCode": resume_info(path, manifest)["nextCode"],
            "previousStatus": manifest["status"], "previousEndedAt": manifest.pop("endedAt", None),
            "previousMessage": manifest.pop("message", None), "bridgeBuild": bridge_build, "webBuild": web_build,
        })
        manifest["status"] = "running"
        run.marker.write_text("T06 sweep resumed.\n", encoding="utf-8")
        run.save()
        return run

    def save(self):
        write_json(self.path / "run.json", self.manifest)
        sync_run_group(self.path, self.manifest)

    def update_pruning(self):
        policy = self.manifest.get("pruningPolicy")
        if policy is None:
            return None
        policy = pruning_policy(policy)
        captured = self.manifest["captures"]
        state = pruning_state(captured, policy)
        skipped = tail_pruning(self.settings, captured, self.manifest["firstCode"], self.manifest["lastCode"], policy)
        self.manifest["pruning"] = {"policy": policy, **state, "skippedRanges": [skipped] if skipped else []}
        self.save()
        return skipped

    def skip_condition(self, decision):
        """Record a configured whole-condition exclusion without fake waveforms."""
        range_only = (decision.get("skipCondition") is False
                      and self.manifest["firstCode"] > decision.get("lastAllowedCode", 255))
        if self.manifest.get("batchContext") or self.manifest["captures"] or not (decision.get("skipCondition") is True or range_only):
            raise ValueError("Only an unstarted standalone condition may be skipped")
        policy = self.manifest.get("pruningPolicy")
        if policy is None or job_pruning(self.settings, policy) != decision:
            raise ValueError("Condition skip must match the saved pruning decision")
        reason = decision["reason"] if decision["skipCondition"] else "threshold-above-input-limit"
        self.manifest.update(status="skipped", endedAt=datetime.now(RUN_TIMEZONE).isoformat(),
                             skipReason=reason, skipDecision=decision)
        self.manifest["pruning"]["skippedRanges"] = [{"firstCode": self.manifest["firstCode"],
            "lastCode": self.manifest["lastCode"], "reason": reason,
            "criterionKind": "configured-engineering-estimate", "wholeCondition": True}]
        self.marker.unlink(missing_ok=True)
        self.save()

    def end(self, status, message=None):
        if status == "complete":
            validate_pruned_completion(self.manifest)
        self.manifest.update(status=status, endedAt=datetime.now(RUN_TIMEZONE).isoformat())
        if message is not None:
            self.manifest["message"] = message
        self.save()
        if status == "complete":
            self.marker.unlink(missing_ok=True)
        else:
            self.marker.write_text(message + "\n", encoding="utf-8")
        # A batch is packed once by BatchStore after every group is resolved.
        # Pauses/failures retain RAW for resume and do not compete with capture.
        if status == "complete" and not self.manifest.get("batchContext"):
            try:
                archive = request_archive(self.path)
                if isinstance(archive, dict) and archive.get("state") == "error":
                    message = str(archive.get("error") or "Could not queue lossless archive")
                    self.manifest["archiveRequestError"] = message
                    self.save()
                    logging.error("Could not queue T06 archive for %s: %s", self.path, message)
            except (OSError, ValueError, RuntimeError) as error:
                # A backup failure must not mislabel or discard the saved RAW result.
                self.manifest["archiveRequestError"] = str(error)
                self.save()
                logging.exception("Could not queue T06 archive for %s", self.path)

    def archive_partial_capture(self, folder):
        attempts = self.path / "retry_attempts"
        attempts.mkdir(exist_ok=True)
        attempt = 1
        while (archived := attempts / f"{folder.name}_attempt_{attempt:02d}").exists():
            attempt += 1
        folder.rename(archived)
        return archived

    def capture(self, scope, read_source, code, chip, frequency, progress):
        for attempt in range(T06_CAPTURE_ATTEMPTS):
            try:
                return self.capture_once(scope, read_source, code, chip, frequency, progress, retry=bool(attempt))
            except (WaveformReadError, ScopeControlError) as error:
                if any(entry["code"] == code for entry in self.manifest["captures"]):
                    raise ScopeControlError(f"Threshold 0x{code:02X} is already saved; could not restore scope acquisition. "
                                            f"Resume from the next unsaved threshold. {error}") from error
                if attempt + 1 == T06_CAPTURE_ATTEMPTS:
                    raise
                archived = self.archive_partial_capture(self.path / capture_folder(code, self.threshold_encoding))
                (archived / "INCOMPLETE.txt").write_text(f"{error}\n", encoding="utf-8")
                logging.warning("T06 code 0x%02X: %s; reacquiring the same threshold (attempt %d/%d)",
                                code, error, attempt + 2, T06_CAPTURE_ATTEMPTS)
                progress("retrying")

    def capture_once(self, scope, read_source, code, chip, frequency, progress, *, retry):
        millivolts = threshold_millivolts(code, self.threshold_encoding)
        folder = self.path / capture_folder(code, self.threshold_encoding)
        if self.restore_acquisition and folder.exists():
            self.archive_partial_capture(folder)
        folder.mkdir()
        marker = folder / "INCOMPLETE.txt"
        marker.write_text("T06 threshold capture is not committed.\n", encoding="utf-8")
        timebase = self.manifest["scopeTimebaseSeconds"]
        depth = self.manifest.get("scopeMemoryDepth")
        requested_depth = self.manifest["requestedScopeMemoryDepth"]
        target = self.manifest.get("samplingPlan") if self.manifest.get("samplingPolicy") == SAMPLING_POLICY else None
        attempted_timebases = []
        sampling_checks = []
        best_candidate = None
        restoring_best = False
        restored_after_rejection = False
        def control_retry(**fields):
            self.manifest.setdefault("controlRetries", []).append({"at": datetime.now(RUN_TIMEZONE).isoformat(),
                "code": code, **fields})
            self.save()
            progress("retrying-control", **fields)
        for attempt in range(SAMPLING_MAX_ATTEMPTS + 1 if target else 2):
            progress("acquiring")
            if depth is None or self.restore_acquisition:
                depth_candidates = ((depth,) if depth is not None else (requested_depth,) if target else
                                    tuple(candidate for candidate in MEMORY_DEPTHS if candidate <= requested_depth))
                depth = start_scope(scope, depth_candidates, on_retry=control_retry)["memoryDepth"]
                self.manifest["scopeMemoryDepth"] = depth
                self.save()
                self.restore_acquisition = False
            elif attempt or retry:
                start_scope(scope, on_retry=control_retry)
            elif scope_control(scope, {"type": "acquisition-read"}, on_retry=control_retry)["acquisition"]["triggerStatus"] == "STOP":
                raise RuntimeError("Scope stopped between T06 thresholds; no waveform was saved for this threshold")
            pause_seconds = capture_wait(timebase, frequency)
            time.sleep(pause_seconds)
            paused = scope.acquisition({"type": "stop"})["acquisition"]
            if paused["triggerStatusBefore"] == "STOP" or paused["triggerStatus"] != "STOP":
                raise RuntimeError("Could not verify a new T06 waveform was paused from a running acquisition")
            verified_limited_rate = None
            if self.sampling_limit is not None and self.sampling_limit[:2] == (timebase, depth):
                verified_limited_rate = self.sampling_limit[2]
            with closing(TwoPeriodTrace(folder, frequency, timebase, depth, sampling_target=target,
                                        verified_limited_rate=verified_limited_rate)) as traces:
                traces.allow_sampling_limit = restoring_best
                def emit(event):
                    traces.write(event)
                    if (event["state"] == "capture-channel" and event["channel"]["channel"] == 1
                            and traces.allow_sampling_limit):
                        progress("sampling-limited", targetPoints=target["targetPointsPerChannel"],
                                 actualSampleRate=1 / traces.interval)
                    elif event["state"] == "capture-chunk":
                        channel = event["channel"]
                        progress("exporting", channel=channel, points=traces.counts[channel],
                                 totalPoints=traces.last_point - traces.first_point + 1)

                def transfer():
                    return scope.capture_stopped(emit=emit, generator_reader=read_source,
                                                    point_window=traces.select_points, require_already_stopped=True,
                                                    adaptive_chunks=True,
                                                    initial_chunk_points=T06_RETRY_CHUNK_POINTS if retry else None,
                                                    screenshot_attempts=SCOPE_SCREENSHOT_ATTEMPTS,
                                                    screenshot_timeout_s=SCOPE_SCREENSHOT_TIMEOUT_SECONDS,
                                                    retry_progress=lambda **fields: progress("retrying-transfer", **fields))
                try:
                    capture = transfer()
                except SamplingTargetMismatch as error:
                    attempted_timebases.append(timebase)
                    sampling_checks.append({"attempt": attempt + 1, "timebaseSeconds": timebase, **error.metadata()})
                    write_json(folder / "sampling_check.json", {"checks": sampling_checks, "pointTargetMet": False})
                    self.manifest["lastSamplingCheck"] = sampling_checks[-1]
                    self.save()
                    # Repeating a record at the same rate cannot create more real samples.
                    unchanged = len(sampling_checks) > 1 and math.isclose(
                        sampling_checks[-2]["actualSampleRateSaPerSecond"], error.actual_rate, rel_tol=1e-9)
                    proposed = adjusted_timebase(timebase, error, attempted_timebases)
                    covers_two = error.real_points <= error.raw_channel["points"] + 0.25
                    if covers_two and (best_candidate is None or error.actual_rate > best_candidate["rate"]):
                        best_candidate = {"timebase": timebase, "rate": error.actual_rate}
                    exhausted = attempt + 1 >= SAMPLING_MAX_ATTEMPTS or unchanged or proposed is None
                    if exhausted and best_candidate and (not covers_two or best_candidate["rate"] > error.actual_rate * (1 + 1e-6)):
                        timebase = configure_timebase(scope, best_candidate["timebase"], vernier=True)
                        self.manifest["scopeTimebaseSeconds"] = timebase
                        self.manifest["scopeReadback"]["timebaseSeconds"] = timebase
                        self.save()
                        restoring_best = True
                        continue
                    if exhausted and covers_two:
                        traces.allow_sampling_limit = True
                        capture = transfer()
                    else:
                        if exhausted:
                            raise
                        progress("adjusting-sampling", targetSampleRate=target["achievableSampleRateTarget"],
                                 actualSampleRate=error.actual_rate, targetPoints=target["targetPointsPerChannel"])
                        try:
                            timebase = configure_timebase(scope, proposed, vernier=True)
                        except (OSError, ValueError, RuntimeError) as scale_error:
                            failure = {"requestedTimebaseSeconds": proposed, "message": str(scale_error)}
                            sampling_checks[-1]["timebaseAdjustmentFailure"] = failure
                            write_json(folder / "sampling_check.json", {"checks": sampling_checks, "pointTargetMet": False})
                            self.save()
                            if best_candidate is None:
                                raise ValueError(f"{error} Could not verify the scope timebase: {scale_error}") from scale_error
                            try:
                                timebase = configure_timebase(scope, best_candidate["timebase"], vernier=True)
                            except (OSError, ValueError, RuntimeError) as restore_error:
                                raise ValueError(f"{error} Could not verify the scope timebase: {scale_error}. "
                                                 f"Could not restore the verified timebase: {restore_error}") from restore_error
                            failure["restoredTimebaseSeconds"] = timebase
                            write_json(folder / "sampling_check.json", {"checks": sampling_checks, "pointTargetMet": False})
                            logging.warning("T06 timebase adjustment failed: %s. Restored %.12g s/div for a new capture.",
                                            scale_error, timebase)
                            restoring_best = True
                            restored_after_rejection = True
                        self.manifest["scopeTimebaseSeconds"] = timebase
                        self.manifest["scopeReadback"]["timebaseSeconds"] = timebase
                        self.save()
                        continue
                except InsufficientRawCoverage as error:
                    if attempt or traces.counts:
                        raise
                    try:
                        timebase = configure_timebase(scope, round_scope_timebase(timebase * 1.01))
                    except (OSError, ValueError, RuntimeError) as scale_error:
                        raise ValueError(f"{error}. Could not widen the scope timebase: {scale_error}") from scale_error
                    self.manifest["scopeTimebaseSeconds"] = timebase
                    self.save()
                    continue
                traces.close()
                window = traces.result()
                if target:
                    sampling_checks.append({"attempt": attempt + 1, "timebaseSeconds": timebase,
                                            **target, "pointTargetMet": window["pointTargetMet"],
                                            "actualSampleRateSaPerSecond": window["sampleRateSaPerSecond"]})
                    write_json(folder / "sampling_check.json", {"checks": sampling_checks,
                                                                "pointTargetMet": window["pointTargetMet"]})
                if traces.screenshot_jpeg is not None:
                    image = base64.b64decode(traces.screenshot_jpeg, validate=True)
                    if not image.startswith(b"\xff\xd8\xff"):
                        raise ValueError("Invalid T06 screenshot JPEG")
                    with (folder / "scope.jpg").open("xb") as output:
                        output.write(image)
                        output.flush()
                        os.fsync(output.fileno())
                    capture["screenshotFile"] = "scope.jpg"
                pulses = pulse_evidence(traces.outputs[3], traces.outputs[4])
                try:
                    assessment = assess_threshold(traces.inputs, traces.outputs[3], traces.outputs[4],
                                                  window["sampleIntervalSeconds"], frequency)
                except Exception as error:
                    # Acquisition is the primary record. Analysis can be repeated
                    # from saved CSVs and must not prevent the next threshold.
                    logging.exception("T06 threshold analysis failed; keeping RAW data and continuing")
                    empty = {"eventCount": None, "count": 0, "pairing": None,
                             "meanMillivolts": None, "stdDevMillivolts": None,
                             "meanEventInputMillivolts": None}
                    assessment = {"status": "error", "error": str(error) or type(error).__name__,
                                  "errorType": type(error).__name__, "rawDataPreserved": True,
                                  "up": dict(empty), "down": dict(empty), "rampFits": []}
                break
        assessment_file = "assessment.json"
        entry = {"code": code, "thresholdMillivolts": millivolts, "folder": folder.name,
                 "assessmentFile": assessment_file, "assessmentStatus": assessment["status"],
                 "pulseCounts": pulses}
        requested_vpp = self.settings["amplitudeVpp"]
        measured_vpp = window["inputDifferentialVpp"]
        amplitude_matches = math.isclose(measured_vpp, requested_vpp, rel_tol=0, abs_tol=requested_vpp * 0.05)
        capture["trigger"] = self.manifest["scopeReadback"]["trigger"]
        capture["probeSetupReadback"] = {str(channel["channel"]): channel["probeRatio"]
                                          for channel in self.manifest["scopeReadback"]["channels"]
                                          if "probeRatio" in channel}
        capture["cadence"] = {"sweep": "AUTO", "runBeforePauseSeconds": pause_seconds,
                              "runAfterSaveSeconds": SCOPE_SETTLE_SECONDS}
        slope_metadata = signal_slopes(self.settings, capture.get("generator"))
        assessment["signalSlope"] = signal_slopes(self.settings, capture.get("generator"), assessment)
        assessment["thresholdEncoding"] = self.threshold_encoding
        assessment["code"] = code
        assessment["nominalThresholdMillivolts"] = millivolts
        write_json(folder / assessment_file, assessment)
        save_policy = self.manifest.get("captureSavePolicy", {"version": 1, "requireScreenshot": False})
        missing_required_image = save_policy.get("requireScreenshot") is True and capture.get("screenshotStatus") != "saved"
        required_files = [f"CH{channel}.csv" for channel in CHANNELS] + [assessment_file]
        if target:
            required_files.append("sampling_check.json")
        if capture.get("screenshotStatus") == "saved":
            if capture.get("screenshotFile") != "scope.jpg" or not (folder / "scope.jpg").is_file():
                raise ValueError("Scope reported a saved screenshot but its JPEG was not saved")
            required_files.append("scope.jpg")
        elif capture.get("screenshotStatus") != "missing":
            raise ValueError("Scope did not report screenshot completion status")
        saved_files = [*required_files, "capture.json"]
        if missing_required_image:
            required_files.append("scope.jpg")
        write_json(folder / "capture.json", {**entry, "thresholdKind": "nominal", "settings": self.settings,
                                             "chipChannel": self.manifest.get("chipChannel", 1),
                                             "scopeChannels": channel_signals(self.manifest.get("chipChannel", 1)),
                                             "captureCommitVersion": 1, "requiredFiles": required_files,
                                             "captureSavePolicy": save_policy, "complete": not missing_required_image,
                                             **({"missingRequiredFiles": ["scope.jpg"]} if missing_required_image else {}),
                                             "files": saved_files,
                                             **({"samplingCheckFile": "sampling_check.json"} if target else {}),
                                             **({"campaignCondition": self.manifest["campaignCondition"],
                                                 "supplyReadback": self.manifest["supplyReadback"],
                                                 "supplyMeasurement": self.manifest["supplyMeasurement"],
                                                 "functionalObservation": {"pulseCounts": pulses,
                                                     "inputAmplitudeVerified": amplitude_matches,
                                                     "functionalPass": None,
                                                     "note": "raw-observation-not-specification-pass-fail"}}
                                                if "campaignCondition" in self.manifest else {}),
                                             **({"batchContext": self.manifest["batchContext"],
                                                 "zeroCodeDiagnostic": code == 0}
                                                if "batchContext" in self.manifest else {}),
                                             "thresholdEncoding": self.threshold_encoding,
                                             "signalSlope": slope_metadata,
                                             **({"powerControl": power_control(chip)} if "pwCtrl" in chip else {}),
                                             "chip": chip,
                                             "window": window, "scope": capture,
                                             "rawFileIntegrityVersion": 1, "rawFiles": traces.file_integrity(),
                                             "inputAmplitudeVerified": amplitude_matches})
        if missing_required_image:
            message = (f"T06 threshold 0x{code:02X}: RAW CSV and metadata retained, but the required screenshot is missing. "
                       "Capture remains INCOMPLETE; resume to retry this same threshold.")
            marker.write_text(message + "\n", encoding="utf-8")
            self.manifest["lastIncompleteCapture"] = {"code": code, "folder": folder.name,
                "rawDataPreserved": True, "screenshotStatus": capture.get("screenshotStatus"),
                "missingRequiredFiles": ["scope.jpg"], "message": message}
            self.save()
            raise ValueError(message)
        marker.unlink()
        self.manifest["captures"].append({**entry,
                                          **({"supplyMeasurement": self.manifest["supplyMeasurement"]}
                                             if "campaignCondition" in self.manifest else {}),
                                          "window": window,
                                          "inputAmplitudeVerified": amplitude_matches,
                                          "screenshotStatus": capture["screenshotStatus"],
                                          "screenshotFile": capture.get("screenshotFile")})
        self.save()
        rate = window["sampleRateSaPerSecond"]
        same_limited_rate = verified_limited_rate is not None and math.isclose(rate, verified_limited_rate, rel_tol=1e-6)
        self.sampling_limit = ((timebase, depth, rate) if target and window["scopeRateLimited"]
                               and (restored_after_rejection or same_limited_rate) else None)
        self.update_pruning()
        progress("resuming")
        start_scope(scope, on_retry=control_retry)
        time.sleep(SCOPE_SETTLE_SECONDS)
        return assessment, window, amplitude_matches, capture["screenshotStatus"]


def receive(client):
    while True:
        opcode, payload = client.read_frame()
        if opcode == 8:
            raise EOFError("Browser disconnected before the sweep finished")
        if opcode == 9:
            client.send_frame(10, payload)
        elif opcode == 1:
            message = json.loads(payload.decode("utf-8"))
            if isinstance(message, dict):
                return message
            raise ValueError("T06 command must be an object")


def serve_t06(client, bridge, scope_class, generator_class, bridge_build, *, supply_class=None):
    run = None
    total = 0
    locks = ExitStack()
    operation = "receive start command"

    def reply(state, **fields):
        progress = ({"savedPath": str(run.path), "runName": run.run_name,
                     "chipChannel": run.manifest.get("chipChannel", 1),
                     "appliedProbeRatios": applied_probe_ratios(run.manifest),
                     "scopeChannels": channel_signals(run.manifest.get("chipChannel", 1)),
                     "completed": len(run.manifest["captures"]), "total": total,
                     "archiveRequestError": run.manifest.get("archiveRequestError"),
                     "skippedCodeCount": resume_info(run.path, run.manifest)["skippedCodeCount"]} if run else {})
        client.send_json({"type": "t06", "state": state, **CAPABILITIES, **progress, **fields})

    def aborted(message):
        if message.get("type") != "abort":
            return False
        reason = str(message.get("reason") or "Sweep stopped")[:500]
        run.end("aborted", reason)
        reply("aborted", message=reason)
        return True

    try:
        client.connection.settimeout(30)
        command = receive(client)
        preflight_storage(bridge.runs_directory)
        protocol = command.get("protocol")
        selected_channel = chip_channel(command.get("chipChannel", 1))
        batch_context = command.get("batchContext")
        batch_plan = None
        if batch_context is not None:
            if selected_channel != 1:
                raise ValueError("Saved T06 batches only support ASC CH1")
            if not isinstance(batch_context, dict) or set(batch_context) != {"batchId", "jobId"}:
                raise ValueError("Invalid T06 batch context")
            batch_store = BatchStore(bridge.runs_directory)
            _, batch_manifest = batch_store.load(batch_context["batchId"])
            batch_job = batch_store.job(batch_manifest, batch_context["jobId"])
            if command.get("resumeRun") and command["resumeRun"] != batch_job.get("runName"):
                raise ValueError("T06 resume run differs from saved batch job")
        if command.get("type") == "resume-info" and type(protocol) is int and protocol == 8:
            path, manifest = load_checkpoint(bridge.runs_directory, command.get("resumeRun"),
                                             channel=selected_channel if "chipChannel" in command else None)
            if "chipChannel" in command and selected_channel != saved_chip_channel(manifest):
                raise ValueError("Requested ASC channel differs from the saved T06 run")
            if batch_context is not None and manifest.get("batchContext") != batch_context:
                raise ValueError("T06 resume context differs from saved batch run")
            reply("resume-info", **resume_info(path, manifest))
            return
        if command.get("type") != "start" or type(protocol) is not int or protocol not in (5, 6, 7, 8, 9, 10, 11, 12):
            raise ValueError("Expected T06 start protocol 5–12; restart the bridge and refresh the page")
        if protocol == 12 and batch_context is None:
            raise ValueError("T06 protocol 12 requires a saved batch job")
        resuming = protocol == 8
        encoding = threshold_encoding(command)
        if protocol in (10, 11, 12) and encoding != THRESHOLD_ENCODING:
            raise ValueError("T06 protocol 10, 11 or 12 requires the code-times-8mv-v2 threshold encoding")
        if protocol in (11, 12) and command.get("samplingPolicy") != SAMPLING_POLICY:
            raise ValueError("T06 protocol 11 requires the two-cycles-target-points-v1 sampling policy")
        if protocol != 8 and command.get("build") and protocol not in (11, 12):
            raise ValueError("Old T06 page: refresh the page with Ctrl+F5 for protocol 11 dynamic sampling")
        if protocol in (5, 6, 7, 9) and encoding != LEGACY_THRESHOLD_ENCODING:
            raise ValueError("Use T06 protocol 10 for the code-times-8mv-v2 threshold encoding")
        if resuming and not isinstance(command.get("resumeRun"), str):
            raise ValueError("Missing T06 run name to resume")

        for lock in (bridge.scope_control_lock, bridge.generator_control_lock):
            if not lock.acquire(timeout=1):
                raise RuntimeError("Scope or generator is busy")
            locks.callback(lock.release)
        path = manifest = original_capture = None
        if resuming:
            path, manifest = load_checkpoint(bridge.runs_directory, command["resumeRun"])
            selected_channel = saved_chip_channel(manifest)
            if "chipChannel" in command and chip_channel(command["chipChannel"]) != selected_channel:
                raise ValueError("Requested ASC channel differs from the saved T06 run")
            command["chipChannel"] = selected_channel
            if manifest.get("batchContext") != batch_context:
                raise ValueError("T06 batch children must be resumed through their saved batch queue")
            if manifest.get("pruningPolicy") is not None:
                recovered_policy = pruning_policy(manifest["pruningPolicy"])
                recovered_skip = tail_pruning(manifest["settings"], manifest["captures"],
                                              manifest["firstCode"], manifest["lastCode"], recovered_policy)
                if recovered_skip:
                    manifest["pruning"] = {"policy": recovered_policy,
                        **pruning_state(manifest["captures"], recovered_policy), "skippedRanges": [recovered_skip]}
            info = resume_info(path, manifest)
            first_code, last_code, expected_code = (info[key] for key in ("firstCode", "lastCode", "nextCode"))
            total = info["total"]
            if expected_code > last_code:
                run = BaselineRun.resume(path, manifest, bridge_build, str(command.get("build", ""))[:100])
                reply("ready", cycles=CYCLES, nextCode=expected_code,
                      settings=run.settings, signalSlope=run.manifest["signalSlope"], powerControlSupported=True,
                      thresholdEncoding=run.threshold_encoding, samplingPolicySupported=True,
                      samplingPolicy=run.manifest.get("samplingPolicy"), samplingPlan=run.manifest.get("samplingPlan"))
                message = receive(client)
                if aborted(message):
                    return
                if message.get("type") != "finish":
                    raise ValueError("Expected T06 sweep finish")
                run.end("complete")
                reply("complete")
                return
            if manifest["captures"]:
                original_capture = read_json(path / manifest["captures"][-1]["folder"] / "capture.json")
        else:
            first_code, last_code = command.get("startCode"), command.get("endCode")
            minimum_code = 1 if encoding == THRESHOLD_ENCODING and not (
                batch_context is not None and batch_manifest.get("includeZero")) else 0
            if type(first_code) is not int or type(last_code) is not int or not minimum_code <= first_code <= last_code <= 255:
                raise ValueError(f"T06 sweep must be an ascending range of codes {minimum_code}–255")
            total = last_code - first_code + 1
            expected_code = first_code

        setup = manifest if resuming else command
        settings = run_settings(setup.get("settings"))
        require_power = protocol in (9, 10, 11, 12) or "powerLevels" in settings
        chip = chip_readback(command.get("chip"), require_power=require_power, channel=selected_channel)
        if protocol in (9, 10, 11, 12) and "powerLevels" not in settings:
            raise ValueError("T06 power settings are required for protocol 9, 10 or 11")
        if "pwCtrl" in chip and "powerLevels" not in settings:
            settings["powerLevels"] = power_control(chip)["levels"]
        if batch_context is None and not resuming and command.get("pruningPolicy") is not None:
            policy = pruning_policy(command["pruningPolicy"])
            if encoding != THRESHOLD_ENCODING:
                raise ValueError("T06 pruning requires the code-times-8mv-v2 threshold encoding")
            decision = job_pruning(settings, policy)
            if decision["skipCondition"] or first_code > decision["lastAllowedCode"]:
                run = BaselineRun(bridge.runs_directory, command, chip, settings, first_code, last_code, bridge_build)
                run.skip_condition(decision)
                reply("skipped", nextCode=last_code + 1, settings=run.settings,
                      skipReason=run.manifest["skipReason"], skipDecision=decision, pruning=run.manifest["pruning"],
                      message="Condition skipped by the configured engineering peak estimate; no waveform acquired")
                return
        if batch_context is not None:
            batch_plan = validate_batch_child(bridge.runs_directory, batch_context, chip, settings, first_code, last_code)
            expected_scope, expected_generator = batch_plan["batch"]["scope"], batch_plan["batch"]["generator"]
            if setup.get("scope") != expected_scope or setup.get("generator") != expected_generator:
                raise ValueError("Batch instrument settings differ from the saved plan")
            batch_policy = batch_plan["batch"].get("pruningPolicy")
            if resuming and manifest.get("pruningPolicy") != batch_policy:
                raise ValueError("Batch pruning policy differs from the saved child run")
            if batch_policy is not None:
                command["pruningPolicy"] = batch_policy
                bounds = job_pruning(settings, batch_policy)
                if bounds["skipCondition"] and batch_plan["job"].get("voltagePruningEnabled", True):
                    raise ValueError("Batch condition is excluded by the configured voltage estimate")
            if batch_plan["batch"].get("campaign", {}).get("enabled"):
                if supply_class is None or not batch_plan["job"].get("supplyReadback"):
                    raise ValueError("Prepare the campaign supply condition before starting or resuming acquisition")
                if not bridge.supply_control_lock.acquire(timeout=1):
                    raise RuntimeError("Supply is busy")
                locks.callback(bridge.supply_control_lock.release)
                campaign = batch_plan["batch"]["campaign"]
                mapping = campaign["supply"]
                expected_supply = batch_plan["job"]["supplyReadback"]
                initial_supply = batch_plan["batch"]["initialSupply"]["settings"]

                def read_campaign_supply(*, on_retry=None):
                    readback = retry_instrument_read(
                        lambda: supply_class(mapping["ip"], mapping["port"]).configure(
                            {"type": "read", "channel": mapping["channel"]}),
                        operation=f"SPD3303X CH{mapping['channel']} supply read at {mapping['ip']}:{mapping['port']}",
                        on_retry=on_retry)
                    verify_supply(readback, mapping, initial_supply, expected_supply["targetVoltage"])
                    measurement = validate_supply_measurement(readback.get("measurement"), mapping["channel"])
                    return {"supplyReadback": {**{key: value for key, value in readback.items() if key != "measurement"},
                                                "mapping": mapping, "targetVoltage": expected_supply["targetVoltage"],
                                                "readbackKind": "programmed-setpoints"},
                            "supplyMeasurement": measurement}

                command["campaignCondition"] = {key: batch_plan["job"].get(key)
                    for key in ("phase", "supplyAction", "powerAction", "diagnosticCondition")}
                command["campaignCondition"]["phase"] = command["campaignCondition"].get("phase") or "waveform"
                supply_snapshot = read_campaign_supply()
                command.update(supply_snapshot)
        scope_config = setup.get("scope")
        scope_address = instrument_address(scope_config)
        scope_channels, trigger_options = read_scope_options(scope_config)
        requested_depth = setup.get("requestedScopeMemoryDepth", scope_config.get("memoryDepth", DEFAULT_MEMORY_DEPTH))
        if type(requested_depth) is not int or requested_depth not in MEMORY_DEPTHS:
            raise ValueError("T06 scope memory depth must be 10000, 100000, or 1000000 points")
        strict_sampling = setup.get("samplingPolicy") == SAMPLING_POLICY
        generator_config = setup.get("generator")
        generator_address = instrument_address(generator_config)
        channel, load = (generator_config.get(key) for key in ("channel", "load"))
        if type(channel) is not int or channel not in (1, 2) or load not in ("INF", "50"):
            raise ValueError("Invalid DG4102 channel or load")

        original_generator = None
        if resuming:
            initial_chip = chip_readback(manifest.get("initialChip"), channel=selected_channel)
            original = configured_chip(initial_chip, {k: v for k, v in settings.items() if k != "powerLevels"})
            target = configured_chip(chip, settings)
            fixed_target = {key: value for key, value in target.items() if key != "pwCtrl"}
            fixed_original = {key: value for key, value in original.items() if key != "pwCtrl"}
            if fixed_target != {**fixed_original, "ch1Ctrl": (chip["ch1Ctrl"] & 0xff00) | (original["ch1Ctrl"] & 0xff)}:
                raise ValueError("Current chip fixed settings differ from the original T06 run")
            reference_power = manifest.get("configuredChip", {}).get("pwCtrl", initial_chip.get("pwCtrl"))
            if (reference_power is not None
                    and (chip.get("pwCtrl", reference_power) & ~POWER_MASK) != (reference_power & ~POWER_MASK)):
                raise ValueError("PW_CTRL reserved bit differs from the original T06 run")
            stored_depth = manifest.get("scopeMemoryDepth")
            stored_timebase = manifest.get("scopeTimebaseSeconds")
            if (stored_depth is not None and (type(stored_depth) is not int or stored_depth not in MEMORY_DEPTHS)
                    or stored_timebase is not None and (type(stored_timebase) not in (int, float)
                                                         or not math.isfinite(stored_timebase) or stored_timebase <= 0)):
                raise ValueError("Invalid saved T06 oscilloscope memory depth or timebase")
            original_generator = manifest.get("generatorReadback")
            run = BaselineRun.resume(path, manifest, bridge_build, str(command.get("build", ""))[:100])
            if "powerLevels" in settings and "powerLevels" not in run.settings:
                run.settings = {**run.settings, "powerLevels": settings["powerLevels"]}
                run.manifest["settings"] = run.settings
                run.manifest["resumes"][-1]["powerRecordedFromThisResume"] = True
        else:
            run = BaselineRun(bridge.runs_directory, command, chip, settings, first_code, last_code, bridge_build)
            if batch_context is not None:
                register_batch_child(bridge.runs_directory, batch_context, run.run_name)
        run.manifest["requestedScopeMemoryDepth"] = requested_depth
        if command.get("campaignCondition") is not None:
            run.manifest["campaignCondition"] = command["campaignCondition"]
            run.manifest["supplyReadback"] = command["supplyReadback"]
            run.manifest["supplyMeasurement"] = command["supplyMeasurement"]
        run.save()
        reply("preparing")
        scope = scope_class(*scope_address)
        def setup_control_retry(**fields):
            run.manifest.setdefault("controlRetries", []).append({"at": datetime.now(RUN_TIMEZONE).isoformat(), **fields})
            run.save()
            reply("preparing", phase="retrying-control", **fields)
        operation = "resume scope identity/status/sample-rate precheck"
        if original_capture and scope_control(scope, {"type": "acquisition-read"}, on_retry=setup_control_retry)["acquisition"]["identity"] != original_capture["scope"].get("identity"):
            raise ValueError("Oscilloscope identity differs from the original T06 run")
        operation = "prepare and verify generator"
        with closing(generator_class(*generator_address)) as generator:
            if original_generator and generator.snapshot()["identity"] != original_generator.get("identity"):
                raise ValueError("Signal generator identity differs from the original T06 run")
            prepared = prepare_source(generator, channel, load, settings)
        prepared_channel = prepared["channels"][channel - 1]
        frequency = prepared_channel["frequencyHz"]
        level = trigger_options["levelVolts"]
        automatic = level is None
        if automatic:
            level = -scope_channels[trigger_options["sourceChannel"] - 1]["offsetVolts"]
        timebase = run.manifest.get("scopeTimebaseSeconds") or scope_timebase(frequency)
        operation = "configure and verify scope settings"
        scope_settings = verified_scope_settings(scope, {"type": "t06-setup", "timebaseSeconds": timebase,
                                                        **({"vernierTimebase": True} if strict_sampling else {}),
                                                        "channels": scope_channels,
                                                        "trigger": {**trigger_options, "levelVolts": level}})
        if scope_settings["enabledChannels"] != list(CHANNELS):
            raise ValueError(f"Enable scope CH1–CH4 for AIN{selected_channel}P/N and AIN{selected_channel}UP/DP. The scope did not enable all four channels.")
        scope_settings["trigger"]["levelSource"] = "display-center" if automatic else "manual"
        timebase = scope_settings["timebaseSeconds"]
        run.manifest.update(generatorReadback=prepared, scopeTimebaseSeconds=timebase, scopeReadback=scope_settings,
                            signalSlope=signal_slopes(run.settings, prepared))
        if run.manifest.get("samplingPolicy") == SAMPLING_POLICY:
            run.manifest["samplingPlan"] = sampling_plan(frequency, requested_depth)
        run.save()

        acquisition_budget = 2 * capture_wait(2.5 * timebase, frequency) + SCOPE_SETTLE_SECONDS
        reply("ready", cycles=CYCLES, nextCode=expected_code,
              settings=run.settings, signalSlope=run.manifest["signalSlope"],
              thresholdEncoding=run.threshold_encoding,
              samplingPolicySupported=True, samplingPolicy=run.manifest.get("samplingPolicy"),
              samplingPlan=run.manifest.get("samplingPlan"),
              powerControlSupported=True,
              powerWriteAllowed=bool(batch_plan and batch_plan["job"].get("phase") in ("power-single", "power-all")),
              pruning=run.manifest.get("pruning"),
              captureTimeoutMs=120000 + math.ceil(acquisition_budget * 1000))
        message = receive(client)
        if aborted(message):
            return
        if message.get("type") != "configure-chip":
            raise ValueError("Expected T06 chip configuration readback")
        actual = chip_readback(message, require_power="pwCtrl" in chip, channel=selected_channel)
        if batch_plan is not None:
            check_job_chip(batch_plan["batch"]["fixedChip"], actual, batch_plan["job"], configured=True)
        if actual != configured_chip(chip, settings):
            raise ValueError("PGA, VRH or power readback mismatched, or unrelated chip settings changed")
        chip = actual
        if "pwCtrl" in chip:
            run.manifest["powerControl"] = power_control(chip)
        if not resuming or "configuredChip" not in run.manifest:
            run.manifest["configuredChip"] = chip
        elif "pwCtrl" in chip and "pwCtrl" not in run.manifest["configuredChip"]:
            run.manifest["configuredChip"]["pwCtrl"] = chip["pwCtrl"]
        run.save()

        operation = "enable and verify generator output"
        with closing(generator_class(*generator_address)) as generator:
            before_output = verified_source(generator, channel, load, settings, False)
            if before_output["channels"][channel - 1] != prepared_channel:
                raise ValueError("DG4102 settings changed during T06 setup")
            generator.set_output(channel, True)
            source = verified_source(generator, channel, load, settings, True)
        active_channel = source["channels"][channel - 1]
        if {**active_channel, "output": prepared_channel["output"]} != prepared_channel:
            raise ValueError("DG4102 settings changed while enabling the output")
        run.manifest["generatorReadback"] = source
        run.manifest["signalSlope"] = signal_slopes(run.settings, source)
        run.save()

        def instrument_read_retry(**fields):
            run.manifest.setdefault("instrumentReadRetries", []).append({
                "at": datetime.now(RUN_TIMEZONE).isoformat(), "code": expected_code, **fields})
            run.save()
            progress("retrying-read", **fields)

        def read_source():
            if command.get("campaignCondition") is not None:
                supply_snapshot = read_campaign_supply(on_retry=instrument_read_retry)
                run.manifest.update(supply_snapshot)
                # capture_stopped calls this immediately after pausing the scope.
                # Keep measured output separate from setpoints and associate the
                # fresh reading with this capture in the run manifest.
                run.save()
            def read_generator():
                with closing(generator_class(*generator_address)) as generator:
                    return verified_source(generator, channel, load, settings, True)
            snapshot = retry_instrument_read(
                read_generator,
                operation=f"DG4102 generator read at {generator_address[0]}:{generator_address[1]}",
                on_retry=instrument_read_retry)
            if snapshot["channels"][channel - 1] != active_channel:
                raise ValueError("DG4102 configuration changed during the sweep")
            return snapshot

        reply("configured", settings=run.settings, signalSlope=run.manifest["signalSlope"])
        while True:
            message = receive(client)
            action = message.get("type")
            if aborted(message):
                return
            if action == "finish" and expected_code > last_code:
                run.end("complete")
                reply("complete")
                return
            if (action != "capture" or expected_code > last_code or type(message.get("code")) is not int
                    or message["code"] != expected_code):
                raise ValueError(f"Unexpected T06 command; next code is {expected_code}")
            actual = chip_readback(message, require_power="pwCtrl" in chip, channel=selected_channel)
            if batch_plan is not None:
                check_job_chip(batch_plan["batch"]["fixedChip"], actual, batch_plan["job"], configured=True)
            expected = {**chip, "ch1Ctrl": (expected_code << 8) | (chip["ch1Ctrl"] & 0xff)}
            if actual != expected:
                raise ValueError("Chip threshold or fixed register settings do not match the T06 readback")
            def progress(phase, **fields):
                if command.get("campaignCondition") is not None:
                    fields.setdefault("supplyMeasurement", run.manifest.get("supplyMeasurement"))
                reply("capture-progress", phase=phase, code=expected_code, **fields)

            operation = f"capture threshold 0x{expected_code:02X}"
            assessment, window, amplitude_matches, screenshot_status = run.capture(
                scope, read_source, expected_code, actual, frequency, progress)
            following_code = resume_info(run.path, run.manifest)["nextCode"]
            reply("saved", code=expected_code, assessment=assessment, window=window,
                  inputAmplitudeVerified=amplitude_matches, screenshotStatus=screenshot_status,
                  signalSlope=assessment["signalSlope"], nextCode=following_code,
                  pulseCounts=run.manifest["captures"][-1].get("pulseCounts"), pruning=run.manifest.get("pruning"),
                  **({"supplyMeasurement": run.manifest.get("supplyMeasurement")}
                     if command.get("campaignCondition") is not None else {}))
            expected_code = following_code
    except (OSError, EOFError, RuntimeError, ValueError) as error:
        message = str(error) or type(error).__name__
        if message == "timed out":
            message = f"T06 {operation}: timed out"
        logging.warning("T06 sweep ended: %s", message, exc_info=True)
        if run is not None and run.manifest["status"] == "running":
            try:
                run.manifest["lastFailure"] = {"at": datetime.now(RUN_TIMEZONE).isoformat(),
                    "operation": operation, "errorType": type(error).__name__, "message": message,
                    "nextCode": resume_info(run.path, run.manifest)["nextCode"]}
                run.end("failed", message)
            except OSError:
                logging.exception("Could not persist T06 failure details")
        try:
            reply("error", message=message)
        except OSError:
            pass
    finally:
        locks.close()
        client.close()
