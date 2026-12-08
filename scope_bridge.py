#!/usr/bin/env python3
"""Local WebSocket bridge for RIGOL video, screenshots, and SCPI controls."""

from __future__ import annotations

import argparse
import base64
from asc_test.analysis.pulse_analysis import analyze_capture, recorded_threshold_mv
from asc_test.analysis.latency_analysis import analyze_latency
from asc_test.automation.t06_baseline import T06_RETRY_CHUNK_POINTS, WaveformReadError, ScopeControlError, serve_t06
from asc_test.automation.t06_batch import serve_t06_batch
from asc_test.automation.quiet_noise import serve_quiet_noise
from asc_test.automation.generator_sweep import serve_generator_sweep
from asc_test.automation.t06_supply_campaign import prepare_campaign_job
from asc_test.automation.t06_cooldown import cooldown_command
from asc_test.automation.threshold_encoding import threshold_encoding, threshold_millivolts
from asc_test.storage.save_policy import capture_save_policy
from asc_test.storage.run_storage import (configure_storage, create_manual_path, is_managed, iter_runs,
                         resolve_id, request_archive, preflight_storage)
import hashlib
import heapq
import hmac
import ipaddress
import json
import logging
import math
import re
import os
import socket
import ssl
import struct
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import ParseResult, parse_qs, urlsplit


WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
BRIDGE_BUILD = "20261203-vdiff-explicit-timebase"
DEFAULT_SCOPE_IP = "192.168.110.10"
DEFAULT_SCOPE_PORT = 5025
DEFAULT_GENERATOR_PORT = 5555
DEFAULT_VIDEO_PORT = 9001
DEFAULT_BRIDGE_PORT = 8765
DEFAULT_INTERVAL_MS = 1000
CAPTURE_CHUNK_POINTS = 10000
CAPTURE_CHUNK_ATTEMPTS = 6  # Total attempts, including the initial read (was 3).
CAPTURE_SCREENSHOT_ATTEMPTS = 6
SCOPE_CONFIG_VERIFY_ATTEMPTS = 6
CAPTURE_WAVEFORM_RESPONSE_TIMEOUT_SECONDS = 8.0
MAX_CAPTURE_POINTS = 500000000
DEFAULT_ARCHIVE_DIRECTORY = Path(__file__).resolve().parent / "runs"
DEFAULT_RUNS_DIRECTORY = Path("E:/runs")
DEFAULT_STORAGE_CONFIGURATION = Path(__file__).resolve().parent / "storage-config.json"


def storage_maintenance_block(source_root, configuration=DEFAULT_STORAGE_CONFIGURATION):
    """Read the local maintenance latch before touching the external volume."""
    if os.path.normcase(os.path.abspath(source_root)) != os.path.normcase(os.path.abspath(DEFAULT_RUNS_DIRECTORY)):
        return None
    try:
        config = json.loads(Path(configuration).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    maintenance = config.get("maintenance") if isinstance(config, dict) else None
    if isinstance(maintenance, dict) and maintenance.get("blocked") is True:
        return {"blocked": True, "reason": str(maintenance.get("reason") or "External storage is blocked for maintenance")[:2000],
                "since": maintenance.get("since")}
    return None


def validate_startup_storage(source_root, archive_root, configuration=DEFAULT_STORAGE_CONFIGURATION):
    """Validate default external storage without initializing or rebinding a drive."""
    source_root, archive_root = Path(os.path.abspath(source_root)), Path(os.path.abspath(archive_root))
    if os.path.normcase(str(source_root)) != os.path.normcase(os.path.abspath(DEFAULT_RUNS_DIRECTORY)):
        if is_managed(source_root):
            preflight_storage(source_root)
        return
    try:
        expected = json.loads(Path(configuration).read_text(encoding="utf-8-sig"))
        maintenance = expected.get("maintenance") if isinstance(expected, dict) else None
        if isinstance(maintenance, dict) and maintenance.get("blocked") is True:
            raise OSError("External storage is blocked for maintenance: " + str(maintenance.get("reason") or "Storage requires inspection"))
        if (not isinstance(expected, dict) or expected.get("layoutVersion") != 1
                or Path(expected["sourceRoot"]).resolve() != source_root
                or Path(expected["archiveRoot"]).resolve() != archive_root
                or not isinstance(expected.get("volumeSerialNumber"), str)
                or not re.fullmatch(r"[0-9A-Fa-f]{8}", expected["volumeSerialNumber"])):
            raise ValueError("Project storage configuration is missing a valid source drive identity")
        if not source_root.is_dir() or not is_managed(source_root):
            raise OSError("Configured external source drive or its storage configuration is missing")
        actual = json.loads((source_root / ".storage-config.json").read_text(encoding="utf-8-sig"))
        if (actual.get("volumeSerialNumber") != expected["volumeSerialNumber"]
                or Path(actual["archiveRoot"]).resolve() != archive_root):
            raise OSError("External source drive differs from the project's recorded storage configuration")
        preflight_storage(source_root)
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise SystemExit(f"Source storage validation failed: {error}. Reconnect the configured data drive; do not initialize a replacement drive.") from error


def initialize_storage_for_service(source_root, archive_root):
    """Keep control/health available while capture preflight remains fail closed."""
    try:
        validate_startup_storage(source_root, archive_root)
    except (SystemExit, OSError, ValueError) as error:
        logging.warning("Bridge service will remain available with saving blocked: %s", error)
        return False
    return True


def storage_health(source_root, archive_root=DEFAULT_ARCHIVE_DIRECTORY, configuration=DEFAULT_STORAGE_CONFIGURATION):
    """Return compact source availability and recent local archive states."""
    source_root = Path(source_root)
    result = {"sourceRoot": str(source_root), "archiveRoot": str(archive_root),
              "archiveTrigger": "after-complete",
              "groupedStorage": False, "sourceAvailable": False,
              "archiveAvailable": False, "archiveStatuses": []}
    maintenance = storage_maintenance_block(source_root, configuration)
    if maintenance:
        result.update(storageStatus="blocked", maintenance=maintenance, sourceError=maintenance["reason"])
        return result
    try:
        result["groupedStorage"] = is_managed(source_root)
        if result["groupedStorage"]:
            config = json.loads((source_root / ".storage-config.json").read_text(encoding="utf-8-sig"))
            archive_root = Path(config["archiveRoot"])
            result["archiveRoot"] = str(archive_root)
            preflight_storage(source_root)
        elif not source_root.is_dir():
            raise OSError("Source storage directory is unavailable")
        result["sourceAvailable"] = True
    except (OSError, ValueError, KeyError, TypeError) as error:
        result["sourceError"] = str(error)
    try:
        candidates = []
        if Path(archive_root).is_dir():
            result["archiveAvailable"] = True
            with os.scandir(archive_root) as entries:
                for entry in entries:
                    if entry.is_dir(follow_symlinks=False):
                        path = Path(entry.path) / ".archive-status.json"
                        if path.is_file() and not path.is_symlink():
                            candidates.append((path.stat().st_mtime_ns, str(path)))
        else:
            result["archiveError"] = "Local archive directory is unavailable"
        for _, filename in heapq.nlargest(10, candidates):
            path = Path(filename)
            try:
                if path.stat().st_size > 65536:
                    raise ValueError("Archive status exceeds supported size")
                status = json.loads(path.read_text(encoding="utf-8-sig"))
                if not isinstance(status, dict):
                    raise ValueError("Invalid archive status")
                fields = ("state", "updatedAt", "verified", "retryPending", "filesProcessed",
                          "bytesProcessed", "sourceBytes", "archiveBytes", "error")
                result["archiveStatuses"].append({"campaign": path.parent.name,
                    **{key: status[key] for key in fields if key in status}})
            except (OSError, ValueError) as error:
                result["archiveStatuses"].append({"campaign": path.parent.name, "state": "error", "error": str(error)})
    except OSError as error:
        result["archiveError"] = str(error)
    archive_failures = any(item.get("state") == "error" for item in result["archiveStatuses"])
    result["storageStatus"] = ("ok" if result["sourceAvailable"] and result["archiveAvailable"]
                               and not result.get("archiveError") and not archive_failures else "degraded")
    return result


def latest_assessable_run(root: Path) -> str:
    """Choose the newest complete run with a numeric mV target and required CSVs."""
    candidates = []
    if root.is_dir():
        for base_name, directory in iter_runs(root, kind="manual"):
            if (not directory.is_dir() or directory.is_symlink()
                    or recorded_threshold_mv(base_name) is None):
                continue
            metadata_path = directory / f"{base_name}.json"
            if (directory / "INCOMPLETE.txt").exists() or not metadata_path.is_file():
                continue
            if any(not (directory / f"{base_name}_CH{ch}.csv").is_file()
                   for ch in (1, 2, 3, 4)):
                continue
            try:
                metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                if not isinstance(metadata, dict) or metadata.get("complete") is not True:
                    continue
                if recorded_threshold_mv(base_name) != recorded_threshold_mv(
                        f"{metadata.get('threshold')}_{metadata.get('trial')}"):
                    continue
                saved_at = metadata.get("savedAt")
                if isinstance(saved_at, bool) or not isinstance(saved_at, (int, float)) or not math.isfinite(saved_at):
                    saved_at = metadata_path.stat().st_mtime
                candidates.append((saved_at, base_name))
            except (OSError, ValueError, TypeError):
                continue
    if not candidates:
        raise ValueError("No complete saved run with a numeric mV folder name and CH1/CH2/CH3/CH4 CSVs was found")
    return max(candidates)[1]


def recv_exact(stream: object, length: int, *, deadline: float | None = None) -> bytes:
    data = bytearray()
    while len(data) < length:
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("SCPI screenshot deadline elapsed")
            stream.settimeout(remaining)
        chunk = stream.recv(length - len(data))
        if not chunk:
            raise ConnectionError("SCPI connection closed before the response completed")
        data.extend(chunk)
    return bytes(data)


def read_exact(stream: object, length: int) -> bytes:
    data = bytearray()
    while len(data) < length:
        chunk = stream.read(length - len(data))
        if not chunk:
            raise ConnectionError("WebSocket connection closed")
        data.extend(chunk)
    return bytes(data)


def read_tmc_block(stream: object, max_bytes: int = 32 * 1024 * 1024, *, deadline: float | None = None) -> bytes:
    header = bytearray()
    while True:
        byte = recv_exact(stream, 1, deadline=deadline)
        header.extend(byte)
        if byte == b"#":
            break
        if len(header) > 256:
            raise ValueError("SCPI binary response did not start with a TMC block")

    count_digit = recv_exact(stream, 1, deadline=deadline)
    if not count_digit.isdigit():
        raise ValueError("Invalid TMC length digit")
    count_digits = int(count_digit)
    if count_digits < 1 or count_digits > 9:
        raise ValueError("Invalid TMC length width")

    length_text = recv_exact(stream, count_digits, deadline=deadline)
    if not length_text.isdigit():
        raise ValueError("Invalid TMC payload length")
    payload_length = int(length_text)
    if payload_length < 1 or payload_length > max_bytes:
        raise ValueError(f"Invalid TMC payload size: {payload_length}")

    return recv_exact(stream, payload_length, deadline=deadline)


class RigolScope:
    def __init__(self, ip: str, port: int, timeout_s: float = 4.0) -> None:
        self.ip = ip
        self.port = port
        self.timeout_s = timeout_s

    @staticmethod
    def prepare_transfer(connection) -> None:
        # Screenshots and ASCII blocks exceed Windows' default 64 KiB receive
        # buffer. Give the instrument ample receive-window space up front.
        connection.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
        connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    def capture_image(self, *, timeout_s: float | None = None) -> bytes:
        deadline = None if timeout_s is None else time.monotonic() + timeout_s
        with socket.create_connection((self.ip, self.port), timeout=self.timeout_s if timeout_s is None else timeout_s) as connection:
            self.prepare_transfer(connection)
            remaining = self.timeout_s if deadline is None else deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("SCPI screenshot deadline elapsed")
            connection.settimeout(remaining)
            connection.sendall(b":DISPlay:DATA? JPG\n")
            image = read_tmc_block(connection, deadline=deadline)
        if not image.startswith(b"\xff\xd8\xff"):
            raise ValueError("The oscilloscope response is not a JPEG screenshot")
        return image

    def capture_stopped(self, emit=None, generator_reader=None, require_latency_inputs=False, *,
                        point_window=None, include_screenshot=True, require_already_stopped=False,
                        screenshot_attempts=CAPTURE_SCREENSHOT_ATTEMPTS, screenshot_timeout_s=None,
                        adaptive_chunks=False, initial_chunk_points=None, retry_progress=None) -> dict:
        """Stream stored analog samples without restarting acquisition."""
        # Deep records can take minutes or hours. Bound each I/O and the overall
        # operation, while keeping memory proportional to one transfer chunk.
        deadline = time.monotonic() + 24 * 60 * 60
        emit = emit or (lambda _event: None)
        warnings = []
        last_command = 'connecting to oscilloscope'
        transport_failed = False
        response_stage = ""
        with ExitStack() as resources:
            try:
                connection = resources.enter_context(socket.create_connection((self.ip, self.port), timeout=self.timeout_s))
                self.prepare_transfer(connection)
                capture_reader = connection.makefile("rb")
            except (OSError, EOFError) as error:
                error_type = WaveformReadError if adaptive_chunks else ConnectionError
                raise error_type(f"SCPI capture connection failed: {str(error) or error.__class__.__name__}") from error
            def timeout() -> None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Scope capture timed out; the scope may remain stopped")
                connection.settimeout(min(30.0, remaining))

            with capture_reader as reader:
                def send(command: str) -> None:
                    nonlocal last_command, transport_failed
                    last_command = command
                    try:
                        timeout()
                        connection.sendall(f"{command}\n".encode("ascii"))
                    except (OSError, EOFError) as error:
                        transport_failed = True
                        error_type = WaveformReadError if adaptive_chunks else ConnectionError
                        raise error_type(f"SCPI send failed at {command}: {str(error) or error.__class__.__name__}") from error

                def response(max_bytes: int = 4 * 1024 * 1024, io_timeout_s: float = 30.0) -> bytes:
                    nonlocal response_stage
                    response_deadline = min(deadline, time.monotonic() + io_timeout_s)

                    def await_bytes():
                        limit = response_deadline if adaptive_chunks else deadline
                        remaining = limit - time.monotonic()
                        if remaining <= 0:
                            raise TimeoutError("response deadline elapsed")
                        connection.settimeout(min(io_timeout_s, remaining))

                    for _ in range(4):
                        response_stage = "response header"
                        await_bytes()
                        first = read_exact(reader, 1)
                        if first in (b"\r", b"\n"):
                            continue
                        if first == b"#":
                            response_stage = "TMC length"
                            await_bytes()
                            width = read_exact(reader, 1)
                            if width not in b"123456789":
                                raise ValueError("Invalid capture TMC header")
                            await_bytes()
                            length_text = read_exact(reader, int(width))
                            if not length_text.isdigit() or not 1 <= int(length_text) <= max_bytes:
                                raise ValueError("Invalid capture payload length")
                            payload_length = int(length_text)
                            payload = bytearray()
                            while len(payload) < payload_length:
                                response_stage = f"TMC payload ({len(payload)}/{payload_length} bytes)"
                                await_bytes()
                                part = reader.read1(min(65536, payload_length - len(payload)))
                                if not part:
                                    raise ConnectionError("Incomplete capture block")
                                payload.extend(part)
                            response_stage = f"TMC terminator after {payload_length} bytes"
                            await_bytes()
                            ending = read_exact(reader, 1)
                            if ending == b"\r":
                                await_bytes()
                                ending = read_exact(reader, 1)
                            if ending != b"\n":
                                raise ValueError("Invalid capture response terminator")
                            return bytes(payload)
                        response_stage = "ASCII response body"
                        await_bytes()
                        line = first + reader.readline(max_bytes)
                        if len(line) > max_bytes or not line.endswith(b"\n"):
                            raise ValueError("Capture response is too large or incomplete")
                        return line.strip()
                    raise ValueError("Empty scope capture response")

                def query(command: str) -> str:
                    nonlocal transport_failed
                    send(command)
                    try:
                        return response(65536).decode("ascii").strip()
                    except (OSError, EOFError) as error:
                        transport_failed = True
                        error_type = WaveformReadError if adaptive_chunks else ConnectionError
                        raise error_type(f"SCPI response failed at {command}: {str(error) or error.__class__.__name__}") from error

                identity = query("*IDN?")
                identity_parts = identity.upper().split(",")
                if len(identity_parts) < 2 or "RIGOL" not in identity_parts[0] or identity_parts[1].replace(" ", "") != "MHO5054":
                    raise ValueError(f"Expected RIGOL MHO5054, received: {identity}")
                initial_status = query(":TRIGger:STATus?").upper()
                if initial_status not in ("TD", "WAIT", "RUN", "AUTO", "STOP"):
                    raise ValueError(f"Invalid scope trigger status: {initial_status}")
                was_stopped = initial_status == "STOP"
                if not was_stopped:
                    if require_already_stopped:
                        raise RuntimeError("Scope resumed after pause; cannot verify the captured record")
                    send(":STOP")
                    if query("*OPC?") != "1":
                        raise RuntimeError("Scope did not confirm stop completion")
                for _ in range(20):
                    if query(":TRIGger:STATus?").upper() == "STOP":
                        break
                    time.sleep(0.05)
                else:
                    raise RuntimeError("Scope is not stopped; waveform export aborted")
                captured_at = time.time()
                generator_snapshot = generator_reader() if generator_reader is not None else None
                if generator_snapshot is not None and generator_snapshot["status"] != "ok":
                    warnings.append(f"Generator configuration readback failed: {generator_snapshot['error']}")
                if require_latency_inputs and (generator_snapshot is None or generator_snapshot["status"] != "ok"):
                    raise ValueError("Latency capture requires verified generator frequency and amplitude readback")
                if require_latency_inputs:
                    selected = generator_snapshot.get("selectedChannel")
                    source = next((entry for entry in generator_snapshot["channels"] if entry["channel"] == selected), None)
                    if source is None or source["output"] not in ("ON", "1") or not source["waveform"].startswith(("SQU", "PULS")):
                        raise ValueError("Latency capture needs the selected generator channel ON with square/pulse output")
                    amplitude = source.get("amplitudeVpp")
                    if source.get("amplitudeUnit") != "VPP" or type(amplitude) not in (int, float) or not math.isfinite(amplitude):
                        raise ValueError("Latency capture needs generator amplitude in Vpp")
                enabled = []
                for channel in range(1, 5):
                    displayed = query(f":CHANnel{channel}:DISPlay?").upper()
                    if displayed in ("1", "ON"):
                        enabled.append(channel)
                    elif displayed not in ("0", "OFF"):
                        raise ValueError(f"Invalid CH{channel} display state: {displayed}")
                if not enabled:
                    raise ValueError("No analog channels are enabled; enable a scope channel before saving")
                if require_latency_inputs and enabled != [1, 2, 3, 4]:
                    raise ValueError("Latency capture requires all four scope channels enabled")
                depth_value = float(query(":ACQuire:MDEPth?"))
                if not math.isfinite(depth_value) or not depth_value.is_integer() or not 1 <= depth_value <= MAX_CAPTURE_POINTS:
                    raise ValueError("Cannot determine the full acquired memory depth; export aborted")
                memory_depth = int(depth_value)
                sample_rate = self.setting_number(float(query(":ACQuire:SRATe?")), "Sample rate", positive=True)
                acquisition_type = query(":ACQuire:TYPE?")
                timebase = self.setting_number(float(query(":TIMebase:MAIN:SCALe?")), "Timebase", positive=True)
                # A display request occasionally stalls on this firmware. Keep
                # its binary response on a separate short-lived connection so a
                # timed-out screenshot cannot poison the waveform reader.
                screenshot = None
                for attempt in range(screenshot_attempts if include_screenshot else 0):
                    try:
                        screenshot = self.capture_image(timeout_s=screenshot_timeout_s)
                        break
                    except (OSError, ValueError, EOFError) as error:
                        if attempt + 1 == screenshot_attempts:
                            attempts = "one attempt" if screenshot_attempts == 1 else f"{screenshot_attempts} fresh connections"
                            warning = (f"Screenshot missing: SCPI :DISPlay:DATA? JPG failed after {attempts}: "
                                       f"{str(error) or error.__class__.__name__}")
                            warnings.append(warning)
                            logging.warning("%s; continuing full-memory CSV export", warning)
                            break
                        logging.warning('Scope screenshot attempt %d/%d failed: %s; retrying on a fresh connection',
                                        attempt + 1, screenshot_attempts, error)
                        time.sleep(0.1)
                previous = {}
                for field in ("SOURce", "MODE", "FORMat", "STARt", "STOP", "POINts"):
                    previous[field] = query(f":WAVeform:{field}?")
                channels = []
                capture = {
                    "identity": identity, "ip": self.ip, "capturedAt": captured_at,
                    "wasStopped": was_stopped, "triggerStatusBefore": initial_status,
                    "timebaseSeconds": timebase, "mode": "raw", "memoryDepth": memory_depth,
                    "sampleRate": sample_rate, "acquisitionType": acquisition_type,
                    "enabledChannels": enabled, "channels": channels, "warnings": warnings,
                    "dataFormat": "SCPI RAW ASCII voltages", "chunkPoints": initial_chunk_points or CAPTURE_CHUNK_POINTS,
                }
                if generator_snapshot is not None:
                    capture["generator"] = generator_snapshot
                try:
                    send(f":WAVeform:SOURce CHANnel{enabled[0]}")
                    # MHO5054 retains the former RAW window after memory depth
                    # is reduced, and silently ignores START/STOP outside the
                    # new record. Reset only the readout mode, never acquisition.
                    send(":WAVeform:MODE NORM")
                    send(":WAVeform:MODE RAW")
                    send(":WAVeform:FORMat ASCii")
                    if query(":WAVeform:MODE?").upper() != "RAW" or query(":WAVeform:FORMat?").upper() not in ("ASC", "ASCII"):
                        raise ValueError("Scope did not accept RAW ASCII memory export")
                    capture["screenshotStatus"] = ("saved" if screenshot is not None else
                                                   "missing" if include_screenshot else "skipped")
                    start_capture = {**capture}
                    if screenshot is not None:
                        start_capture["screenshotJpeg"] = base64.b64encode(screenshot).decode("ascii")
                    emit({"state": "capture-start", "capture": start_capture})
                    chunk_points = capture["chunkPoints"]
                    for channel in enabled:
                        send(f":WAVeform:SOURce CHANnel{channel}")
                        send(":WAVeform:STARt 1")
                        send(f":WAVeform:POINts {memory_depth}")
                        send(f":WAVeform:STOP {memory_depth}")
                        if float(query(":WAVeform:POINts?")) != memory_depth:
                            raise ValueError(f"CH{channel} did not accept the full memory point count; no truncated export allowed")
                        text = query(":WAVeform:PREamble?")
                        preamble = [float(value) for value in text.split(",")]
                        if len(preamble) != 10 or not all(math.isfinite(value) for value in preamble):
                            raise ValueError(f"Invalid CH{channel} waveform preamble")
                        if preamble[0] != 2 or preamble[1] != 2 or preamble[2] != memory_depth or preamble[4] <= 0:
                            raise ValueError(f"CH{channel} RAW preamble does not cover the full memory; export aborted")
                        info = {
                            "channel": channel, "points": memory_depth, "preamble": preamble,
                            "xIncrement": preamble[4], "xOrigin": preamble[5], "xReference": preamble[6],
                            "scaleVolts": self.setting_number(float(query(f":CHANnel{channel}:SCALe?")), "Scale", positive=True),
                            "offsetVolts": self.setting_number(float(query(f":CHANnel{channel}:OFFSet?")), "Offset"),
                        }
                        first_point, last_point = point_window(info) if point_window else (1, memory_depth)
                        if not 1 <= first_point <= last_point <= memory_depth:
                            raise ValueError(f"Invalid CH{channel} waveform export window")
                        emit({"state": "capture-channel", "channel": info})
                        start = first_point
                        while start <= last_point:
                            for attempt in range(CAPTURE_CHUNK_ATTEMPTS):
                                if attempt and retry_progress is not None:
                                    retry_progress(channel=channel, attempt=attempt + 1, maxAttempts=CAPTURE_CHUNK_ATTEMPTS)
                                if transport_failed:
                                    if adaptive_chunks:
                                        time.sleep(0.1 * attempt)
                                    try:
                                        # A failed reconnect uses one attempt and closes its
                                        # socket before another verification is attempted.
                                        with ExitStack() as reconnect_resources:
                                            connection = reconnect_resources.enter_context(socket.create_connection(
                                                (self.ip, self.port), timeout=self.timeout_s))
                                            self.prepare_transfer(connection)
                                            reader = reconnect_resources.enter_context(connection.makefile("rb"))
                                            if (query("*IDN?") != identity or query(":TRIGger:STATus?").upper() != "STOP"
                                                    or float(query(":ACQuire:MDEPth?")) != memory_depth
                                                    or float(query(":ACQuire:SRATe?")) != sample_rate
                                                    or query(":ACQuire:TYPE?") != acquisition_type
                                                    or float(query(":TIMebase:MAIN:SCALe?")) != timebase):
                                                raise RuntimeError("Stopped acquisition changed while reconnecting; export aborted")
                                            send(f":WAVeform:SOURce CHANnel{channel}")
                                            send(":WAVeform:MODE NORM")
                                            send(":WAVeform:MODE RAW")
                                            send(":WAVeform:FORMat ASCii")
                                            send(":WAVeform:STARt 1")
                                            send(f":WAVeform:POINts {memory_depth}")
                                            send(f":WAVeform:STOP {memory_depth}")
                                            if (query("*OPC?") != "1"
                                                    or query(":WAVeform:MODE?").upper() != "RAW"
                                                    or query(":WAVeform:FORMat?").upper() not in ("ASC", "ASCII")
                                                    or [float(v) for v in query(":WAVeform:PREamble?").split(",")] != preamble
                                                    or float(query(f":CHANnel{channel}:SCALe?")) != info["scaleVolts"]
                                                    or float(query(f":CHANnel{channel}:OFFSet?")) != info["offsetVolts"]):
                                                raise RuntimeError("Waveform metadata changed while reconnecting; export aborted")
                                            resources.enter_context(reconnect_resources.pop_all())
                                    except (OSError, EOFError) as error:
                                        reconnect_detail = str(error) or error.__class__.__name__
                                        if attempt + 1 == CAPTURE_CHUNK_ATTEMPTS:
                                            raise WaveformReadError(f"SCPI waveform reconnect failed at CH{channel} "
                                                                    f"points {start}-{stop} after {CAPTURE_CHUNK_ATTEMPTS} attempts: "
                                                                    f"{reconnect_detail} (original transfer failure: {detail})") from error
                                        logging.warning("CH%d waveform reconnect attempt %d/%d failed: %s", channel,
                                                        attempt + 1, CAPTURE_CHUNK_ATTEMPTS, reconnect_detail)
                                        continue
                                    transport_failed = False
                                    if adaptive_chunks:
                                        chunk_points = min(chunk_points, T06_RETRY_CHUNK_POINTS)
                                    capture.setdefault("transportReconnects", []).append(
                                        {"channel": channel, "start": start, "stop": stop,
                                         "attempt": attempt + 1, "detail": detail, "retryChunkPoints": chunk_points})
                                    warning = (f"CH{channel} waveform read stalled at {start}-{stop} ({detail}); "
                                               f"reconnected and verified stopped memory before retry {attempt + 1}")
                                    warnings.append(warning)
                                    logging.warning("%s, retrying up to %d points", warning, chunk_points)
                                stop = min(start + chunk_points - 1, last_point)
                                expected_points = stop - start + 1
                                if query(":TRIGger:STATus?").upper() != "STOP":
                                    raise RuntimeError("Scope resumed during export; data consistency cannot be confirmed")
                                # Firmware can report a newly set range before its data
                                # buffer is ready. Synchronize and verify the point count
                                # too; never emit a short block or fill missing samples.
                                if start == first_point:
                                    send(":WAVeform:STARt 1")
                                send(f":WAVeform:STOP {stop}")
                                send(f":WAVeform:STARt {start}")
                                if query("*OPC?") != "1":
                                    raise RuntimeError(f"CH{channel} waveform range operation did not complete")
                                actual_start = float(query(":WAVeform:STARt?"))
                                actual_stop = float(query(":WAVeform:STOP?"))
                                if actual_start != start or actual_stop != stop:
                                    raise ValueError(f"CH{channel} did not accept the requested memory range {start}-{stop}; read back {actual_start:g}-{actual_stop:g}")
                                ready_points = float(query(":WAVeform:POINts?"))
                                if ready_points != expected_points:
                                    detail = f"CH{channel} memory chunk {start}-{stop}: expected {expected_points} points, range readback {ready_points}"
                                else:
                                    try:
                                        response_stage = "DATA? send"
                                        send(":WAVeform:DATA?")
                                        samples_text = response(2 * 1024 * 1024, CAPTURE_WAVEFORM_RESPONSE_TIMEOUT_SECONDS).decode("ascii").strip().rstrip(",")
                                    except (OSError, EOFError, ValueError) as error:
                                        transport_failed = True
                                        if isinstance(error, ValueError) and not adaptive_chunks:
                                            raise
                                        # Discard the poisoned socket and resume only the
                                        # uncommitted range, after checking the stopped
                                        # record's identity and acquisition metadata.
                                        detail = f"{response_stage}: {str(error) or error.__class__.__name__}"
                                        if attempt + 1 == CAPTURE_CHUNK_ATTEMPTS:
                                            raise WaveformReadError(f"SCPI waveform read failed at CH{channel} points {start}-{stop} after {CAPTURE_CHUNK_ATTEMPTS} attempts: {detail}") from error
                                        try:
                                            reader.close()
                                        finally:
                                            connection.close()
                                        continue
                                    samples = [value.strip() for value in samples_text.split(",")]
                                    try:
                                        valid_samples = len(samples) == expected_points and all(math.isfinite(float(value)) for value in samples)
                                    except ValueError:
                                        valid_samples = False
                                    if valid_samples:
                                        break
                                    detail = f"CH{channel} memory chunk {start}-{stop} is incomplete or invalid: expected {expected_points} points, received {len(samples)}"
                                if attempt + 1 == CAPTURE_CHUNK_ATTEMPTS:
                                    error_type = WaveformReadError if adaptive_chunks else ValueError
                                    raise error_type(f"{detail}; failed after {CAPTURE_CHUNK_ATTEMPTS} attempts")
                                # Only a completely framed response may be retried. The
                                # same stopped range is read again, before any disk write.
                                time.sleep(0.05 * (attempt + 1))
                                if (query(":WAVeform:SOURce?").upper() not in (f"CHAN{channel}", f"CHANNEL{channel}")
                                        or query(":WAVeform:MODE?").upper() != "RAW"
                                        or query(":WAVeform:FORMat?").upper() not in ("ASC", "ASCII")):
                                    raise RuntimeError("Waveform source/mode changed during export; data consistency cannot be confirmed")
                                if adaptive_chunks and expected_points > T06_RETRY_CHUNK_POINTS:
                                    chunk_points = T06_RETRY_CHUNK_POINTS
                                    warnings.append(f"{detail}; retrying in blocks of up to {chunk_points} points")
                                logging.warning("%s, retrying from point %d up to %d points (%d/%d)",
                                                detail, start, chunk_points, attempt + 2, CAPTURE_CHUNK_ATTEMPTS)
                            # Retain the instrument's ASCII voltage text without re-rounding.
                            csv = "".join(
                                f"{((index - preamble[6]) * preamble[4] + preamble[5]):.17g},{voltage}\r\n"
                                for index, voltage in enumerate(samples, start - 1)
                            )
                            emit({"state": "capture-chunk", "channel": channel, "start": start, "points": len(samples), "csv": csv})
                            start = stop + 1
                        channels.append(info)
                finally:
                    valid = {
                        "SOURce": r"(?:CHAN(?:NEL)?[1-8]|MATH[1-4]|D(?:[0-9]|1[0-5]))",
                        "MODE": r"(?:NORM(?:AL)?|MAX(?:IMUM)?|RAW)",
                        "FORMat": r"(?:BYTE|WORD|ASC(?:II)?)",
                        "STARt": r"[0-9]+", "STOP": r"[0-9]+", "POINts": r"[0-9]+",
                    }
                    try:
                        if transport_failed:
                            raise RuntimeError("SCPI transport failed; readout settings were not restored on the unusable connection")
                        # Leave the large RAW range before restoring a screen-mode
                        # source (MATH cannot be selected while RAW remains active).
                        send(":WAVeform:STARt 1")
                        send(":WAVeform:STOP 1")
                        for field in ("MODE", "SOURce", "FORMat", "POINts", "STOP", "STARt"):
                            value = previous[field]
                            if not re.fullmatch(valid[field], value, re.IGNORECASE):
                                raise ValueError(f"Invalid previous waveform {field}")
                            send(f":WAVeform:{field} {value}")
                        if query("*OPC?") != "1":
                            raise RuntimeError("Waveform readout restore not confirmed")
                    except (OSError, ValueError, RuntimeError) as error:
                        warnings.append(f"Could not fully restore waveform readout settings: {error}")
                if query(":TRIGger:STATus?").upper() != "STOP":
                    raise RuntimeError("Scope resumed during export; data consistency cannot be confirmed")
                return capture

    @staticmethod
    def channel_number(value: object) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or value not in (1, 2, 3, 4):
            raise ValueError("Scope channel must be an integer from 1 to 4")
        return value

    @staticmethod
    def setting_number(value: object, name: str, positive: bool = False) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{name} must be a finite number")
        try:
            number = float(value)
        except OverflowError as error:
            raise ValueError(f"{name} must be a finite number") from error
        if not math.isfinite(number) or (positive and number <= 0):
            raise ValueError(f"{name} must be finite{' and greater than zero' if positive else ''}")
        return number

    def acquisition(self, command: dict, *, depth_candidates=(), auto_run=False) -> dict:
        context = {"stage": "TCP connect"}
        try:
            return self._acquisition_once(command, depth_candidates=depth_candidates, auto_run=auto_run, context=context)
        except (OSError, EOFError) as error:
            raise ScopeControlError(f"SCPI acquisition {command.get('type')} failed at {context['stage']}: "
                                    f"{str(error) or type(error).__name__}") from error

    def _acquisition_once(self, command: dict, *, depth_candidates=(), auto_run=False, context):
        """Mirror the front-panel keys and report a fresh trigger-status sample."""
        action = command.get("type")
        if action not in ("acquisition-read", "run-stop", "single", "stop"):
            raise ValueError(f"Unsupported acquisition action: {action}")
        depth = command.get("memoryDepth")
        if depth is not None and (type(depth) is not int or depth not in (10000, 100000, 1000000)):
            raise ValueError("Acquisition memory depth must be 10000, 100000, or 1000000 points")
        exact_sample_rate = command.get("exactSampleRate")
        four_cycle_capture = command.get("fourCycleCapture")
        if four_cycle_capture is not None and (four_cycle_capture is not True or depth is not None
                                               or exact_sample_rate is not None):
            raise ValueError("Four-cycle mode cannot be combined with fixed depth or exact sample rate")
        if exact_sample_rate is not None and (type(exact_sample_rate) is not int
                                              or exact_sample_rate != 50_000_000 or depth is not None):
            raise ValueError("Exact sample rate must be 50 MSa/s without a fixed memory depth")
        deadline = time.monotonic() + 10
        with socket.create_connection((self.ip, self.port), timeout=self.timeout_s) as connection:
            with connection.makefile("rb") as reader:
                def send(text):
                    context["stage"] = f"send {text}"
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("Scope acquisition control timed out; read status before retrying")
                    connection.settimeout(min(self.timeout_s, remaining))
                    connection.sendall(f"{text}\n".encode("ascii"))

                def query(text):
                    send(text)
                    context["stage"] = f"response to {text}"
                    for _ in range(4):
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise TimeoutError("Scope acquisition control timed out")
                        connection.settimeout(min(self.timeout_s, remaining))
                        response = reader.readline(65537)
                        if not response or len(response) > 65536 or not response.endswith(b"\n"):
                            raise ValueError("Invalid scope acquisition response")
                        value = response.decode("ascii").strip()
                        if value:
                            return value
                    raise ValueError("Empty scope acquisition response")

                def status():
                    value = query(":TRIGger:STATus?").upper()
                    if value not in ("TD", "WAIT", "RUN", "AUTO", "STOP"):
                        raise ValueError(f"Invalid scope trigger status: {value}")
                    return value

                identity = query("*IDN?")
                parts = identity.upper().split(",")
                if len(parts) < 2 or "RIGOL" not in parts[0] or parts[1].replace(" ", "") != "MHO5054":
                    raise ValueError(f"Expected RIGOL MHO5054, received: {identity}")
                before = status()
                sent = None
                if action == "run-stop":
                    sent = ":RUN" if before == "STOP" else ":STOP"
                elif action == "single":
                    sent = ":SINGle"
                elif action == "stop":
                    sent = ":STOP"
                applied_depth = None
                if four_cycle_capture and sent in (":RUN", ":SINGle"):
                    send(":TIMebase:MAIN:SCALe 4e-5")
                    if query("*OPC?") != "1" or not math.isclose(
                            float(query(":TIMebase:MAIN:SCALe?")), 4e-5, rel_tol=1e-6):
                        raise RuntimeError("Scope did not accept the 40 us/div four-cycle timebase")
                    depth = 10000
                required_rate = (10_000_000 if four_cycle_capture else exact_sample_rate)
                if exact_sample_rate is not None and sent in (":RUN", ":SINGle"):
                    # Run 32_1 established 50 MSa/s with 20 us/div and 10k
                    # points. Never silently overwrite an explicitly applied
                    # timebase such as 40 us/div for a four-cycle display.
                    current_scale = float(query(":TIMebase:MAIN:SCALe?"))
                    if not math.isfinite(current_scale) or not math.isclose(
                            current_scale, 2e-5, rel_tol=1e-6):
                        raise ValueError(f"Exact 50 MSa/s requires 20 us/div in the verified setup, "
                                         f"but the scope is at {current_scale * 1e6:g} us/div. "
                                         "The timebase was preserved; choose which display/acquisition setting to use")
                    depth = 10000
                if sent in (":RUN", ":SINGle") and depth is not None:
                    # Set depth only before an explicitly requested new acquisition.
                    # Saving/pausing an existing record must never resize its memory.
                    send(f":ACQuire:MDEPth {depth}")
                    if query("*OPC?") != "1":
                        raise RuntimeError("Scope memory-depth operation did not complete; acquisition was not started")
                    actual_depth = float(query(":ACQuire:MDEPth?"))
                    if not math.isfinite(actual_depth) or actual_depth != depth:
                        raise RuntimeError(f"Scope memory-depth readback mismatch: requested {depth}, received {actual_depth}; acquisition was not started")
                    applied_depth = depth
                for candidate in depth_candidates:
                    send(f":ACQuire:MDEPth {candidate}")
                    if query("*OPC?") != "1":
                        raise RuntimeError("Scope memory-depth operation did not complete; acquisition was not started")
                    readback = query(":ACQuire:MDEPth?")
                    if readback.upper() != "AUTO" and float(readback) == candidate:
                        applied_depth = candidate
                        break
                if depth_candidates and applied_depth is None:
                    raise RuntimeError(f"Scope rejected all T06 memory depths; last readback was {readback}")
                if auto_run:
                    send(":TRIGger:SWEep AUTO")
                    if query(":TRIGger:SWEep?").upper() != "AUTO":
                        raise RuntimeError("Scope did not accept Auto sweep")
                    send(":RUN")
                    for _ in range(20):
                        running_status = status()
                        if running_status != "STOP":
                            break
                        time.sleep(0.05)
                    else:
                        raise RuntimeError("Scope did not confirm running in Auto sweep")
                if sent:
                    send(sent)
                    # *OPC? may wait for a Single trigger: only poll status here.
                    # A STOP immediately after Single is valid (a fast trigger).
                    after = status()
                    if action in ("run-stop", "stop"):
                        for _ in range(19):
                            if (after == "STOP") == (sent == ":STOP"):
                                break
                            time.sleep(0.05)
                            after = status()
                        if (after == "STOP") != (sent == ":STOP"):
                            raise RuntimeError(f"Scope did not confirm {sent}; read current acquisition status")
                    if action == "single" and query(":TRIGger:SWEep?").upper() not in ("SING", "SINGLE"):
                        raise RuntimeError("Scope did not accept Single trigger mode")
                else:
                    after = running_status if auto_run else before
                actual_rate = float(query(":ACQuire:SRATe?"))
                if required_rate is not None and sent in (":RUN", ":SINGle"):
                    # A stopped MHO5054 can report the previous capture's rate
                    # even after timebase/depth readback. Check only after start.
                    for _ in range(15):
                        if actual_rate == required_rate:
                            break
                        time.sleep(0.1)
                        actual_rate = float(query(":ACQuire:SRATe?"))
                if not math.isfinite(actual_rate) or actual_rate <= 0:
                    raise ValueError("Invalid scope sample-rate readback")
                if required_rate is not None and sent in (":RUN", ":SINGle") and actual_rate != required_rate:
                    send(":STOP")
                    stopped = status()
                    raise RuntimeError(f"Scope reported {actual_rate:g} Sa/s after starting, not exactly {required_rate:g} Sa/s; "
                                       f"STOP requested (status {stopped}). Do not use this capture")
                return {"acquisition": {"identity": identity, "triggerStatusBefore": before,
                                        "triggerStatus": after, "command": sent,
                                        "memoryDepth": applied_depth,
                                        "sampleRate": actual_rate,
                                        "sampledAt": time.time()}, "mismatches": []}

    def configure(self, command: dict, *, include_enabled_channels=False, t06=False, verify_only=False) -> dict:
        """Read or explicitly change display settings, independently of video."""
        action = command.get("type")
        include_probe_ratios = command.get("includeProbeRatios", False)
        if type(include_probe_ratios) is not bool:
            raise ValueError("includeProbeRatios must be true or false")
        apply_probe = action == "apply" and "probeRatio" in command
        verify_on_reconnect = t06 or action in ("ch1-probe", "channel-probe") or apply_probe
        writes = []
        expected = {}
        t06_channels = ()
        requested_enabled = None
        trigger = None
        vernier = command.get("vernierTimebase", False)
        if vernier and (vernier is not True or not t06 or action not in ("timebase", "t06-setup")):
            raise ValueError("Fine timebase is supported only for T06 acquisition setup")
        channel = command.get("channel")
        if channel is not None:
            channel = self.channel_number(channel)
        if action == "apply":
            channel = self.channel_number(channel)
            scale = self.setting_number(command.get("scaleVolts"), "Vertical scale", positive=True)
            offset = self.setting_number(command.get("offsetVolts"), "Vertical offset")
            writes = [
                f":CHANnel{channel}:SCALe {scale:.12g}",
                f":CHANnel{channel}:OFFSet {offset:.12g}",
            ]
            expected = {"scaleVolts": scale, "offsetVolts": offset}
            if apply_probe:
                ratio = command["probeRatio"]
                if type(ratio) is not int or ratio not in (1, 10):
                    raise ValueError("Scope probe ratio must be 1 or 10")
                writes.insert(0, f":CHANnel{channel}:PROBe {ratio}")
                expected["probeRatio"] = ratio
        elif action == "timebase":
            scale = self.setting_number(command.get("timebaseSeconds"), "Timebase", positive=True)
            writes = [f":TIMebase:MAIN:SCALe {scale:.12g}"]
            expected = {"timebaseSeconds": scale}
        elif action in ("ch1-probe", "channel-probe"):
            probe_channel = 1 if action == "ch1-probe" else self.channel_number(channel)
            ratio = command.get("probeRatio")
            if type(ratio) is not int or ratio not in (1, 10):
                raise ValueError(f"CH{probe_channel} probe ratio must be ×1 or ×10")
            writes = [f":CHANnel{probe_channel}:PROBe {ratio}"]
        elif t06 and action == "t06-setup":
            include_enabled_channels = True
            if "enabledChannels" in command:
                requested_enabled = command["enabledChannels"]
                if (not isinstance(requested_enabled, list) or not requested_enabled
                        or any(type(number) is not int or number not in range(1, 5) for number in requested_enabled)
                        or requested_enabled != sorted(set(requested_enabled))
                        or requested_enabled != [entry["channel"] for entry in command["channels"]]):
                    raise ValueError("Enabled scope channels must be unique, ordered and match channel settings")
                writes.extend(f":CHANnel{number}:DISPlay OFF" for number in range(1, 5)
                              if number not in requested_enabled)
            t06_channels = []
            for entry in command["channels"]:
                number = self.channel_number(entry["channel"])
                scale = self.setting_number(entry["scaleVolts"], f"CH{number} scale", positive=True)
                offset = self.setting_number(entry["offsetVolts"], f"CH{number} offset")
                ratio = entry.get("probeRatio", 10)
                if type(ratio) is not int or ratio not in (1, 10):
                    raise ValueError(f"Scope CH{number} probe ratio must be ×1 or ×10")
                t06_channels.append({**entry, "channel": number, "scaleVolts": scale,
                                     "offsetVolts": offset, "probeRatio": ratio})
                writes.extend((f":CHANnel{number}:DISPlay ON", f":CHANnel{number}:PROBe {ratio}",
                               f":CHANnel{number}:SCALe {scale:.12g}",
                               f":CHANnel{number}:OFFSet {offset:.12g}"))
            scale = self.setting_number(command["timebaseSeconds"], "Timebase", positive=True)
            writes.append(f":TIMebase:MAIN:SCALe {scale:.12g}")
            expected = {"timebaseSeconds": scale}
            trigger = command["trigger"]
            source = self.channel_number(trigger["sourceChannel"])
            slope = {"rising": "POSitive", "falling": "NEGative"}[trigger["slope"]]
            level = self.setting_number(trigger["levelVolts"], "Trigger level")
            writes.extend((":TRIGger:MODE EDGE", f":TRIGger:EDGe:SOURce CHANnel{source}",
                           f":TRIGger:EDGe:SLOPe {slope}", ":TRIGger:COUPling DC",
                           f":TRIGger:EDGe:LEVel {level:.12g}"))
        elif action != "read":
            raise ValueError(f"Unsupported scope action: {action}")

        if vernier:
            writes.insert(0, ":TIMebase:VERNier ON")

        deadline = time.monotonic() + 12
        with socket.create_connection((self.ip, self.port), timeout=self.timeout_s) as connection:
            def check_timeout() -> None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Oscilloscope settings operation timed out")
                connection.settimeout(min(self.timeout_s, remaining))

            check_timeout()
            with connection.makefile("rb") as reader:
                def query(text: str) -> str:
                    check_timeout()
                    connection.sendall(f"{text}\n".encode("ascii"))
                    for _ in range(4):
                        check_timeout()
                        response = reader.readline(65537)
                        if not response:
                            raise ConnectionError("MHO5054 closed the SCPI connection")
                        if len(response) > 65536 or not response.endswith(b"\n"):
                            raise ValueError("MHO5054 SCPI response is too large or incomplete")
                        value = response.decode("ascii", errors="strict").strip()
                        if value:
                            return value
                    raise ValueError("MHO5054 returned an empty SCPI response")

                if include_enabled_channels or verify_on_reconnect:
                    identity = query("*IDN?")
                    parts = identity.upper().split(",")
                    if len(parts) < 2 or "RIGOL" not in parts[0] or parts[1].replace(" ", "") != "MHO5054":
                        raise ValueError(f"Expected RIGOL MHO5054, received: {identity}")
                if not verify_only:
                    for text in writes:
                        check_timeout()
                        connection.sendall(f"{text}\n".encode("ascii"))
                if writes and not verify_on_reconnect and query("*OPC?") != "1":
                    raise RuntimeError("MHO5054 did not report operation complete")
                if writes and verify_on_reconnect and not verify_only:
                    # Instrument writes can stall replies on that connection. Verify
                    # on a fresh connection without replaying instrument writes.
                    connection.shutdown(socket.SHUT_WR)
                    time.sleep(0.15)
                    for attempt in range(SCOPE_CONFIG_VERIFY_ATTEMPTS):
                        try:
                            result = self.configure(command, t06=t06, verify_only=True)
                            # Probe front ends may settle after reconnect. Poll
                            # actual readback finitely; never substitute the
                            # requested ratio or replay all display writes.
                            probe_pending = (bool(t06_channels) and any(
                                "probe ratio requested" in message for message in result["mismatches"]))
                            if not probe_pending or attempt + 1 == SCOPE_CONFIG_VERIFY_ATTEMPTS:
                                return result
                            time.sleep(0.15)
                        except (OSError, EOFError):
                            if attempt + 1 == SCOPE_CONFIG_VERIFY_ATTEMPTS:
                                raise
                if action in ("ch1-probe", "channel-probe"):
                    actual_ratio = self.setting_number(float(query(f":CHANnel{probe_channel}:PROBe?")),
                                                       f"CH{probe_channel} probe ratio", positive=True)
                    mismatches = [] if actual_ratio == ratio else [f"CH{probe_channel} probe ratio requested ×{ratio}, read ×{actual_ratio:g}"]
                    return {"settings": {"channel": probe_channel, "probeRatio": actual_ratio}, "mismatches": mismatches}
                settings = {
                    "timebaseSeconds": self.setting_number(
                        float(query(":TIMebase:MAIN:SCALe?")), "Timebase readback", positive=True,
                    ),
                    "channels": [],
                }
                if vernier:
                    vernier_value = query(":TIMebase:VERNier?").upper()
                    if vernier_value not in ("ON", "OFF", "1", "0"):
                        raise ValueError("Invalid timebase vernier readback")
                    settings["timebaseVernier"] = vernier_value in ("ON", "1")
                if include_enabled_channels:
                    settings["enabledChannels"] = []
                    for number in range(1, 5):
                        shown = query(f":CHANnel{number}:DISPlay?").upper()
                        if shown in ("ON", "1"):
                            settings["enabledChannels"].append(number)
                        elif shown not in ("OFF", "0"):
                            raise ValueError(f"Invalid CH{number} display state: {shown}")
                channels = ([entry["channel"] for entry in t06_channels] if t06_channels else
                            ([channel] if channel is not None else range(1, 5))) if action != "timebase" else []
                for number in channels:
                    settings["channels"].append({
                        "channel": number,
                        "scaleVolts": self.setting_number(
                            float(query(f":CHANnel{number}:SCALe?")), "Scale readback", positive=True,
                        ),
                        "offsetVolts": self.setting_number(
                            float(query(f":CHANnel{number}:OFFSet?")), "Offset readback",
                        ),
                    })
                    if t06_channels or include_probe_ratios or apply_probe:
                        settings["channels"][-1]["probeRatio"] = self.setting_number(
                            float(query(f":CHANnel{number}:PROBe?")), f"CH{number} probe ratio", positive=True)
                actual = settings["channels"][0] if action == "apply" else settings
                mismatches = [
                    f"{name}: requested {value:.12g}, read {actual[name]:.12g}"
                    for name, value in expected.items()
                    if not math.isclose(actual[name], value, rel_tol=1e-5, abs_tol=1e-15)
                ]
                if vernier and not settings["timebaseVernier"]:
                    mismatches.append("Timebase vernier was not enabled")
                if requested_enabled is not None and settings["enabledChannels"] != requested_enabled:
                    mismatches.append(f"Enabled channels: requested {requested_enabled}, read {settings['enabledChannels']}")
                for wanted, actual_channel in zip(t06_channels, settings["channels"]):
                    if actual_channel["probeRatio"] != wanted["probeRatio"]:
                        mismatches.append(f"CH{wanted['channel']} probe ratio requested ×{wanted['probeRatio']}, "
                                          f"read ×{actual_channel['probeRatio']:g} (oscilloscope input channel)")
                    for field in ("scaleVolts", "offsetVolts"):
                        actual_value = actual_channel[field]
                        if not math.isclose(actual_value, wanted[field], rel_tol=1e-5, abs_tol=0.001):
                            mismatches.append(f"CH{wanted['channel']} {field}: requested {wanted[field]:g}, read {actual_value:g}")
                if trigger is not None:
                    source_readback = query(":TRIGger:EDGe:SOURce?").upper()
                    slope_readback = query(":TRIGger:EDGe:SLOPe?").upper()
                    source_match = re.fullmatch(r"CHAN(?:NEL)?([1-4])", source_readback)
                    actual_trigger = {
                        "mode": query(":TRIGger:MODE?").upper(),
                        "sourceChannel": int(source_match[1]) if source_match else None,
                        "slope": {"POS": "rising", "POSITIVE": "rising", "NEG": "falling", "NEGATIVE": "falling"}.get(slope_readback),
                        "coupling": query(":TRIGger:COUPling?").upper(),
                        "levelVolts": self.setting_number(float(query(":TRIGger:EDGe:LEVel?")), "Trigger level readback"),
                    }
                    settings["trigger"] = actual_trigger
                    for field, wanted in {"mode": "EDGE", "sourceChannel": source,
                                          "slope": trigger["slope"], "coupling": "DC"}.items():
                        if actual_trigger[field] != wanted:
                            mismatches.append(f"Trigger {field}: requested {wanted}, read {actual_trigger[field]}")
                    if not math.isclose(actual_trigger["levelVolts"], level, abs_tol=0.001):
                        mismatches.append(f"Trigger level: requested {level:g} V, read {actual_trigger['levelVolts']:g} V")
                return {"settings": settings, "mismatches": mismatches}


class RigolGenerator:
    """Small SCPI client for RIGOL DG4000-series signal generators."""

    WAVEFORMS = {
        "triangle": "RAMP",
        "sine": "SINusoid",
        "square": "SQUare",
        "pulse": "PULSe",
    }

    def __init__(self, ip: str, port: int = DEFAULT_GENERATOR_PORT, timeout_s: float = 5.0) -> None:
        try:
            self.connection = socket.create_connection((ip, port), timeout=timeout_s)
        except OSError as error:
            raise ConnectionError(f"DG4102 TCP connect {ip}:{port}: {str(error) or type(error).__name__}") from error
        self.connection.settimeout(timeout_s)
        self.timeout_s = timeout_s
        self.deadline = None

    def query(self, command: str) -> str:
        try:
            return self._query_once(command)
        except (OSError, EOFError) as error:
            error_type = TimeoutError if isinstance(error, TimeoutError) else ConnectionError
            raise error_type(
                f"DG4102 SCPI response to {command} failed: {str(error) or type(error).__name__}"
            ) from error

    def _query_once(self, command: str) -> str:
        def check_timeout():
            if self.deadline is not None:
                remaining = self.deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Generator configuration readback timed out")
                self.connection.settimeout(min(self.timeout_s, remaining))

        check_timeout()
        self.connection.sendall(f"{command}\n".encode("ascii"))
        # DG4102 firmware may emit an empty line before LOAD query responses.
        for _ in range(4):
            response = bytearray()
            while True:
                check_timeout()
                chunk = self.connection.recv(1)
                if not chunk:
                    raise ConnectionError("DG4102 closed the SCPI connection")
                if chunk == b"\n":
                    break
                response.extend(chunk)
                if len(response) > 65536:
                    raise ValueError("DG4102 SCPI response is too large")
            text = response.decode("ascii", errors="replace").strip()
            if text:
                return text
        raise ValueError("DG4102 returned an empty SCPI response")

    def apply(
        self,
        channel: int,
        waveform: str,
        amplitude_vpp: float,
        frequency_hz: float,
        load: str,
        output_enabled: bool,
    ) -> dict:
        if channel not in (1, 2):
            raise ValueError("Generator channel must be 1 or 2")
        if waveform not in self.WAVEFORMS:
            raise ValueError(f"Unsupported waveform: {waveform}")
        if not 0.001 <= amplitude_vpp <= 20:
            raise ValueError("Amplitude must be between 0.001 and 20 Vpp")
        if not 0.001 <= frequency_hz <= 50_000_000:
            raise ValueError("Frequency must be between 0.001 Hz and 50 MHz")
        if load not in ("INF", "50"):
            raise ValueError("Load must be INF or 50")

        commands = [
            f":OUTPut{channel}:LOAD {'INFinity' if load == 'INF' else '50'}",
            f":SOURce{channel}:FUNCtion:SHAPe {self.WAVEFORMS[waveform]}",
            f":SOURce{channel}:VOLTage:UNIT VPP",
            f":SOURce{channel}:VOLTage {amplitude_vpp:.9g}",
            f":SOURce{channel}:VOLTage:OFFSet 0",
            f":SOURce{channel}:FREQuency {frequency_hz:.9g}",
        ]
        if waveform == "triangle":
            commands.append(f":SOURce{channel}:FUNCtion:RAMP:SYMMetry 50")
        elif waveform == "square":
            commands.append(f":SOURce{channel}:FUNCtion:SQUare:DCYCle 50")
        elif waveform == "pulse":
            commands.append(f":SOURce{channel}:PULSe:DCYCle 50")

        for command in commands:
            self.connection.sendall(f"{command}\n".encode("ascii"))
        if self.query("*OPC?") != "1":
            raise RuntimeError("DG4102 did not report operation complete")

        settings = self.read(channel)
        expected_waveform = {"triangle": "RAMP", "sine": "SIN", "square": "SQU", "pulse": "PULS"}[waveform]
        if not str(settings["waveform"]).upper().startswith(expected_waveform):
            raise RuntimeError(f"Waveform readback mismatch: requested {expected_waveform}, received {settings['waveform']}; output was not enabled by this request")
        if waveform == "triangle":
            symmetry = float(self.query(f":SOURce{channel}:FUNCtion:RAMP:SYMMetry?"))
            if not math.isfinite(symmetry) or not math.isclose(symmetry, 50, abs_tol=1e-6):
                raise RuntimeError(f"Triangle symmetry readback mismatch: expected 50%, received {symmetry}%; output was not enabled by this request")
            settings["symmetryPercent"] = symmetry
        if abs(settings["amplitudeVpp"] - amplitude_vpp) > max(0.001, amplitude_vpp * 0.001):
            raise RuntimeError(f"Amplitude readback mismatch: {settings['amplitudeVpp']} Vpp")
        if abs(settings["frequencyHz"] - frequency_hz) > max(0.001, frequency_hz * 0.001):
            raise RuntimeError(f"Frequency readback mismatch: {settings['frequencyHz']} Hz")
        settings["output"] = self.set_output(channel, output_enabled)
        if settings["output"] != ("ON" if output_enabled else "OFF"):
            raise RuntimeError(f"Output-state readback mismatch: {settings['output']}")
        return settings

    def read(self, channel: int) -> dict:
        if channel not in (1, 2):
            raise ValueError("Generator channel must be 1 or 2")
        return {
            "identity": self.query("*IDN?"),
            "waveform": self.query(f":SOURce{channel}:FUNCtion:SHApe?"),
            "amplitudeVpp": float(self.query(f":SOURce{channel}:VOLTage?")),
            "frequencyHz": float(self.query(f":SOURce{channel}:FREQuency?")),
            "output": self.query(f":OUTPut{channel}:STATe?"),
            "load": self.query(f":OUTPut{channel}:LOAD?"),
        }

    def set_output(self, channel: int, enabled: bool) -> str:
        if channel not in (1, 2):
            raise ValueError("Generator channel must be 1 or 2")
        self.connection.sendall(
            f":OUTPut{channel}:STATe {'ON' if enabled else 'OFF'}\n".encode("ascii")
        )
        if self.query("*OPC?") != "1":
            raise RuntimeError("DG4102 did not report operation complete")
        return self.query(f":OUTPut{channel}:STATe?")

    def snapshot(self) -> dict:
        """Read both physical channels without changing units or output state."""
        self.deadline = time.monotonic() + 10
        identity = self.query("*IDN?")
        parts = identity.upper().split(",")
        if len(parts) < 2 or "RIGOL" not in parts[0] or parts[1].replace(" ", "") != "DG4102":
            raise ValueError(f"Expected RIGOL DG4102, received: {identity}")
        channels = []
        for channel in (1, 2):
            prefix = f":SOURce{channel}"
            waveform = self.query(f"{prefix}:FUNCtion:SHAPe?").upper()
            unit = self.query(f"{prefix}:VOLTage:UNIT?").upper()
            if unit not in ("VPP", "VRMS", "DBM"):
                raise ValueError(f"Invalid generator amplitude unit: {unit}")
            entry = {
                "channel": channel, "waveform": waveform, "amplitudeUnit": unit,
                "amplitude": RigolScope.setting_number(float(self.query(f"{prefix}:VOLTage?")), "Generator amplitude"),
                "frequencyHz": RigolScope.setting_number(float(self.query(f"{prefix}:FREQuency?")), "Generator frequency", positive=True),
                "offsetVolts": RigolScope.setting_number(float(self.query(f"{prefix}:VOLTage:OFFSet?")), "Generator offset"),
                "output": self.query(f":OUTPut{channel}:STATe?").upper(),
                "load": self.query(f":OUTPut{channel}:LOAD?"),
            }
            if entry["output"] not in ("ON", "OFF", "1", "0"):
                raise ValueError("Invalid generator output state")
            if unit == "VPP":
                entry["amplitudeVpp"] = entry["amplitude"]
            if waveform.startswith("RAMP"):
                entry["symmetryPercent"] = RigolScope.setting_number(float(self.query(f"{prefix}:FUNCtion:RAMP:SYMMetry?")), "Ramp symmetry")
            elif waveform.startswith(("SQU", "PULS")):
                field = "FUNCtion:SQUare:DCYCle" if waveform.startswith("SQU") else "PULSe:DCYCle"
                entry["dutyCyclePercent"] = RigolScope.setting_number(float(self.query(f"{prefix}:{field}?")), "Duty cycle")
            channels.append(entry)
        return {"identity": identity, "channels": channels}

    def close(self) -> None:
        try:
            self.connection.close()
        except OSError:
            pass


class ScopeCaptureStore:
    """Stream one complete capture into an exclusive local run directory."""

    @staticmethod
    def latency_name_part(value: float) -> str:
        """Format a decimal setting for a Windows-safe run name."""
        from decimal import Decimal
        number = Decimal(str(value))
        return format(number, "f").rstrip("0").rstrip(".").replace(".", "p") if number % 1 else format(number, "f").split(".")[0]

    @classmethod
    def pga_run_label(cls, settings: dict) -> str:
        """Use verified CH0 gain and generator readback in the run name."""
        if not isinstance(settings, dict):
            raise ValueError("PGA readback is required")
        code = settings.get("gainCode")
        if (settings.get("chipChannel") != 1 or type(code) is not int or not 0 <= code <= 15
                or settings.get("channelEnabled") is not True or settings.get("toutSelect") != 5
                or settings.get("samplePd") != 1):
            raise ValueError("PGA capture requires verified CH1 gain and continuous VOUT monitor")
        return f"pga_CH1_G{code:X}"

    @classmethod
    def pga_generator_label(cls, generator: dict) -> str:
        if not isinstance(generator, dict) or generator.get("status") != "ok":
            raise ValueError("PGA capture needs generator readback for frequency and Vpp naming")
        selected = generator.get("selectedChannel")
        channel = next((item for item in generator.get("channels", []) if item.get("channel") == selected), None)
        if not channel or channel.get("output") not in ("ON", "1") or channel.get("amplitudeUnit") != "VPP":
            raise ValueError("PGA generator channel must be ON and report Vpp amplitude")
        frequency, amplitude = channel.get("frequencyHz"), channel.get("amplitudeVpp")
        if (type(frequency) not in (int, float) or type(amplitude) not in (int, float)
                or not math.isfinite(frequency) or not math.isfinite(amplitude)
                or frequency <= 0 or amplitude <= 0):
            raise ValueError("Invalid PGA generator frequency or Vpp readback")
        return f"{cls.latency_name_part(frequency / 1_000_000)}MHz_{cls.latency_name_part(amplitude)}Vpp"

    @staticmethod
    def validate_pga_readback(settings: dict) -> None:
        if (not isinstance(settings, dict) or settings.get("chipChannel") != 1
                or type(settings.get("gainCode")) is not int or not 0 <= settings["gainCode"] <= 15
                or settings.get("channelEnabled") is not True
                or type(settings.get("ch1CtrlReadback")) is not int
                or ((settings["ch1CtrlReadback"] >> 2) & 15) != settings["gainCode"]
                or (settings["ch1CtrlReadback"] & 1) != 1
                or type(settings.get("glbCtrl0Readback")) is not int
                or ((settings["glbCtrl0Readback"] >> 13) & 7) != 5
                or type(settings.get("glbCtrl1Readback")) is not int
                or ((settings["glbCtrl1Readback"] >> 11) & 1) != 1
                or settings.get("toutSelect") != 5 or settings.get("samplePd") != 1):
            raise ValueError("PGA capture requires verified CH1 gain and continuous VOUT monitor")

    def __init__(self, root: Path, threshold: object, trial: object = None,
                 test_type: str = "threshold", latency_settings: dict = None, chip_threshold: int = None,
                 pga_settings: dict = None, pga_generator: dict = None,
                 threshold_metadata: dict = None) -> None:
        self.threshold_metadata = {}
        if threshold_metadata is not None:
            encoding = threshold_encoding(threshold_metadata)
            self.threshold_metadata["thresholdEncoding"] = encoding
            raw_code = threshold_metadata.get("chipThresholdCode")
            if raw_code is not None:
                if chip_threshold is None or threshold_millivolts(raw_code, encoding) != chip_threshold:
                    raise ValueError("Chip threshold raw code does not match the nominal threshold")
                self.threshold_metadata["chipThresholdCode"] = raw_code
        if test_type not in ("threshold", "demo", "latency", "pga"):
            raise ValueError("Invalid capture test type")
        if test_type == "latency":
            if not isinstance(latency_settings, dict) or set(latency_settings) != {"frequencyHz", "amplitudeVpp", "thresholdMillivolts"}:
                raise ValueError("Latency frequency, amplitude, and threshold are required")
            for key, value in latency_settings.items():
                if type(value) not in (int, float) or not math.isfinite(value):
                    raise ValueError(f"Invalid latency setting: {key}")
            if not 1 <= latency_settings["frequencyHz"] <= 50_000_000 or not .001 <= latency_settings["amplitudeVpp"] <= 20 or not 0 < latency_settings["thresholdMillivolts"] <= 20_000:
                raise ValueError("Latency settings out of range")
        if test_type != "threshold" and threshold != test_type:
            raise ValueError("Capture label does not match test type")
        if not isinstance(threshold, str):
            raise ValueError("A threshold/code is required")
        threshold = threshold.strip()
        if (not threshold or len(threshold) > 80 or re.search(r'[<>:"/\\|?*\x00-\x1f]', threshold)
                or threshold.endswith((".", " ")) or set(threshold) == {"."}):
            raise ValueError("Enter a threshold/code without invalid filename characters")
        if trial is not None and (isinstance(trial, bool) or not isinstance(trial, int) or not 1 <= trial <= 999999):
            raise ValueError("Trial must be an integer from 1 to 999999, or blank")
        self.root = Path(os.path.abspath(root))
        maintenance = storage_maintenance_block(self.root)
        if maintenance:
            raise OSError("External storage is blocked for maintenance: " + maintenance["reason"])
        preflight_storage(self.root)
        self.capture_save_policy = capture_save_policy(self.root)
        run_label = threshold
        if test_type == "latency":
            frequency_mhz = self.latency_name_part(latency_settings["frequencyHz"] / 1_000_000)
            amplitude_vpp = self.latency_name_part(latency_settings["amplitudeVpp"])
            threshold_mv = self.latency_name_part(latency_settings["thresholdMillivolts"])
            run_label = f"latency_{frequency_mhz}MHz_{amplitude_vpp}Vpp_{threshold_mv}mV"
        if test_type == "pga":
            self.validate_pga_readback(pga_settings)
            run_label = f"{self.pga_run_label(pga_settings)}_{self.pga_generator_label(pga_generator)}"
        prefix = f"{run_label}_".casefold()
        names = [name.casefold() for name, _ in iter_runs(self.root, kind="manual")]
        names += [entry.name.casefold() for entry in self.root.iterdir()]
        maximum = 0
        for name in names:
            if name.startswith(prefix):
                match = re.match(r"(\d+)(?:$|[_.])", name[len(prefix):])
                if match:
                    maximum = max(maximum, int(match[1]))
        number = trial if trial is not None else maximum + 1
        while True:
            if number > 999999:
                raise ValueError("Trial numbers for this threshold are exhausted")
            base_name = f"{run_label}_{number}"
            lower = base_name.casefold()
            if any(name == lower or name.startswith(lower + ".") or name.startswith(lower + "_") for name in names):
                raise ValueError("A record already exists for this threshold and trial")
            # mkdir is exclusive across tabs/processes; never reuse an existing run.
            try:
                directory = create_manual_path(self.root, base_name, {
                    "testType": test_type, "threshold": threshold,
                    "latencySettings": latency_settings, "pgaSettings": pga_settings,
                    "generator": pga_generator, "chipThresholdMillivolts": chip_threshold,
                })
                break
            except FileExistsError:
                if trial is not None:
                    raise ValueError("A record already exists for this threshold and trial")
                number += 1
        self.directory = directory
        self.base_name = base_name
        self.threshold = threshold
        self.test_type = test_type
        self.latency_settings = latency_settings
        self.pga_settings = pga_settings
        self.chip_threshold = chip_threshold
        self.trial = number
        self.header = None
        self.channels = {}
        self.files = []
        self.writer = None
        self.active_channel = None
        self.marker = directory / "INCOMPLETE.txt"
        self.marker.write_text("Capture in progress. This record is incomplete until this marker is removed.\n", encoding="utf-8")

    def close_channel(self) -> None:
        if self.writer is None:
            return
        info = self.channels[self.active_channel]
        if info["received"] != info["info"]["points"]:
            raise ValueError("Incomplete channel memory data")
        writer, self.writer = self.writer, None
        try:
            writer.flush()
            os.fsync(writer.fileno())
        finally:
            writer.close()

    def write_event(self, event: dict) -> None:
        state = event.get("state")
        if state == "capture-start":
            header = event["capture"]
            depth = header.get("memoryDepth")
            enabled = header.get("enabledChannels", [])
            if (self.header is not None or header.get("mode") != "raw"
                    or isinstance(depth, bool) or not isinstance(depth, int) or not 1 <= depth <= MAX_CAPTURE_POINTS
                    or not isinstance(enabled, list) or not 1 <= len(enabled) <= 4
                    or any(type(channel) is not int or channel not in (1, 2, 3, 4) for channel in enabled)
                    or len(set(enabled)) != len(enabled)):
                raise ValueError("Invalid full-memory capture header")
            encoded_image = header.get("screenshotJpeg")
            image = base64.b64decode(encoded_image, validate=True) if encoded_image is not None else None
            if image is not None and not image.startswith(b"\xff\xd8\xff"):
                raise ValueError("Invalid capture JPEG")
            if image is None and header.get("screenshotStatus") != "missing":
                raise ValueError("Missing screenshot status")
            self.header = {key: value for key, value in header.items() if key != "screenshotJpeg"}
            if image is not None:
                filename = f"{self.base_name}.jpg"
                with (self.directory / filename).open("xb") as stream:
                    stream.write(image)
                    stream.flush()
                    os.fsync(stream.fileno())
                self.files.append(filename)
            return
        if self.header is None:
            raise ValueError("Missing full-memory capture header")
        if state == "capture-channel":
            self.close_channel()
            info = event["channel"]
            channel = info.get("channel")
            if (type(channel) is not int or channel not in self.header["enabledChannels"]
                    or channel in self.channels or info.get("points") != self.header["memoryDepth"]):
                raise ValueError("Invalid channel memory metadata")
            filename = f"{self.base_name}_CH{channel}.csv"
            self.writer = (self.directory / filename).open("x", encoding="ascii", newline="")
            self.writer.write("time_s,voltage_V\r\n")
            self.active_channel = channel
            self.channels[channel] = {"received": 0, "info": info}
            self.files.append(filename)
            return
        if state != "capture-chunk" or self.writer is None or event.get("channel") != self.active_channel:
            raise ValueError("Invalid capture chunk sequence")
        progress = self.channels[self.active_channel]
        points, csv = event.get("points"), event.get("csv")
        if (type(points) is not int or not 1 <= points <= CAPTURE_CHUNK_POINTS
                or event.get("start") != progress["received"] + 1
                or progress["received"] + points > progress["info"]["points"]
                or not isinstance(csv, str) or len(csv) > 2 * 1024 * 1024
                or not csv.endswith("\r\n") or csv.count("\n") != points):
            raise ValueError("Incomplete or out-of-order capture memory chunk")
        self.writer.write(csv)
        progress["received"] += points

    def finish(self, capture: dict, build: str, assessment: dict = None) -> dict:
        if self.test_type == "latency" and (capture.get("enabledChannels") != [1, 2, 3, 4]
                                             or not isinstance(capture.get("generator"), dict)
                                             or capture["generator"].get("status") != "ok"):
            raise ValueError("Latency capture requires four channels and generator readback")
        if self.test_type == "pga" and self.pga_generator_label(capture.get("generator")) not in self.base_name:
            raise ValueError("Generator settings changed during PGA capture; incomplete record retained")
        if (self.header is None or capture.get("mode") != "raw"
                or capture.get("memoryDepth") != self.header["memoryDepth"]
                or len(capture.get("channels", [])) != len(self.header["enabledChannels"])
                or set(self.channels) != set(self.header["enabledChannels"])
                or len({info["channel"] for info in capture["channels"]}) != len(self.channels)
                or any(info != self.channels.get(info["channel"], {}).get("info") for info in capture["channels"])
                or any(item["received"] != item["info"]["points"] for item in self.channels.values())):
            raise ValueError("Full memory capture did not complete")
        self.close_channel()
        required_files = [f"{self.base_name}_CH{channel}.csv" for channel in self.header["enabledChannels"]]
        if capture.get("screenshotStatus") == "saved":
            required_files.append(f"{self.base_name}.jpg")
        elif capture.get("screenshotStatus") != "missing":
            raise ValueError("Capture did not report screenshot completion status")
        if set(self.files) != set(required_files):
            raise ValueError("Capture file manifest does not include every required RAW or image file")
        for filename in required_files:
            path = self.directory / filename
            if not path.is_file() or path.is_symlink() or path.stat().st_size == 0:
                raise ValueError(f"Missing required saved capture file: {filename}")
        filename = f"{self.base_name}.json"
        missing_required_image = (self.capture_save_policy.get("requireScreenshot") is True
                                  and capture.get("screenshotStatus") != "saved")
        if missing_required_image:
            required_files.append(f"{self.base_name}.jpg")
        metadata = {
            **capture, "schemaVersion": 3, "complete": not missing_required_image, "threshold": self.threshold,
            "captureSavePolicy": self.capture_save_policy,
            **({"missingRequiredFiles": [f"{self.base_name}.jpg"]} if missing_required_image else {}),
            "testType": self.test_type, "latencySettings": self.latency_settings,
            "pgaSettings": self.pga_settings,
            "chipThresholdMillivolts": self.chip_threshold,
            **self.threshold_metadata,
            "trial": self.trial, "build": build, "savedAt": time.time(),
            "bridgeBuild": BRIDGE_BUILD,
            "captureTime": datetime.fromtimestamp(capture["capturedAt"], timezone.utc).isoformat(),
            "savedTime": datetime.now(timezone.utc).isoformat(),
            "savedPath": str(self.directory), "files": [*self.files, filename],
            "captureCommitVersion": 1, "requiredFiles": required_files,
            "rawFiles": {name: {"bytes": (self.directory / name).stat().st_size,
                                 "points": self.channels[channel]["received"]}
                         for channel in self.header["enabledChannels"]
                         for name in [f"{self.base_name}_CH{channel}.csv"]},
        }
        if assessment is not None:
            metadata["assessment"] = assessment
        metadata.pop("screenshotJpeg", None)
        if self.test_type == "latency":
            try:
                metadata["latencyAnalysis"] = analyze_latency(self.directory, self.base_name, metadata)
            except (OSError, ValueError, TypeError) as error:
                metadata["latencyAnalysis"] = {"status": "error", "reason": str(error)}
        with (self.directory / filename).open("x", encoding="utf-8") as stream:
            json.dump(metadata, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        self.files.append(filename)
        if missing_required_image:
            message = ("RAW CSV and metadata retained, but the required screenshot is missing. "
                       "Capture remains INCOMPLETE; retry the same test condition.")
            self.marker.write_text(message + "\n", encoding="utf-8")
            raise ValueError(message)
        self.marker.unlink()
        archive = self.queue_archive()
        return {**capture, "savedPath": str(self.directory), "baseName": self.base_name,
                "trial": self.trial, "threshold": self.threshold, "files": list(self.files),
                "assessment": assessment, "testType": self.test_type,
                "latencyAnalysis": metadata.get("latencyAnalysis"), "archive": archive}

    def fail(self, error: Exception, stage: str) -> None:
        """Keep enough diagnostics beside partial data without marking it complete."""
        report = {"complete": False, "bridgeBuild": BRIDGE_BUILD, "stage": stage,
                  "error": str(error) or error.__class__.__name__, "errorType": error.__class__.__name__,
                  "failedAt": datetime.now(timezone.utc).isoformat(),
                  "channels": {str(channel): {"received": item["received"], "expected": item["info"]["points"]}
                               for channel, item in self.channels.items()}}
        # Keep the marker as the sole failure file, so it cannot be mistaken for
        # the successful measurement JSON or imported as measurement data.
        self.marker.write_text("Capture failed. This record is INCOMPLETE.\n"
                               + json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def queue_archive(self):
        try:
            archive = request_archive(self.directory)
            if isinstance(archive, dict) and archive.get("state") == "error":
                logging.error("Capture saved but archive request failed for %s: %s", self.directory, archive.get("error"))
            return archive
        except (OSError, ValueError, RuntimeError) as error:
            logging.exception("Capture retained but archive request failed for %s", self.directory)
            return {"state": "error", "queued": False, "error": str(error)}

    def close(self) -> None:
        if self.writer is not None:
            self.writer.close()
            self.writer = None


class SiglentSupply:
    """SPD3303X setpoints and explicit per-channel output control."""

    def __init__(self, ip: str, port: int = 5025) -> None:
        self.ip = ip
        self.port = port

    def outputs_off(self) -> dict:
        """Stop both timers and all three outputs regardless of tracking mode."""
        deadline = time.monotonic() + 12
        with socket.create_connection((self.ip, self.port), timeout=3) as connection:
            connection.settimeout(3)
            with connection.makefile("rb") as reader:
                def send(text):
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("SPD3303X shutdown timed out; verify outputs on the panel")
                    connection.settimeout(min(3, remaining))
                    connection.sendall(f"{text}\n".encode("ascii"))

                def query(text):
                    send(text)
                    for _ in range(4):
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise TimeoutError("SPD3303X shutdown timed out")
                        connection.settimeout(min(3, remaining))
                        line = reader.readline(4097)
                        if not line or len(line) > 4096 or not line.endswith(b"\n"):
                            raise ValueError("Invalid SPD3303X response during shutdown")
                        value = line.decode("ascii").strip()
                        if value:
                            return value
                    raise ValueError("Empty SPD3303X shutdown response")

                identity = query("*IDN?")
                parts = identity.upper().split(",")
                if len(parts) < 2 or "SIGLENT" not in parts[0] or parts[1].strip() != "SPD3303X":
                    raise ValueError(f"Expected SIGLENT SPD3303X, received: {identity}")
                for text in ("TIMEr CH1,OFF", "TIMEr CH2,OFF", "OUTPut CH1,OFF",
                             "OUTPut CH2,OFF", "OUTPut CH3,OFF"):
                    send(text)
                for _ in range(5):
                    value = query("SYSTem:STATus?")
                    if not re.fullmatch(r"(?:0[xX])?[0-9a-fA-F]{1,4}", value):
                        raise ValueError("Invalid SPD3303X shutdown status")
                    status = int(value, 16)
                    if status & 0xf0 == 0:
                        break
                    time.sleep(0.05)
                if status & 0xf0:
                    raise RuntimeError("SPD3303X output or timer remains on; check the instrument")
                return {"identity": identity, "outputs": {"1": False, "2": False},
                        "timersOff": True, "ch3OffSent": True, "ch3Verified": False}

    def configure(self, command: dict) -> dict:
        action = command.get("type")
        channel = command.get("channel")
        if isinstance(channel, bool) or not isinstance(channel, int) or channel not in (1, 2):
            raise ValueError("SPD3303X channel must be 1 or 2")
        if action not in ("read", "apply", "output", "batch-voltage"):
            raise ValueError("SPD3303X supports read, apply, output, or batch-voltage")
        if action == "output" and not isinstance(command.get("enabled"), bool):
            raise ValueError("SPD3303X output enabled must be a boolean")
        expected = {}
        if action == "apply":
            for key, maximum in (("voltage", 32), ("current", 3.2)):
                value = RigolScope.setting_number(command.get(key), key)
                if not 0 <= value <= maximum:
                    raise ValueError(f"{key} must be between 0 and {maximum}")
                expected[key] = value
        if action == "batch-voltage":
            voltage = RigolScope.setting_number(command.get("voltage"), "Batch voltage")
            restore = command.get("restoreVoltage", False)
            if type(restore) is not bool:
                raise ValueError("restoreVoltage must be a boolean")
            if (not restore and voltage not in (3.0, 5.0, 5.5)) or (restore and not 0 <= voltage <= 6):
                raise ValueError("Batch voltage must be 3, 5, or 5.5 V; a saved restore value must be within 0–6 V")
            current = RigolScope.setting_number(command.get("expectedCurrent"), "Saved current limit")
            if not 0 <= current <= 3.2:
                raise ValueError("Saved current limit must be between 0 and 3.2 A")
            expected = {"voltage": voltage, "current": current}
        deadline = time.monotonic() + 10
        try:
            connection = socket.create_connection((self.ip, self.port), timeout=4)
        except OSError as error:
            raise ConnectionError(
                f"SPD3303X TCP connect {self.ip}:{self.port}: {str(error) or type(error).__name__}"
            ) from error
        with connection:
            def check_timeout() -> None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("SPD3303X settings operation timed out")
                connection.settimeout(min(4, remaining))

            check_timeout()
            with connection.makefile("rb") as reader:
                def send(text: str) -> None:
                    check_timeout()
                    connection.sendall(f"{text}\n".encode("ascii"))

                def query(text: str) -> str:
                    try:
                        return query_once(text)
                    except (OSError, EOFError) as error:
                        error_type = TimeoutError if isinstance(error, TimeoutError) else ConnectionError
                        raise error_type(
                            f"SPD3303X SCPI response to {text} failed: {str(error) or type(error).__name__}"
                        ) from error

                def query_once(text: str) -> str:
                    send(text)
                    for _ in range(4):
                        check_timeout()
                        line = reader.readline(4097)
                        if not line:
                            raise ConnectionError("SPD3303X closed the connection")
                        if len(line) > 4096 or not line.endswith(b"\n"):
                            raise ValueError("Invalid SPD3303X response")
                        value = line.decode("ascii").strip()
                        if value:
                            return value
                    raise ValueError("Empty SPD3303X response")

                identity = query("*IDN?")
                parts = identity.split(",")
                if len(parts) < 2 or "SIGLENT" not in parts[0].upper() or parts[1].strip().upper() != "SPD3303X":
                    raise ValueError(f"Expected SIGLENT SPD3303X, received: {identity}")
                def read_status() -> int:
                    value = query("SYSTem:STATus?")
                    if not re.fullmatch(r"(?:0[xX])?[0-9a-fA-F]{1,4}", value):
                        raise ValueError("Invalid SPD3303X status readback")
                    return int(value, 16)

                if action in ("apply", "output", "batch-voltage"):
                    status = read_status()
                    if ((status >> 2) & 3) != 1:
                        raise ValueError("Select independent mode on the SPD3303X before changing settings or output")
                    if status & (1 << (channel + 5)):
                        raise ValueError(f"Turn off the CH{channel} timer before changing settings or output")
                if action == "batch-voltage":
                    # A campaign is permitted to change only this voltage. Keep
                    # the saved current limit and every output state unchanged.
                    # Never turn a disconnected or powered-off fixture on here.
                    if not status & (1 << (channel + 3)):
                        raise ValueError(f"CH{channel} output must already be on before batch voltage changes")
                    previous = {
                        "channel": channel,
                        "voltage": RigolScope.setting_number(float(query(f"CH{channel}:VOLTage?")), "Previous voltage"),
                        "current": RigolScope.setting_number(float(query(f"CH{channel}:CURRent?")), "Previous current limit"),
                        "output": True,
                    }
                    if not 0 <= previous["voltage"] <= 32 or not 0 <= previous["current"] <= 3.2:
                        raise ValueError("SPD3303X readback is outside supported ranges")
                    if not math.isclose(previous["current"], expected["current"], rel_tol=1e-6, abs_tol=1e-9):
                        raise ValueError("Saved supply current limit changed; batch voltage was not written")
                    # No transport retry or recursive replay: a lost reply after
                    # this write requires a fresh read, not another voltage write.
                    send(f"CH{channel}:VOLTage {expected['voltage']:.12g}")
                    actual = {
                        "channel": channel,
                        "voltage": RigolScope.setting_number(float(query(f"CH{channel}:VOLTage?")), "Voltage readback"),
                        "current": RigolScope.setting_number(float(query(f"CH{channel}:CURRent?")), "Current limit readback"),
                    }
                    if not 0 <= actual["voltage"] <= 32 or not 0 <= actual["current"] <= 3.2:
                        raise ValueError("SPD3303X readback is outside supported ranges")
                    actual_status = read_status()
                    if (actual_status ^ status) & 0xfc:
                        raise RuntimeError("Supply mode, timer or output state changed during batch voltage adjustment; read the instrument before continuing")
                    actual["output"] = bool(actual_status & (1 << (channel + 3)))
                    mismatches = [key for key, value in expected.items()
                                  if not math.isclose(actual[key], value, rel_tol=1e-6, abs_tol=1e-9)]
                    return {"identity": identity, "settings": actual, "mismatches": mismatches,
                            "previousSettings": previous, "voltageOnly": True,
                            "readbackKind": "programmed-setpoints", "restoreVoltage": restore}
                if action == "apply":
                    send(f"CH{channel}:CURRent {expected['current']:.12g}")
                    current = RigolScope.setting_number(float(query(f"CH{channel}:CURRent?")), "Current limit readback")
                    if not math.isclose(current, expected["current"], rel_tol=1e-6, abs_tol=1e-9):
                        voltage = RigolScope.setting_number(float(query(f"CH{channel}:VOLTage?")), "Voltage readback")
                        if not 0 <= current <= 3.2 or not 0 <= voltage <= 32:
                            raise ValueError("SPD3303X readback is outside supported ranges")
                        return {
                            "settings": {"channel": channel, "voltage": voltage, "current": current, "output": bool(read_status() & (1 << (channel + 3)))},
                            "mismatches": ["current"],
                            "voltageSkipped": True,
                        }
                    send(f"CH{channel}:VOLTage {expected['voltage']:.12g}")
                settings = {
                    "channel": channel,
                    "voltage": RigolScope.setting_number(float(query(f"CH{channel}:VOLTage?")), "Voltage readback"),
                    "current": RigolScope.setting_number(float(query(f"CH{channel}:CURRent?")), "Current readback"),
                }
                if not 0 <= settings["voltage"] <= 32 or not 0 <= settings["current"] <= 3.2:
                    raise ValueError("SPD3303X readback is outside supported ranges")
                mismatches = [
                    key for key, value in expected.items()
                    if not math.isclose(settings[key], value, rel_tol=1e-6, abs_tol=1e-9)
                ]
                if action == "output":
                    # Explicit ON/OFF is idempotent; never toggle or apply form values.
                    requested = command["enabled"]
                    send(f"OUTPut CH{channel},{'ON' if requested else 'OFF'}")
                    for _ in range(5):
                        actual_status = read_status()
                        if bool(actual_status & (1 << (channel + 3))) == requested:
                            break
                        time.sleep(0.05)
                    if (actual_status ^ status) & (1 << ((3 - channel) + 3)):
                        raise RuntimeError("The other channel output changed during the operation; read both channels and check the instrument")
                    if bool(actual_status & (1 << (channel + 3))) != requested:
                        mismatches.append("output")
                else:
                    actual_status = read_status()
                settings["output"] = bool(actual_status & (1 << (channel + 3)))
                result = {"identity": identity, "settings": settings, "mismatches": mismatches,
                          "readbackKind": "programmed-setpoints"}
                if action == "read":
                    measured_voltage = RigolScope.setting_number(
                        float(query(f"MEASure:VOLTage? CH{channel}")), "Measured output voltage")
                    measured_current = RigolScope.setting_number(
                        float(query(f"MEASure:CURRent? CH{channel}")), "Measured output current")
                    if not 0 <= measured_voltage <= 32 or not 0 <= measured_current <= 3.2:
                        raise ValueError("SPD3303X output measurement is outside supported ranges")
                    result["measurement"] = {
                        "channel": channel,
                        "measuredVoltageVolts": measured_voltage,
                        "measuredCurrentAmps": measured_current,
                        "outputEnabled": settings["output"],
                        "measuredAt": datetime.now(timezone.utc).isoformat(),
                        "source": "SPD3303X MEASure:VOLTage?/CURRent?",
                        "readbackKind": "measured-output",
                    }
                return result


class WebSocketClient:
    def __init__(self, connection: socket.socket, rfile: object, wfile: object) -> None:
        self.connection = connection
        self.rfile = rfile
        self.wfile = wfile
        self.send_lock = threading.Lock()
        self.closed = False

    def send_frame(self, opcode: int, payload: bytes = b"") -> None:
        with self.send_lock:
            if self.closed:
                return
            first = 0x80 | opcode
            length = len(payload)
            if length < 126:
                header = bytes((first, length))
            elif length <= 0xFFFF:
                header = bytes((first, 126)) + struct.pack("!H", length)
            else:
                header = bytes((first, 127)) + struct.pack("!Q", length)
            self.wfile.write(header + payload)
            self.wfile.flush()

    def send_json(self, value: dict) -> None:
        self.send_frame(1, json.dumps(value, separators=(",", ":")).encode("utf-8"))

    def read_frame(self) -> tuple[int, bytes]:
        first, second = read_exact(self.rfile, 2)
        opcode = first & 0x0F
        masked = (second & 0x80) != 0
        length = second & 0x7F
        if length == 126:
            length = struct.unpack("!H", read_exact(self.rfile, 2))[0]
        elif length == 127:
            length = struct.unpack("!Q", read_exact(self.rfile, 8))[0]
        if length > 2 * 1024 * 1024:
            raise ValueError("WebSocket message is too large")
        mask = read_exact(self.rfile, 4) if masked else b""
        payload = bytearray(read_exact(self.rfile, length))
        if masked:
            for index in range(length):
                payload[index] ^= mask[index % 4]
        return opcode, bytes(payload)

    def close(self) -> None:
        with self.send_lock:
            if self.closed:
                return
            self.closed = True
            try:
                self.wfile.write(b"\x88\x02" + struct.pack("!H", 1000))
                self.wfile.flush()
            except OSError:
                pass
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                self.connection.close()
            except OSError:
                pass


class UpstreamWebSocket:
    """Minimal WebSocket client for RIGOL's local H.264 screen stream."""

    def __init__(self, ip: str, port: int, timeout_s: float = 8.0) -> None:
        self.send_lock = threading.Lock()
        self.closed = False
        self.fragment_opcode = None
        self.fragment_payload = bytearray()
        self.connection = socket.create_connection((ip, port), timeout=timeout_s)
        self.connection.settimeout(timeout_s)
        self.stream = self.connection.makefile("rb")
        try:
            key = base64.b64encode(bytes(range(16))).decode("ascii")
            request = (
                f"GET / HTTP/1.1\r\n"
                f"Host: {ip}:{port}\r\n"
                f"Origin: http://{ip}\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {key}\r\n"
                "Sec-WebSocket-Version: 13\r\n\r\n"
            )
            self.connection.sendall(request.encode("ascii"))
            response = bytearray()
            while b"\r\n\r\n" not in response:
                chunk = self.stream.read(1)
                if not chunk:
                    raise ConnectionError("RIGOL video WebSocket closed during handshake")
                response.extend(chunk)
                if len(response) > 16384:
                    raise ValueError("RIGOL video WebSocket handshake is too large")
            status_line = bytes(response).split(b"\r\n", 1)[0]
            if b" 101 " not in status_line:
                self.close()
                raise ConnectionError(f"RIGOL video WebSocket rejected: {status_line.decode('latin-1')}")
            # The handshake has a deadline; a paused/static display does not.
            # The relay heartbeat detects dead peers without expiring an idle read.
            self.connection.settimeout(None)
            self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        except (OSError, ValueError, EOFError):
            self.close()
            raise

    def send_text(self, text: str) -> None:
        self.send_frame(1, text.encode("utf-8"))

    def send_frame(self, opcode: int, payload: bytes = b"") -> None:
        mask = os.urandom(4)
        masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
        length = len(payload)
        if length < 126:
            header = bytes((0x80 | opcode, 0x80 | length))
        elif length <= 0xFFFF:
            header = bytes((0x80 | opcode, 0x80 | 126)) + struct.pack("!H", length)
        else:
            header = bytes((0x80 | opcode, 0x80 | 127)) + struct.pack("!Q", length)
        with self.send_lock:
            if self.closed:
                raise ConnectionError("RIGOL video connection is closed")
            self.connection.sendall(header + mask + masked)

    def read_frame(self) -> tuple[int, bytes]:
        while True:
            first, second = read_exact(self.stream, 2)
            final = (first & 0x80) != 0
            opcode = first & 0x0F
            masked = (second & 0x80) != 0
            length = second & 0x7F
            if length == 126:
                length = struct.unpack("!H", read_exact(self.stream, 2))[0]
            elif length == 127:
                length = struct.unpack("!Q", read_exact(self.stream, 8))[0]
            if length > 8 * 1024 * 1024:
                raise ValueError("RIGOL video frame is too large")
            mask = read_exact(self.stream, 4) if masked else b""
            payload = bytearray(read_exact(self.stream, length))
            if masked:
                for index in range(length):
                    payload[index] ^= mask[index % 4]
            if opcode >= 8:
                if not final or length > 125:
                    raise ValueError("Invalid RIGOL WebSocket control frame")
                return opcode, bytes(payload)
            if opcode == 0:
                if self.fragment_opcode is None:
                    raise ValueError("Unexpected RIGOL continuation frame")
                self.fragment_payload.extend(payload)
                if len(self.fragment_payload) > 8 * 1024 * 1024:
                    raise ValueError("RIGOL video message is too large")
                if not final:
                    continue
                opcode, payload = self.fragment_opcode, self.fragment_payload
                self.fragment_opcode, self.fragment_payload = None, bytearray()
            elif opcode not in (1, 2) or self.fragment_opcode is not None:
                raise ValueError("Invalid RIGOL WebSocket data frame")
            elif not final:
                self.fragment_opcode, self.fragment_payload = opcode, payload
                continue
            return opcode, bytes(payload)

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        # Unblock the reader thread before closing its buffered file.
        try:
            self.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.stream.close()
        except OSError:
            pass
        try:
            self.connection.close()
        except OSError:
            pass


class BridgeState:
    def __init__(
        self,
        scope_ip: str,
        scope_port: int,
        interval_ms: int,
        allowed_origins: list[str],
        access_key: str,
        runs_directory: Path = DEFAULT_RUNS_DIRECTORY,
    ) -> None:
        self.lock = threading.RLock()
        self.scope_control_lock = threading.Lock()
        self.runs_directory = Path(os.path.abspath(runs_directory))
        self.supply_control_lock = threading.Lock()
        self.generator_control_lock = threading.Lock()
        self.clients: set[WebSocketClient] = set()
        self.scope_ip = scope_ip
        self.scope_port = scope_port
        self.interval_ms = interval_ms
        self.allowed_origins = set(allowed_origins)
        self.access_key = access_key
        self.wake = threading.Event()
        self.stopping = threading.Event()
        self.last_error = ""
        self.last_capture = 0

    def origin_allowed(self, origin: str) -> bool:
        if origin in self.allowed_origins:
            return True
        parsed = urlsplit(origin)
        return (
            parsed.scheme in ("http", "https")
            and parsed.hostname in ("localhost", "127.0.0.1", "::1")
        )

    def request_authorized(self, parsed: ParseResult) -> bool:
        if not self.access_key:
            return True
        values = parse_qs(parsed.query).get("key", [])
        supplied = values[-1] if values else ""
        return hmac.compare_digest(supplied, self.access_key)

    def add_client(self, client: WebSocketClient) -> None:
        with self.lock:
            self.clients.add(client)
        self.wake.set()

    def remove_client(self, client: WebSocketClient) -> None:
        with self.lock:
            self.clients.discard(client)

    def configure(self, command: dict) -> None:
        with self.lock:
            scope_ip = str(command.get("ip", self.scope_ip)).strip()
            ipaddress.ip_address(scope_ip)
            scope_port = int(command.get("port", self.scope_port))
            interval_ms = int(command.get("intervalMs", self.interval_ms))
            if not 1 <= scope_port <= 65535:
                raise ValueError("Scope port must be between 1 and 65535")
            if not 250 <= interval_ms <= 10000:
                raise ValueError("Refresh interval must be between 250 and 10000 ms")
            self.scope_ip = scope_ip
            self.scope_port = scope_port
            self.interval_ms = interval_ms
            self.last_error = ""
        self.wake.set()

    def broadcast(self, message: dict) -> None:
        with self.lock:
            clients = list(self.clients)
        for client in clients:
            try:
                client.send_json(message)
            except (ConnectionError, OSError, ValueError):
                client.close()
                self.remove_client(client)

    def status(self, state: str, message: str) -> None:
        with self.lock:
            scope_ip = self.scope_ip
            interval_ms = self.interval_ms
        self.broadcast({
            "type": "status",
            "state": state,
            "message": message,
            "ip": scope_ip,
            "intervalMs": interval_ms,
            "timestamp": time.time(),
        })

    def run(self) -> None:
        while not self.stopping.is_set():
            with self.lock:
                has_clients = bool(self.clients)
                scope_ip = self.scope_ip
                scope_port = self.scope_port
                interval_ms = self.interval_ms

            if not has_clients:
                self.wake.wait(0.5)
                self.wake.clear()
                continue

            try:
                with self.scope_control_lock:
                    image = RigolScope(scope_ip, scope_port).capture_image()
                self.last_capture = time.time()
                self.last_error = ""
                self.broadcast({
                    "type": "screenshot",
                    "mimeType": "image/jpeg",
                    "data": base64.b64encode(image).decode("ascii"),
                    "capturedAt": self.last_capture,
                    "ip": scope_ip,
                    "model": "RIGOL MHO 5054",
                })
            except Exception as error:  # Keep the bridge alive and report the scope state.
                message = str(error) or error.__class__.__name__
                if message != self.last_error:
                    logging.warning("Scope capture failed: %s", message)
                    self.last_error = message
                self.status("error", message)

            self.wake.wait(interval_ms / 1000)
            self.wake.clear()


class ScopeBridgeHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    bridge: BridgeState

    def log_message(self, _format: str, *_args: object) -> None:
        return

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlsplit(self.path)
        path = parsed.path
        if path == "/health":
            if not self.bridge.request_authorized(parsed):
                self.send_error(401, "Missing or invalid access key")
                return
            payload = json.dumps({
                "status": "ok",
                "bridgeBuild": BRIDGE_BUILD,
                "scopeIp": self.bridge.scope_ip,
                "clients": len(self.bridge.clients),
                **storage_health(self.bridge.runs_directory),
                "scopeBusy": self.bridge.scope_control_lock.locked(),
                "generatorBusy": self.bridge.generator_control_lock.locked(),
                "supplyBusy": self.bridge.supply_control_lock.locked(),
                "quietNoiseSupported": True,
                "quietNoiseVoutSupported": True,
                "quietNoiseSmallSignalSupported": True,
                "quietNoiseWorkingSupported": True,
                "quietNoisePgaSweepSupported": True,
                "quietNoisePeriodicInputSupported": True,
                "quietNoiseAutoMonitorSupported": True,
                "quietNoiseExplicitTimebaseSupported": True,
                "generatorSweepSupported": True,
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        websocket_paths = ("/scope", "/video", "/scope-control", "/generator", "/supply", "/instruments", "/t06", "/t06-batch", "/quiet-noise", "/generator-sweep")
        if path not in websocket_paths or self.headers.get("Upgrade", "").lower() != "websocket":
            payload = (
                b"RIGOL scope bridge is running. Use ws://127.0.0.1:8765/video "
                b"for H.264 video, /scope for screenshots, /scope-control for scope settings, "
                b"/generator for DG4102 control, or /supply for SPD3303X settings."
            )
            self.send_response(426 if path in websocket_paths else 200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        origin = self.headers.get("Origin", "")
        if not self.bridge.origin_allowed(origin):
            self.send_error(403, "Origin is not allowed")
            return
        if not self.bridge.request_authorized(parsed):
            self.send_error(401, "Missing or invalid access key")
            return

        key = self.headers.get("Sec-WebSocket-Key", "")
        if not key:
            self.send_error(400, "Missing Sec-WebSocket-Key")
            return
        accept = base64.b64encode(
            hashlib.sha1(f"{key}{WS_GUID}".encode("ascii")).digest()
        ).decode("ascii")
        self.send_response(101, "Switching Protocols")
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()

        client = WebSocketClient(self.connection, self.rfile, self.wfile)
        if path == "/generator-sweep":
            self.close_connection = True
            serve_generator_sweep(client, self.bridge, RigolScope, RigolGenerator, BRIDGE_BUILD)
            return
        if path == "/quiet-noise":
            self.close_connection = True
            serve_quiet_noise(client, self.bridge, RigolScope, BRIDGE_BUILD)
            return
        if path == "/t06-batch":
            self.close_connection = True
            serve_t06_batch(client, self.bridge, prepare_job=lambda store, command:
                prepare_campaign_job(self.bridge, store, command, SiglentSupply, RigolGenerator),
                cooldown=lambda store, command: cooldown_command(self.bridge, store, command, RigolGenerator))
            return
        if path == "/t06":
            self.close_connection = True
            serve_t06(client, self.bridge, RigolScope, RigolGenerator, BRIDGE_BUILD, supply_class=SiglentSupply)
            return
        if path == "/instruments":
            self.handle_instruments(client)
            return
        if path == "/supply":
            self.handle_supply(client)
            return
        if path == "/scope-control":
            self.handle_scope_control(client)
            return
        if path == "/generator":
            self.handle_generator(client)
            return
        if path == "/video":
            self.relay_video_stream(client, parsed)
            return

        self.bridge.add_client(client)
        with self.bridge.lock:
            client.send_json({
                "type": "status",
                "state": "bridge",
                "message": "本地示波器桥已连接",
                "ip": self.bridge.scope_ip,
                "intervalMs": self.bridge.interval_ms,
                "timestamp": time.time(),
            })

        try:
            while not self.bridge.stopping.is_set():
                opcode, payload = client.read_frame()
                if opcode == 8:
                    break
                if opcode == 9:
                    client.send_frame(10, payload)
                    continue
                if opcode != 1:
                    continue
                try:
                    command = json.loads(payload.decode("utf-8"))
                    if command.get("type") == "configure":
                        self.bridge.configure(command)
                        self.bridge.status("configured", "示波器连接参数已更新")
                    elif command.get("type") == "capture":
                        self.bridge.wake.set()
                    elif command.get("type") == "heartbeat":
                        client.send_json({"type": "heartbeat", "state": "ok"})
                except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
                    client.send_json({"type": "status", "state": "error", "message": str(error)})
        except (ConnectionError, OSError, EOFError, ValueError):
            pass
        finally:
            self.close_connection = True
            self.bridge.remove_client(client)
            client.close()

    def shutdown_instrument(self, name: str, config: object) -> dict:
        result = {"instrument": name, "state": "error"}
        try:
            if not isinstance(config, dict):
                raise ValueError("Missing instrument address")
            ip = str(config.get("ip", "")).strip()
            ipaddress.ip_address(ip)
            port = config.get("port", DEFAULT_GENERATOR_PORT if name == "generator" else 5025)
            if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
                raise ValueError("Invalid instrument port")
            result["ip"] = ip
            lock = {"scope": self.bridge.scope_control_lock, "generator": self.bridge.generator_control_lock,
                    "supply": self.bridge.supply_control_lock}[name]
            if not lock.acquire(timeout=1):
                raise RuntimeError("Instrument is busy; shutdown was not queued. Retry after its operation finishes")
            try:
                if name == "scope":
                    result.update(RigolScope(ip, port).acquisition({"type": "stop"}), state="ok")
                elif name == "supply":
                    result.update(settings=SiglentSupply(ip, port).outputs_off(), state="warning",
                                  message="CH1/CH2 outputs and timers confirmed off. CH3 OFF sent; firmware provides no CH3 status readback")
                else:
                    generator = RigolGenerator(ip, port, timeout_s=3)
                    try:
                        generator.deadline = time.monotonic() + 12
                        parts = generator.query("*IDN?").upper().split(",")
                        if len(parts) < 2 or "RIGOL" not in parts[0] or parts[1].replace(" ", "") != "DG4102":
                            raise ValueError("Expected RIGOL DG4102")
                        # Send OFF to both before readback, so failure on one
                        # query never prevents sending OFF to the other channel.
                        generator.connection.sendall(b":OUTPut1:STATe OFF\n:OUTPut2:STATe OFF\n")
                        outputs = {str(channel): generator.query(f":OUTPut{channel}:STATe?").upper() for channel in (1, 2)}
                        result["outputs"] = outputs
                        if any(value not in ("OFF", "0") for value in outputs.values()):
                            raise RuntimeError("DG4102 output remains on; check the instrument")
                        result["state"] = "ok"
                    finally:
                        generator.close()
            finally:
                lock.release()
        except (OSError, ValueError, RuntimeError, UnicodeError) as error:
            result["message"] = str(error)
        return result

    def handle_instruments(self, client: WebSocketClient) -> None:
        try:
            opcode, payload = client.read_frame()
            command = json.loads(payload.decode("utf-8")) if opcode == 1 else None
            if not isinstance(command, dict) or command.get("type") != "shutdown":
                raise ValueError("Expected an explicit shutdown command")
            # Independent devices must still be stopped if another is offline.
            with ThreadPoolExecutor(max_workers=3) as executor:
                futures = [executor.submit(self.shutdown_instrument, name, command.get(name))
                           for name in ("generator", "supply", "scope")]
                results = [future.result() for future in futures]
            client.send_json({"type": "instruments", "state": "warning" if any(r["state"] != "ok" for r in results) else "ok",
                              "results": results})
        except (OSError, ValueError, RuntimeError, UnicodeError, EOFError) as error:
            try:
                client.send_json({"type": "instruments", "state": "error", "message": str(error)})
            except OSError:
                pass
        finally:
            self.close_connection = True
            client.close()

    def handle_scope_control(self, client: WebSocketClient) -> None:
        try:
            while not self.bridge.stopping.is_set():
                opcode, payload = client.read_frame()
                if opcode == 8:
                    break
                if opcode == 9:
                    client.send_frame(10, payload)
                    continue
                if opcode != 1:
                    continue
                saved_path = None
                stage = 'validating scope request'
                try:
                    command = json.loads(payload.decode("utf-8"))
                    if not isinstance(command, dict):
                        raise ValueError("Scope command must be a JSON object")
                    if command.get("type") == "capture-save":
                        # Validate storage before scope construction or generator reads.
                        maintenance = storage_maintenance_block(self.bridge.runs_directory)
                        if maintenance:
                            raise OSError("External storage is blocked for maintenance: " + maintenance["reason"])
                        if is_managed(self.bridge.runs_directory) and (command.get("protocol") != 3 or command.get("destination") != "bridge"):
                            raise ValueError("Managed external storage requires bridge capture protocol 3; custom browser destinations are disabled")
                        preflight_storage(self.bridge.runs_directory)
                    if command.get("type") == "capture-assess":
                        stage = 'assessing saved CSV files'
                        latest = command.get("latest") is True
                        if command.get("latest") is not None and command.get("latest") is not True:
                            raise ValueError("Invalid latest-run selection")
                        root = self.bridge.runs_directory.resolve()
                        base_name = latest_assessable_run(root) if latest else command.get("baseName")
                        if (command.get("protocol") != 1 or not isinstance(base_name, str)
                                or not re.fullmatch(r"[A-Za-z0-9._-]{1,90}", base_name)
                                or base_name.endswith((".", " ")) or base_name in (".", "..")):
                            raise ValueError("Invalid saved run name")
                        directory = resolve_id(root, base_name, kind="manual")
                        assessment = analyze_capture(directory, base_name)
                        client.send_json({"type": "scope-control", "state": "ok",
                                          "assessment": assessment, "baseName": base_name})
                        continue
                    if command.get("type") == "latency-assess":
                        stage = 'assessing saved latency CSV files'
                        base_name = command.get("baseName")
                        if (command.get("protocol") != 1 or not isinstance(base_name, str)
                                or not re.fullmatch(r"latency_(?:[1-9]\d{0,5}|\d+(?:p\d+)?MHz_\d+(?:p\d+)?Vpp_\d+(?:p\d+)?mV_[1-9]\d{0,5})", base_name)):
                            raise ValueError("Invalid latency run name")
                        root = self.bridge.runs_directory.resolve()
                        directory = resolve_id(root, base_name, kind="manual")
                        if (directory / "INCOMPLETE.txt").exists():
                            raise ValueError("Complete latency run not found")
                        if not all((directory / f"{base_name}_CH{channel}.csv").is_file() for channel in (1, 2, 3, 4)):
                            raise ValueError("Latency run must contain four channel CSV files")
                        assessment = analyze_latency(directory, base_name)
                        client.send_json({"type": "scope-control", "state": "ok",
                                          "latencyAnalysis": assessment, "baseName": base_name})
                        continue
                    ip = str(command.get("ip", self.bridge.scope_ip)).strip()
                    ipaddress.ip_address(ip)
                    port = command.get("port", self.bridge.scope_port)
                    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
                        raise ValueError("Scope port must be an integer between 1 and 65535")
                    if not self.bridge.scope_control_lock.acquire(timeout=1):
                        raise RuntimeError("Oscilloscope is busy; retry after the current operation")
                    try:
                        scope = RigolScope(ip, port)
                        stage = f'communicating with oscilloscope {ip}:{port}'
                        if command.get('type') == 'screen-read':
                            image = scope.capture_image()
                            client.send_json({'type': 'scope-control', 'state': 'ok',
                                              'screenshot': {'type': 'screenshot', 'mimeType': 'image/jpeg',
                                                             'data': base64.b64encode(image).decode('ascii'),
                                                             'capturedAt': time.time()}})
                            continue
                        if command.get("type") == "capture-save":
                            test_type = command.get("testType", "threshold")
                            latency_settings = command.get("latencySettings")
                            if test_type not in ("threshold", "demo", "latency", "pga"):
                                raise ValueError("Invalid capture test type")
                            if command.get("protocol") == 3 and command.get("destination") == "bridge":
                                # The browser never supplies an arbitrary filesystem path.
                                # Validate/reserve the run before stopping the instrument.
                                stage = 'creating capture directory'
                                pga_generator = None
                                if test_type == "pga":
                                    reader = self.capture_generator_reader(command)
                                    pga_generator = reader() if reader is not None else None
                                store = ScopeCaptureStore(self.bridge.runs_directory, command.get("threshold"), command.get("trial"),
                                                          test_type, latency_settings, command.get("chipThresholdMillivolts"),
                                                          command.get("pgaSettings"), pga_generator,
                                                          {key: command[key] for key in ("thresholdEncoding", "chipThresholdCode")
                                                           if key in command} or None)
                                saved_path = str(store.directory)
                                try:
                                    def save_event(event):
                                        store.write_event(event)
                                        progress = {key: value for key, value in event.items() if key not in ("csv", "capture")}
                                        if event["state"] == "capture-start":
                                            progress["capture"] = {key: value for key, value in event["capture"].items() if key != "screenshotJpeg"}
                                        client.connection.settimeout(90)
                                        client.send_json({"type": "scope-control", "state": "capture-progress",
                                                          "event": event["state"], **{key: value for key, value in progress.items() if key != "state"},
                                                          "savedPath": str(store.directory), "baseName": store.base_name, "trial": store.trial})
                                    stage = f'reading stopped oscilloscope {ip}:{port} and saving full memory'
                                    client.send_json({'type': 'scope-control', 'state': 'capture-progress',
                                                      'event': 'capture-preparing', 'savedPath': saved_path,
                                                      'baseName': store.base_name, 'trial': store.trial})
                                    capture = scope.capture_stopped(emit=save_event, generator_reader=self.capture_generator_reader(command),
                                                                    require_latency_inputs=test_type == "latency")
                                    store.close_channel()
                                    stage = 'finalizing capture files'
                                    result = store.finish(capture, str(command.get("build", ""))[:100])
                                    client.send_json({"type": "scope-control", "state": "ok", "capture": result})
                                except (OSError, RuntimeError, ValueError, EOFError) as error:
                                    try:
                                        store.fail(error, stage)
                                    except OSError:
                                        logging.exception('Could not persist capture failure details')
                                    raise
                                finally:
                                    try:
                                        store.close()
                                    finally:
                                        client.connection.settimeout(None)
                                continue
                            if command.get("protocol") != 2:
                                raise ValueError("Full memory export requires the updated page; refresh the page and retry")
                            if test_type in ("latency", "pga"):
                                raise ValueError("Latency and PGA capture require the default bridge runs folder")
                            sequence = 0
                            def emit(event):
                                nonlocal sequence
                                sequence += 1
                                client.connection.settimeout(90)
                                client.send_json({"type": "scope-control", **event, "sequence": sequence})
                                # Disk-write acknowledgement bounds both browser and bridge
                                # memory, even for hundreds of millions of sample points.
                                while True:
                                    opcode, payload = client.read_frame()
                                    if opcode == 9:
                                        client.send_frame(10, payload)
                                        continue
                                    if opcode != 1:
                                        raise ConnectionError("Capture client disconnected before saving the chunk")
                                    ack = json.loads(payload.decode("utf-8"))
                                    if not isinstance(ack, dict) or ack.get("type") != "capture-ack" or ack.get("sequence") != sequence:
                                        raise ValueError("Invalid capture write acknowledgement")
                                    break
                            try:
                                capture = scope.capture_stopped(emit=emit, generator_reader=self.capture_generator_reader(command),
                                                                require_latency_inputs=test_type == "latency")
                            finally:
                                client.connection.settimeout(None)
                            client.send_json({"type": "scope-control", "state": "ok", "capture": capture})
                            continue
                        result = scope.acquisition(command) if command.get("type") in ("run-stop", "single", "acquisition-read", "stop") else scope.configure(command)
                    finally:
                        self.bridge.scope_control_lock.release()
                    client.send_json({
                        "type": "scope-control",
                        "state": "warning" if result["mismatches"] else "ok",
                        "action": command.get("type"),
                        "ip": ip,
                        **result,
                    })
                except (UnicodeError, OSError, RuntimeError, ValueError, EOFError) as error:
                    message = f'{stage}: {str(error) or error.__class__.__name__}'
                    logging.warning('Scope control failed: %s', message)
                    client.send_json({
                        "type": "scope-control",
                        "state": "error",
                        "message": message,
                        **({'savedPath': saved_path} if saved_path else {}),
                    })
        except (ConnectionError, OSError, EOFError, ValueError):
            pass
        finally:
            self.close_connection = True
            client.close()

    def handle_supply(self, client: WebSocketClient) -> None:
        try:
            while not self.bridge.stopping.is_set():
                opcode, payload = client.read_frame()
                if opcode == 8:
                    break
                if opcode == 9:
                    client.send_frame(10, payload)
                    continue
                if opcode != 1:
                    continue
                try:
                    command = json.loads(payload.decode("utf-8"))
                    if not isinstance(command, dict):
                        raise ValueError("Supply command must be a JSON object")
                    ip = str(command.get("ip", "")).strip()
                    ipaddress.ip_address(ip)
                    if not self.bridge.supply_control_lock.acquire(timeout=1):
                        raise RuntimeError("Power supply is busy; retry after the current operation")
                    try:
                        result = SiglentSupply(ip).configure(command)
                    finally:
                        self.bridge.supply_control_lock.release()
                    client.send_json({
                        "type": "supply",
                        "state": "warning" if result["mismatches"] else "ok",
                        **result,
                    })
                except (UnicodeError, OSError, RuntimeError, ValueError) as error:
                    client.send_json({"type": "supply", "state": "error", "message": str(error)})
        except (ConnectionError, OSError, EOFError, ValueError):
            pass
        finally:
            self.close_connection = True
            client.close()

    def capture_generator_reader(self, command):
        if "generator" not in command:
            return None  # Backward compatibility for existing bridge clients.
        config = command["generator"]

        def read():
            snapshot = {"status": "error", "source": "instrument-readback",
                        "queriedAt": time.time()}
            try:
                if not isinstance(config, dict):
                    raise ValueError("Generator configuration is missing")
                ip = str(config.get("ip", "")).strip()
                ipaddress.ip_address(ip)
                port = config.get("port", DEFAULT_GENERATOR_PORT)
                if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
                    raise ValueError("Invalid generator port")
                snapshot.update(ip=ip, port=port, selectedChannel=config.get("selectedChannel"))
                if not self.bridge.generator_control_lock.acquire(timeout=1):
                    raise RuntimeError("Generator is busy; readback unavailable")
                try:
                    generator = RigolGenerator(ip, port, timeout_s=2)
                    try:
                        snapshot.update(generator.snapshot(), status="ok")
                    finally:
                        generator.close()
                finally:
                    self.bridge.generator_control_lock.release()
            except (OSError, ValueError, RuntimeError, UnicodeError) as error:
                snapshot["error"] = str(error)
            snapshot["finishedAt"] = time.time()
            return snapshot

        return read

    def handle_generator(self, client: WebSocketClient) -> None:
        try:
            while not self.bridge.stopping.is_set():
                opcode, payload = client.read_frame()
                if opcode == 8:
                    break
                if opcode == 9:
                    client.send_frame(10, payload)
                    continue
                if opcode != 1:
                    continue
                try:
                    command = json.loads(payload.decode("utf-8"))
                    ip = str(command.get("ip", "")).strip()
                    ipaddress.ip_address(ip)
                    port = int(command.get("port", DEFAULT_GENERATOR_PORT))
                    channel = int(command.get("channel", 1))
                    if not self.bridge.generator_control_lock.acquire(timeout=1):
                        raise RuntimeError("Generator is busy; retry after the current operation")
                    try:
                        generator = RigolGenerator(ip, port)
                        try:
                            action = command.get("type")
                            if action == "apply":
                                settings = generator.apply(
                                    channel=channel,
                                    waveform=str(command.get("waveform", "triangle")),
                                    amplitude_vpp=float(command.get("amplitudeVpp", 1)),
                                    frequency_hz=float(command.get("frequencyHz", 1000)),
                                    load=str(command.get("load", "INF")),
                                    output_enabled=bool(command.get("output", True)),
                                )
                            elif action == "read":
                                settings = generator.read(channel)
                            elif action == "output":
                                enabled = bool(command.get("enabled", False))
                                state = generator.set_output(channel, enabled)
                                settings = {"output": state}
                            else:
                                raise ValueError(f"Unsupported generator action: {action}")
                            client.send_json({
                                "type": "generator",
                                "state": "ok",
                                "action": action,
                                "channel": channel,
                                "ip": ip,
                                "settings": settings,
                            })
                            logging.info("DG4102 %s succeeded at %s channel %d", action, ip, channel)
                        finally:
                            generator.close()
                    finally:
                        self.bridge.generator_control_lock.release()
                except (UnicodeDecodeError, json.JSONDecodeError, OSError, RuntimeError, ValueError) as error:
                    client.send_json({
                        "type": "generator",
                        "state": "error",
                        "message": str(error),
                    })
        except (ConnectionError, OSError, EOFError, ValueError):
            pass
        finally:
            self.close_connection = True
            client.close()

    def relay_video_stream(self, client: WebSocketClient, parsed: ParseResult) -> None:
        query = {key: values[-1] for key, values in parse_qs(parsed.query).items()}
        scope_ip = str(query.get("ip", self.bridge.scope_ip)).strip()
        upstream = None
        try:
            ipaddress.ip_address(scope_ip)
            upstream = UpstreamWebSocket(scope_ip, DEFAULT_VIDEO_PORT)
            upstream.send_text(json.dumps({"type": "SET_ENCODER", "size": None, "rate": None}))
        except Exception as error:
            if upstream is not None:
                upstream.close()
            client.send_json({
                "type": "status",
                "state": "error",
                "message": f"无法连接 RIGOL 实时视频流：{error}",
            })
            self.close_connection = True
            client.close()
            return

        logging.info("Proxying RIGOL H.264 video from %s:%d", scope_ip, DEFAULT_VIDEO_PORT)
        def forward_video():
            try:
                while not self.bridge.stopping.is_set() and not client.closed:
                    opcode, payload = upstream.read_frame()
                    if opcode in (1, 2):
                        client.send_frame(opcode, payload)
                    elif opcode == 8:
                        break
                    elif opcode == 9:
                        # Reply to the instrument that sent the ping.
                        upstream.send_frame(10, payload)
                    elif opcode == 10:
                        client.send_json({"type": "heartbeat", "state": "ok"})
            except (ConnectionError, OSError, EOFError, ValueError) as error:
                logging.info("RIGOL video stream interrupted at %s: %s", scope_ip, error)
                try:
                    client.send_json({"type": "status", "state": "error",
                                      "message": f"RIGOL 实时视频流中断：{error}"})
                except (ConnectionError, OSError):
                    pass
            finally:
                client.close()

        worker = threading.Thread(target=forward_video, name="rigol-video-relay", daemon=True)
        worker.start()
        try:
            # Read the browser side too, so an explicit disconnect releases
            # the instrument stream even when the display sends no frames.
            while not self.bridge.stopping.is_set() and not client.closed:
                opcode, payload = client.read_frame()
                if opcode == 8:
                    break
                if opcode == 9:
                    client.send_frame(10, payload)
                elif opcode == 1:
                    message = json.loads(payload.decode("utf-8"))
                    if isinstance(message, dict) and message.get("type") == "heartbeat":
                        upstream.send_frame(9, b"asc-video-heartbeat")
        except (ConnectionError, OSError, EOFError, ValueError):
            pass
        finally:
            self.close_connection = True
            upstream.close()
            client.close()
            worker.join(timeout=2)


class BridgeHttpServer(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", default="127.0.0.1", help="Bridge bind address")
    parser.add_argument("--port", type=int, default=DEFAULT_BRIDGE_PORT, help="Bridge WebSocket port")
    parser.add_argument("--scope-ip", default=DEFAULT_SCOPE_IP, help="RIGOL oscilloscope IP")
    parser.add_argument("--scope-port", type=int, default=DEFAULT_SCOPE_PORT, help="RIGOL raw SCPI port")
    parser.add_argument("--interval-ms", type=int, default=DEFAULT_INTERVAL_MS, help="Screenshot interval")
    parser.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS_DIRECTORY, help="Source capture directory (default: E:/runs)")
    parser.add_argument("--archive-dir", type=Path, default=DEFAULT_ARCHIVE_DIRECTORY, help="Local lossless campaign archive directory")
    parser.add_argument("--skip-archive-recovery", action="store_true",
                        help="Start the service without resuming existing archive requests")
    parser.add_argument(
        "--allowed-origin",
        action="append",
        dest="allowed_origins",
        default=None,
        help="Allowed browser origin; repeat for multiple origins",
    )
    parser.add_argument(
        "--access-key",
        default=os.environ.get("SIVY_BRIDGE_KEY", ""),
        help="Optional access key; can also be set with SIVY_BRIDGE_KEY",
    )
    parser.add_argument("--tls-cert", default="", help="PEM certificate for direct WSS")
    parser.add_argument("--tls-key", default="", help="PEM private key for direct WSS")
    parser.add_argument(
        "--allow-insecure-remote",
        action="store_true",
        help="Allow a non-loopback plain-WS bind; not recommended",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        ipaddress.ip_address(args.scope_ip)
    except ValueError:
        raise SystemExit(f"Invalid scope IP: {args.scope_ip}")
    if not 250 <= args.interval_ms <= 10000:
        raise SystemExit("--interval-ms must be between 250 and 10000")
    try:
        loopback_bind = ipaddress.ip_address(args.bind).is_loopback
    except ValueError:
        loopback_bind = args.bind.lower() == "localhost"
    if not loopback_bind and not args.allow_insecure_remote:
        if not args.access_key:
            raise SystemExit("Refusing a remote bind without --access-key or SIVY_BRIDGE_KEY")
        if not (args.tls_cert and args.tls_key):
            raise SystemExit(
                "Refusing a remote plain-WS bind. Provide --tls-cert/--tls-key "
                "or use --allow-insecure-remote behind a trusted WSS reverse proxy."
            )
    if bool(args.tls_cert) != bool(args.tls_key):
        raise SystemExit("--tls-cert and --tls-key must be provided together")

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    storage_ready = initialize_storage_for_service(args.runs_dir, args.archive_dir)
    # Resume only unsuspended backup requests after source identity/preflight
    # passed. This never starts a measurement or a historical migration.
    if storage_ready and not getattr(args, "skip_archive_recovery", False) and is_managed(args.runs_dir):
        try:
            from run_archive import retry_pending
            pending = retry_pending(args.archive_dir)
            if pending:
                logging.info("Recovered %d pending lossless archive requests", len(pending))
        except (OSError, ValueError, RuntimeError) as error:
            logging.error("Could not recover pending archive requests: %s", error)
    allowed_origins = args.allowed_origins or [
        "https://bestjourin.github.io",
    ]
    bridge = BridgeState(
        args.scope_ip,
        args.scope_port,
        args.interval_ms,
        allowed_origins,
        args.access_key,
        args.runs_dir,
    )
    worker = threading.Thread(target=bridge.run, name="rigol-scope-poller", daemon=True)
    worker.start()

    handler = type("ConfiguredBridgeHandler", (ScopeBridgeHandler,), {"bridge": bridge})
    try:
        server = BridgeHttpServer((args.bind, args.port), handler)
    except OSError as error:
        raise SystemExit(
            f"Bridge port {args.bind}:{args.port} is already in use. "
            "Close the existing scope bridge window before starting a new one."
        ) from error
    if args.tls_cert and args.tls_key:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(args.tls_cert, args.tls_key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        scheme = "wss"
    else:
        scheme = "ws"
    logging.info(
        "RIGOL bridge ready: %s://%s:%d with /video (MHO5054 H.264), "
        "/scope (MHO5054 JPG), /scope-control (MHO5054 SCPI), /generator (DG4102 SCPI), "
        "/supply (SPD3303X SCPI) -> scope %s:%d",
        scheme,
        args.bind,
        args.port,
        args.scope_ip,
        args.scope_port,
    )
    if args.access_key:
        logging.info("Access key authentication is enabled")
    logging.info("Default scope capture folder on this bridge PC: %s", bridge.runs_directory)
    logging.info("Scope bridge build: %s", BRIDGE_BUILD)
    logging.info("Open the web page and click Connect Scope for the live H.264 view.")
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        bridge.stopping.set()
        bridge.wake.set()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
