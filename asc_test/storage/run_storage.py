"""Stable capture identities, grouped source paths, and managed-drive checks.

Only explicitly configured roots use the managed layout. Acquisition manifests
are never rewritten here; location metadata lives in sidecars and an index.
"""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import importlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import stat
import tempfile
import threading

LAYOUT_VERSION = 1
CONFIG_NAME = ".storage-config.json"
INDEX_NAME = ".storage-index.json"
SIDECAR_NAME = ".storage.json"
SIMPLE_LAYOUT = "simple-groups-v2"
CONDITION_NAME = ".condition.json"
GROUP_NAME = "group.json"
PROJECT_CONFIG_PATH = Path(__file__).resolve().parents[2] / "storage-config.json"
KINDS = frozenset(("batch", "run", "manual"))
_LOCK = threading.RLock()
_HELD_LOCKS = threading.local()
_CONFIGURED_ROOTS = {}
_ID = re.compile(r'[^<>:"/\\|?*\x00-\x1f]{1,180}')
_STAMP = re.compile(r"^\d{8}_\d{6}_\d{6}")
_TIMEZONE = timezone(timedelta(hours=8))


def _absolute(path):
    return Path(os.path.abspath(os.path.expanduser(os.fspath(path))))


def _key(path):
    return os.path.normcase(str(_absolute(path)))


def _project_config(path):
    """Read the local authority before doing *any* stat/read on its source disk."""
    target = _absolute(path)
    local = _absolute(PROJECT_CONFIG_PATH)
    # This file is deliberately local to the application, never sought on source.
    if not local.is_file():
        return None
    config = json.loads(local.read_text(encoding="utf-8-sig"))
    if not isinstance(config, dict) or not isinstance(config.get("sourceRoot"), str):
        raise ValueError(f"Invalid local storage configuration: {local}")
    source = _absolute(config["sourceRoot"])
    if target != source and source not in target.parents:
        return None
    if (config.get("layoutVersion") != LAYOUT_VERSION
            or not isinstance(config.get("archiveRoot"), str)):
        raise ValueError(f"Invalid local storage configuration: {local}")
    maintenance = config.get("maintenance")
    if isinstance(maintenance, dict) and maintenance.get("blocked") is True:
        reason = str(maintenance.get("reason") or "External storage requires inspection")
        raise OSError("External storage is blocked for maintenance: " + reason)
    return config


def _valid_id(value):
    if (not isinstance(value, str) or not _ID.fullmatch(value)
            or value in (".", "..") or value.endswith((".", " "))):
        raise ValueError("Invalid measurement storage identity")
    reserved = {"CON", "PRN", "AUX", "NUL"}
    reserved.update(f"{stem}{n}" for stem in ("COM", "LPT") for n in range(1, 10))
    if value.split(".", 1)[0].upper() in reserved:
        raise ValueError("Reserved measurement storage identity")
    return value


def _safe(path, root=None, *, exists=False):
    path = _absolute(path)
    _project_config(path)
    if root is not None:
        root = _absolute(root)
        try:
            path.relative_to(root)
        except ValueError as error:
            raise ValueError("Measurement path escapes source root") from error
    # Inspect lexical ancestors before resolve(), which would hide junctions.
    for entry in (*reversed(path.parents), path):
        try:
            info = entry.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError(f"Symlink or reparse storage paths are not allowed: {entry}")
    if exists and not path.is_dir():
        raise ValueError(f"Measurement directory was not found: {path}")
    return path


def _mkdir(path, *, exist_ok=True):
    path = _safe(path)
    path.mkdir(parents=True, exist_ok=exist_ok)
    return _safe(path, exists=True)


def _read_json(path):
    _safe(path)
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"Invalid storage JSON object: {path}")
    return value


def _atomic_json(path, value):
    path = _safe(path)
    descriptor, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        _safe(path)
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


@contextmanager
def _locked(root):
    with _LOCK:
        root = _safe(root, exists=True)
        held = getattr(_HELD_LOCKS, "roots", None)
        if held is None:
            held = _HELD_LOCKS.roots = set()
        identity = _key(root)
        if identity in held:
            yield
            return
        with _safe(root / ".storage.lock", root).open("a+b") as stream:
            stream.seek(0, os.SEEK_END)
            if not stream.tell():
                stream.write(b"0")
                stream.flush()
            stream.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
            held.add(identity)
            try:
                yield
            finally:
                held.remove(identity)
                stream.seek(0)
                if os.name == "nt":
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _volume_serial(root):
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes
    serial = wintypes.DWORD()
    volume_path = ctypes.create_unicode_buffer(32768)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    if not kernel.GetVolumePathNameW(str(root), volume_path, len(volume_path)):
        raise OSError(ctypes.get_last_error(), "Cannot identify source storage volume")
    if not kernel.GetVolumeInformationW(volume_path.value, None, 0, ctypes.byref(serial), None, None, None, 0):
        raise OSError(ctypes.get_last_error(), "Cannot read source storage volume identity")
    return f"{serial.value:08X}"


def _config(root):
    authority = _project_config(root)
    root = _safe(root)
    path = _safe(root / CONFIG_NAME, root)
    if not path.exists():
        if authority is not None or _key(root) in _CONFIGURED_ROOTS:
            raise OSError(f"Configured source storage is unavailable or configuration is missing: {root}")
        return None
    config = _read_json(path)
    if (config.get("layoutVersion") != LAYOUT_VERSION
            or not isinstance(config.get("sourceRoot"), str)
            or not isinstance(config.get("archiveRoot"), str)
            or _key(config["sourceRoot"]) != _key(root)):
        raise ValueError(f"Invalid storage configuration: {path}")
    _safe(config["archiveRoot"])
    if authority is not None:
        if (_key(authority["sourceRoot"]) != _key(config["sourceRoot"])
                or _key(authority["archiveRoot"]) != _key(config["archiveRoot"])
                or authority.get("volumeSerialNumber") != config.get("volumeSerialNumber")):
            raise OSError("External storage configuration differs from the authoritative local configuration")
    expected = _CONFIGURED_ROOTS.get(_key(root))
    if expected is not None:
        if (expected.get("layoutVersion") != config.get("layoutVersion")
                or _key(expected["sourceRoot"]) != _key(config["sourceRoot"])
                or _key(expected["archiveRoot"]) != _key(config["archiveRoot"])
                or expected.get("volumeSerialNumber") != config.get("volumeSerialNumber")):
            raise OSError("Managed storage configuration changed during this process; reconnect the configured drive")
    _CONFIGURED_ROOTS[_key(root)] = dict(config)
    return config


def configure_storage(root, archive_root):
    """Enable the managed layout and record the Windows volume identity."""
    authority = _project_config(root)
    root, archive_root = _safe(root), _safe(archive_root)
    if authority is not None and _key(authority["archiveRoot"]) != _key(archive_root):
        raise OSError("Update the authoritative local configuration before changing the archive root")
    if root == archive_root or root in archive_root.parents or archive_root in root.parents:
        raise ValueError("Source and archive roots must be separate directory trees")
    _mkdir(root)
    _mkdir(archive_root)
    with _locked(root):
        current = _config(root)
        serial = _volume_serial(root)
        if authority is not None and authority.get("volumeSerialNumber") != serial:
            raise OSError("External source volume differs from the authoritative local configuration")
        if current is not None and current.get("volumeSerialNumber") not in (None, serial):
            raise OSError("Source drive differs from its saved storage configuration")
        config = {"layoutVersion": LAYOUT_VERSION, "sourceRoot": str(root), "archiveRoot": str(archive_root)}
        if serial is not None:
            config["volumeSerialNumber"] = serial
        _atomic_json(root / CONFIG_NAME, config)
        _CONFIGURED_ROOTS[_key(root)] = dict(config)
        if not (root / INDEX_NAME).exists():
            _atomic_json(root / INDEX_NAME, {"layoutVersion": LAYOUT_VERSION, "entries": {}})
    preflight_storage(root)
    return root


def is_managed(root):
    return _config(root) is not None


def preflight_storage(root):
    """Refuse missing/replaced managed storage and verify a durable write."""
    _project_config(root)
    root = _safe(root)
    config = _config(root)
    if config is None:
        return _mkdir(root)
    _safe(root, exists=True)
    expected = config.get("volumeSerialNumber")
    if expected is not None and expected != _volume_serial(root):
        raise OSError("Source drive identity changed; reconnect the configured removable drive")
    descriptor, name = tempfile.mkstemp(prefix=".storage-write-probe-", dir=root)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(b"storage write probe\n")
            stream.flush()
            os.fsync(stream.fileno())
    finally:
        os.unlink(name)
    return root


ensure_storage_available = preflight_storage
preflight = preflight_storage


def _index(root):
    path = _safe(root / INDEX_NAME, root)
    if not path.exists():
        return {"layoutVersion": LAYOUT_VERSION, "entries": {}}
    value = _read_json(path)
    if value.get("layoutVersion") != LAYOUT_VERSION or not isinstance(value.get("entries"), dict):
        raise ValueError(f"Invalid storage index: {path}")
    return value


def _relative_path(root, value):
    if not isinstance(value, str) or "\\" in value or ":" in value:
        raise ValueError("Invalid indexed storage path")
    relative = PurePosixPath(value)
    if relative.is_absolute() or not relative.parts or any(part in (".", "..") for part in relative.parts):
        raise ValueError("Invalid indexed storage path")
    return _safe(root.joinpath(*relative.parts), root)


def _sidecar(path):
    file = _safe(path / SIDECAR_NAME, path)
    if not file.exists():
        return None
    record = _read_json(file)
    _valid_id(record.get("logicalId"))
    _valid_id(record.get("campaignId"))
    if record.get("kind") not in KINDS or record.get("layoutVersion") != LAYOUT_VERSION:
        raise ValueError(f"Invalid storage sidecar: {file}")
    return record


def _record(root, identity, path, kind, campaign_id):
    identity, campaign_id = _valid_id(identity), _valid_id(campaign_id or identity)
    if kind not in KINDS:
        raise ValueError("Invalid storage kind")
    path = _safe(path, root, exists=True)
    if path == root:
        raise ValueError("A measurement cannot occupy the source root")
    index = _index(root)
    entry = {"path": path.relative_to(root).as_posix(), "kind": kind, "campaignId": campaign_id}
    previous = index["entries"].get(identity)
    if previous is not None and previous != entry:
        raise FileExistsError(f"Measurement identity already registered: {identity}")
    existing = _sidecar(path)
    sidecar = {"layoutVersion": LAYOUT_VERSION, "logicalId": identity,
               "kind": kind, "campaignId": campaign_id}
    if existing is not None:
        if any(existing.get(key) != value for key, value in sidecar.items()):
            raise FileExistsError(f"Measurement directory belongs to another identity: {path}")
        sidecar = {**existing, **sidecar}
    _atomic_json(path / SIDECAR_NAME, sidecar)
    index["entries"][identity] = entry
    _atomic_json(root / INDEX_NAME, index)
    return path


def register_existing(root, logical_id, path, kind, campaign_id=None):
    """Register migrated bytes in place, without changing acquisition JSON."""
    root = preflight_storage(root)
    if not is_managed(root):
        raise ValueError("Configure storage before registering migrated data")
    with _locked(root):
        return _record(root, logical_id, path, kind, campaign_id)


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return format(value, ".5g").replace("+", "")


def _range(values, suffix=""):
    values = sorted({value for value in values if type(value) in (int, float) and math.isfinite(value)})
    if not values:
        return None
    return _number(values[0]) + (("-" + _number(values[-1])) if len(values) > 1 else "") + suffix


def _frequency(values):
    values = [value for value in values if type(value) in (int, float) and math.isfinite(value)]
    if not values:
        return None
    def label(value):
        factor, unit = ((1_000_000, "MHz") if value >= 1_000_000
                        else (1000, "kHz") if value >= 1000 else (1, "Hz"))
        return _number(value / factor) + unit
    low, high = min(values), max(values)
    if low == high:
        return label(low)
    # Each endpoint carries its unit, avoiding ambiguous/scientific ranges.
    return label(low) + "-" + label(high)


def _descriptors(manifest, batch=False):
    settings = [job.get("settings", {}) for job in manifest.get("jobs", []) if isinstance(job, dict)] if batch else []
    if not settings:
        settings = [manifest.get("settings") or manifest.get("latencySettings")
                    or manifest.get("pgaSettings") or manifest]
    settings = [value for value in settings if isinstance(value, dict)]
    gains = [value.get("gainCode") for value in settings]
    gains += manifest.get("gainCodes", []) if isinstance(manifest.get("gainCodes"), list) else []
    amplitudes = [value.get("amplitudeVpp", manifest.get("amplitudeVpp")) for value in settings]
    frequencies = [value.get("frequencyHz", manifest.get("frequencyHz")) for value in settings]
    generator = manifest.get("generator")
    if isinstance(generator, dict):
        channels = generator.get("channels", [])
        selected = generator.get("selectedChannel")
        for value in channels if isinstance(channels, list) else []:
            if isinstance(value, dict) and (selected is None or value.get("channel") == selected):
                amplitudes.append(value.get("amplitudeVpp"))
                frequencies.append(value.get("frequencyHz"))
    vrhs = [value.get("vrhMode", manifest.get("vrhMode")) for value in settings]
    vrhs += manifest.get("vrhModes", []) if isinstance(manifest.get("vrhModes"), list) else []
    first, last = manifest.get("firstCode"), manifest.get("lastCode")
    if batch and (first is None or last is None):
        firsts = [job.get("firstCode") for job in manifest.get("jobs", []) if isinstance(job, dict)]
        lasts = [job.get("lastCode") for job in manifest.get("jobs", []) if isinstance(job, dict)]
        firsts, lasts = [v for v in firsts if type(v) is int], [v for v in lasts if type(v) is int]
        first, last = min(firsts, default=None), max(lasts, default=None)
    parts = []
    if value := _range(gains):
        parts.append("PGA" + value)
    if value := _range(amplitudes, "Vpp"):
        parts.append("IN" + value)
    if value := _frequency(frequencies):
        parts.append("F" + value)
    if type(first) is int and type(last) is int and 0 <= first <= last <= 255:
        parts.append(f"TH{first:02X}-{last:02X}")
    else:
        threshold = manifest.get("chipThresholdMillivolts", manifest.get("thresholdMillivolts"))
        if threshold is None:
            threshold = next((value.get("thresholdMillivolts") for value in settings
                              if value.get("thresholdMillivolts") is not None), None)
        if _number(threshold) is not None:
            parts.append("TH" + _number(threshold) + "mV")
    numeric_vrh = sorted({value for value in vrhs if type(value) is int})
    if numeric_vrh:
        parts.append("VRH" + "-".join({0: "int", 1: "int01", 2: "ext", 3: "out"}.get(v, str(v)) for v in numeric_vrh))
    if type(first) is int and type(last) is int and 0 <= first <= last <= 255:
        encoding = manifest.get("thresholdEncoding")
        if encoding in ("code-times-8mv-v2", "code-plus-one-times-8mv-v1"):
            offset = 1 if encoding == "code-plus-one-times-8mv-v1" else 0
            parts.append(f"NOM{(first + offset) * 8}-{(last + offset) * 8}mV")
    return parts


def _folder(identity, manifest, batch=False, manual=False):
    identity = _valid_id(identity)
    timestamp = _STAMP.match(identity)
    if timestamp:
        stamp = timestamp.group()
    else:
        started = manifest.get("startedAt", manifest.get("captureTime", manifest.get("savedTime")))
        try:
            when = datetime.fromisoformat(str(started).replace("Z", "+00:00"))
        except (ValueError, TypeError):
            when = datetime.now(_TIMEZONE)
        if when.tzinfo is None:
            when = when.replace(tzinfo=_TIMEZONE)
        stamp = when.astimezone(_TIMEZONE).strftime("%Y%m%d_%H%M%S_%f")
    test = manifest.get("testItem") or manifest.get("testType") or ("manual" if manual else "T06_batch" if batch else "T06_CH1_baseline")
    baseline_match = re.fullmatch(r"T06_CH([0-3])_baseline", str(test))
    if baseline_match:
        test = f"T06CH{baseline_match.group(1)}baseline"
    test = {"T06_CH1_baseline": "T06baseline", "T06_batch": "T06batch",
            "T06_PGA_compare": "T06PGAcompare"}.get(str(test), str(test))
    test = re.sub(r"[^A-Za-z0-9.-]+", "", test)[:22] or "capture"
    cap, result = (100 if batch else 90), f"{stamp}_{test}"
    parts = _descriptors(manifest, batch)
    if manual:
        import hashlib
        # Always reserve this identity suffix even for long descriptive settings.
        suffix = "_id" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:8]
        cap -= len(suffix)
    for part in parts:
        if len(result) + len(part) + 1 <= cap:
            result += "_" + part
    return result + suffix if manual else result


def batch_folder_name(batch_id, manifest):
    when = _measurement_time(batch_id, manifest)
    test = "16档PGA对比" if manifest.get("testItem") == "T06_PGA_compare" else "T06大测试"
    jobs = manifest.get("jobs", [])
    modes = {job.get("settings", {}).get("vrhMode") for job in jobs if isinstance(job, dict)}
    modes.update(manifest.get("vrhModes", []))
    label = "内部VRH" if modes <= {0, 1} and modes else "外部VRH" if modes == {2} else "内外VRH" if modes else "VRH待确认"
    return f"{when:%Y-%m-%d_%H-%M-%S}_{test}_{len(jobs)}组_{label}"


def run_folder_name(run_id, manifest):
    when = _measurement_time(run_id, manifest)
    return _condition_folder_name(1, when, manifest, standalone=True)


def _measurement_time(identity, manifest):
    started = manifest.get("startedAt", manifest.get("captureTime", manifest.get("savedTime")))
    try:
        when = datetime.fromisoformat(str(started).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        match = _STAMP.match(str(identity))
        when = datetime.strptime(match.group(), "%Y%m%d_%H%M%S_%f") if match else datetime.now(_TIMEZONE)
    if when.tzinfo is None:
        when = when.replace(tzinfo=_TIMEZONE)
    return when.astimezone(_TIMEZONE)


def _job_id(job, ordinal):
    return _valid_id(job.get("id") or f"job_{ordinal:03d}")


def _planned_jobs(manifest):
    jobs = manifest.get("jobs", [])
    if not isinstance(jobs, list):
        raise ValueError("Batch jobs must be a list")
    seen = set()
    for ordinal, job in enumerate(jobs, 1):
        if not isinstance(job, dict) or not isinstance(job.get("settings", {}), dict):
            raise ValueError("Invalid planned measurement group")
        identity = _job_id(job, ordinal)
        if identity in seen:
            raise ValueError("Duplicate planned measurement group identity")
        seen.add(identity)
        yield ordinal, identity, job


def _planned_fields(batch_id, job_id, ordinal, job, manifest, planned_at):
    value = {"schemaVersion": 1, "physicalLayout": SIMPLE_LAYOUT,
             "batchId": batch_id, "jobId": job_id, "groupNumber": ordinal,
             "plannedAt": planned_at, "settings": job.get("settings", {}),
             "firstCode": job.get("firstCode", manifest.get("firstCode", 1)),
             "lastCode": job.get("lastCode", manifest.get("lastCode", 255))}
    for key in ("phase", "supplyAction", "powerAction", "thresholdEncoding"):
        if key in job or key in manifest:
            value[key] = job.get(key, manifest.get(key))
    return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))


def _condition_folder_name(ordinal, when, job, standalone=False):
    settings = job.get("settings", {})
    code = settings.get("gainCode", job.get("gainCode"))
    gains = (.5, 2 / 3, .8, 1, 4 / 3, 2, 8 / 3, 4, .25, 1 / 3, .4, .5, 2 / 3, 1, 4 / 3, 2)
    gain = gains[code] if type(code) is int and 0 <= code < len(gains) else settings.get("nominalGain")
    pga = f"PGA{code}码{_number(gain)}倍" if gain is not None else "PGA待确认"
    amplitude = settings.get("amplitudeVpp", job.get("amplitudeVpp"))
    frequency = settings.get("frequencyHz", job.get("frequencyHz"))
    vrh = settings.get("vrhMode", job.get("vrhMode"))
    vrh_label = {0: "内部VRH", 1: "内部01VRH", 2: "外部VRH", 3: "VRH输出"}.get(vrh, "VRH待确认")
    first, last = job.get("firstCode", 1), job.get("lastCode", 255)
    threshold = f"阈值{first:02X}-{last:02X}" if type(first) is int and type(last) is int else "阈值待确认"
    if standalone and job.get("testItem") == "quiet_noise_pga":
        noise = job.get("noiseSettings", {})
        blocks = noise.get("blocks")
        seconds = noise.get("windowSeconds")
        duration = _number(seconds * 1000) if type(seconds) in (int, float) else "待确认"
        channel = job.get("chipChannel", 1)
        if type(channel) is not int or channel not in range(4):
            raise ValueError("Invalid PGA VOUT ASC chip channel")
        return (f"16档PGA_VDIFF工作波形_{when:%Y-%m-%d_%H-%M-%S}_ASC-CH{channel}_"
                f"{blocks}块每档_每块{duration}ms")
    if standalone and job.get("testItem") == "generator_sweep":
        sweep = job.get("sweepSettings", {})
        axis = "幅值" if sweep.get("axis") == "amplitude" else "频率"
        channel = job.get("chipChannel", 1)
        count = len(job.get("plan", []))
        return f"脉冲边界扫描_{axis}_{when:%Y-%m-%d_%H-%M-%S}_ASC-CH{channel}_{pga}_{count}档"
    if standalone and job.get("testItem") == "quiet_noise":
        channel = job.get("chipChannel", 1)
        if type(channel) is not int or channel not in range(4):
            raise ValueError("Invalid quiet-noise ASC chip channel")
        noise = job.get("noiseSettings", {})
        vout = noise.get("measurementMode", "events") == "vout"
        working = noise.get("measurementMode") == "working"
        small_signal = noise.get("inputCondition", "small-signal" if working else "quiet") == "small-signal"
        periodic_input = noise.get("inputCondition") == "periodic-input"
        mode_name = ("VOUT正常残差噪声" if noise.get("voutSamplePd", 1) == 0 else "VOUT连续监控噪声") if vout else "静态噪声"
        if vout and noise.get("inputCondition") == "quiet":
            mode_name = "零差分VDIFF波动"
        if small_signal:
            mode_name = "工作重构与重复性" if working else ("小信号VOUT工作波动" if vout else "小信号事件观察")
        if periodic_input:
            mode_name = "VDIFF工作波形" if vout else "周期输入工作重构" if working else "周期输入事件观察"
        blocks = noise.get("blocks", settings.get("blocks"))
        seconds = noise.get("windowSeconds", settings.get("windowSeconds"))
        duration = _number(seconds * 1000) if type(seconds) in (int, float) else None
        input_label = "同共模零差分"
        if small_signal:
            declared_frequency = _frequency([noise.get("inputFrequencyHz")])
            input_label = "保留小输入_" + ("声明" + declared_frequency if declared_frequency else "频率见记录")
        if periodic_input:
            declared_frequency = _frequency([noise.get("inputFrequencyHz")])
            declared_amplitude = _number(noise.get("inputAmplitudeVpp"))
            input_label = "外部周期输入" + ("_声明发生器" + declared_amplitude + "Vpp" if declared_amplitude else "")
            input_label += "_" + ("声明" + declared_frequency if declared_frequency else "频率见记录")
        parts = [f"{mode_name}_{when:%Y-%m-%d_%H-%M-%S}", f"ASC-CH{channel}", pga,
                 input_label, vrh_label, threshold,
                 f"{blocks}块" if type(blocks) is int else "分块采集",
                 f"每块{duration}ms" if duration is not None else "窗口见记录"]
        return "_".join(parts)
    prefix = f"单组测试_{when:%Y-%m-%d_%H-%M-%S}" if standalone else f"第{ordinal:03d}组_{when:%Y-%m-%d_%H-%M}"
    parts = [prefix, pga, "输入" + (_number(amplitude) or "待确认") + "Vpp",
             _frequency([frequency]) or "频率待确认", vrh_label, threshold]
    if standalone:
        channel = job.get("chipChannel", 1)
        if type(channel) is not int or channel not in range(4):
            raise ValueError("Invalid standalone ASC chip channel")
        parts.insert(1, f"ASC-CH{channel}")
    supply = job.get("supplyAction", job.get("campaignCondition", {}).get("supplyAction", {}))
    if isinstance(supply, dict) and supply:
        voltage = supply.get("voltageVolts")
        parts.append("供电" + ((_number(voltage) + "V") if _number(voltage) is not None else "初始值"))
    levels = settings.get("powerLevels")
    if isinstance(levels, dict) and levels:
        labels = {"pwrCtl": "全局", "ampIn": "输入", "pga": "放大", "sampAmp": "采样", "comp": "比较"}
        action_labels = {"pwrCtl": "全局偏置", "ampIn": "输入运放", "pga": "PGA偏置",
                         "sampAmp": "采样运放", "comp": "比较器"}
        values = [(key, (value + 1) * 25) for key, value in levels.items() if type(value) is int]
        action = job.get("powerAction", job.get("campaignCondition", {}).get("powerAction", {}))
        if isinstance(action, dict) and action.get("mode") == "set-levels" and action.get("field") in action_labels:
            parts += [f"{action_labels[action['field']]}{_number(action.get('percent'))}%",
                      f"其余{_number(action.get('otherFieldsPercent', 100))}%"]
        elif isinstance(action, dict) and action.get("field") == "all" and action.get("mode") == "set-levels":
            parts.append(f"五项偏置{_number(action.get('percent'))}%")
        elif values and len({value for _, value in values}) == 1:
            parts.append(f"五项偏置{values[0][1]}%")
        elif values:
            parts.append("偏置" + "-".join(f"{labels.get(key, key)}{value}%" for key, value in values))
    result = "_".join(parts)
    if len(result) > 135:
        raise ValueError("Readable measurement group name exceeds 135 characters")
    return result


def _write_if_changed(path, value):
    if path.exists() and _read_json(path) == value:
        return False
    _atomic_json(path, value)
    return True


def _group_document(slot, job, previous=None):
    value = {**slot, "description": "此目录对应一个计划测试组；目录时间为计划创建时间，实际采集时间见 run.json。",
             "status": job.get("status", "planned"), "planStatus": job.get("status", "planned"),
             "skipReason": job.get("skipReason"), "completedCaptures": job.get("completedCaptures", 0),
             "plannedThresholdCodes": {"first": slot["firstCode"], "last": slot["lastCode"]}}
    for key in ("skippedCaptures", "skipDecision", "skippedRanges", "pruningDecision", "message"):
        if key in job:
            value[key] = job[key]
    if isinstance(previous, dict):
        for key in ("runName", "actualPath", "actualStartedAt", "actualEndedAt", "actualStatus",
                    "actualCompletedCaptures", "actualNextCode", "actualMessage"):
            if key in previous:
                value[key] = previous[key]
        if previous.get("actualStatus") is not None and value["planStatus"] not in ("complete", "skipped"):
            value["status"] = previous["actualStatus"]
            value["completedCaptures"] = previous.get("actualCompletedCaptures", value["completedCaptures"])
    return value


def _slot_folders(batch):
    for path in batch.iterdir():
        _safe(path, batch)
        if path.is_dir() and (path / CONDITION_NAME).exists():
            _safe(path, batch, exists=True)
            yield path, _read_json(path / CONDITION_NAME)


def _sync_batch_groups_unlocked(path, manifest):
    record = _sidecar(path)
    if record is None or record.get("physicalLayout") != SIMPLE_LAYOUT:
        return
    batch_id = record["logicalId"]
    if manifest.get("id", batch_id) != batch_id:
        raise ValueError("Batch group synchronization identity mismatch")
    slots = {}
    for folder, slot in _slot_folders(path):
        if slot.get("batchId") != batch_id or slot.get("jobId") in slots:
            raise ValueError("Invalid or duplicate planned group slot")
        slots[slot["jobId"]] = (folder, slot)
    planned_at = _measurement_time(batch_id, manifest).isoformat()
    jobs = list(_planned_jobs(manifest))
    if len(slots) != len(jobs):
        raise ValueError("Planned group folder count differs from the saved batch plan")
    for ordinal, job_id, job in jobs:
        if job_id not in slots:
            raise ValueError("Planned group folder was not found")
        folder, slot = slots[job_id]
        expected = _planned_fields(batch_id, job_id, ordinal, job, manifest, planned_at)
        if any(slot.get(key) != value for key, value in expected.items()):
            raise ValueError("Planned group settings cannot change after folder creation")
        slot = {**slot, "status": job.get("status", "planned")}
        if "skipReason" in job:
            slot["skipReason"] = job["skipReason"]
        _write_if_changed(folder / CONDITION_NAME, slot)
        group_path = folder / GROUP_NAME
        previous = _read_json(group_path) if group_path.exists() else None
        _write_if_changed(group_path, _group_document(slot, job, previous))


def sync_batch_groups(path, manifest):
    """Mirror batch status into existing direct slots; legacy layouts are no-ops."""
    path = _safe(path, exists=True)
    record = _sidecar(path)
    if record is None or record.get("physicalLayout") != SIMPLE_LAYOUT:
        return
    root = _managed_ancestor(path)
    if root is None:
        return
    with _locked(root):
        _sync_batch_groups_unlocked(path, manifest)


def sync_run_group(path, manifest):
    """Mirror actual run progress without reopening or changing batch.json."""
    path = _safe(path, exists=True)
    if not (path / CONDITION_NAME).exists():
        return
    record, slot = _sidecar(path), _read_json(path / CONDITION_NAME)
    if record is None or record.get("physicalLayout") != SIMPLE_LAYOUT:
        return
    if slot.get("runName") != record["logicalId"] or manifest.get("runName", record["logicalId"]) != record["logicalId"]:
        raise ValueError("Actual run differs from its planned group binding")
    root = _managed_ancestor(path)
    with _locked(root):
        group = _read_json(path / GROUP_NAME)
        captures = manifest.get("captures", [])
        completed = len(captures) if isinstance(captures, list) else 0
        group.update(runName=record["logicalId"], actualPath=str(path),
                     actualStatus=manifest.get("status"), actualCompletedCaptures=completed,
                     actualStartedAt=manifest.get("startedAt"), actualEndedAt=manifest.get("endedAt"),
                     actualMessage=manifest.get("message"), status=manifest.get("status", group.get("status")),
                     completedCaptures=completed)
        _write_if_changed(path / GROUP_NAME, group)


def _exclusive_name(parent, name, identity):
    """Use readable seconds first, adding the original microseconds on collision."""
    path = parent / name
    if not path.exists():
        return path
    match = _STAMP.match(identity)
    suffix = "_" + (match.group()[-6:] if match else "重复")
    path = parent / (name + suffix)
    number = 2
    while path.exists():
        path = parent / (name + suffix + f"_{number}")
        number += 1
    if len(path.name) > 135:
        raise ValueError("Measurement directory collision suffix exceeds name budget")
    return path


def _create_group_slots(path, batch_id, manifest):
    when = _measurement_time(batch_id, manifest)
    planned_at = when.isoformat()
    for ordinal, job_id, job in _planned_jobs(manifest):
        slot = _planned_fields(batch_id, job_id, ordinal, job, manifest, planned_at)
        named_job = {**job, "firstCode": slot["firstCode"], "lastCode": slot["lastCode"]}
        folder = _mkdir(path / _condition_folder_name(ordinal, when, named_job), exist_ok=False)
        slot["status"] = job.get("status", "planned")
        if "skipReason" in job:
            slot["skipReason"] = job["skipReason"]
        _atomic_json(folder / CONDITION_NAME, slot)
        _atomic_json(folder / GROUP_NAME, _group_document(slot, job))
        # Skipped/planned groups deserve the same readable explanation as runs.
        from asc_test.storage.run_folder_guide import write_folder_guide
        guide_manifest = {**job, **slot, "testItem": "T06_CH1_baseline",
                          "batchContext": {"batchId": batch_id, "jobId": job_id},
                          "plannedAt": planned_at, "physicalLayout": SIMPLE_LAYOUT}
        write_folder_guide(folder, job_id, guide_manifest, "run")


def _claim_group_slot(root, parent, run_id, manifest):
    batch_id = manifest["batchContext"]["batchId"]
    job_id = _valid_id(manifest["batchContext"].get("jobId"))
    candidates = [(path, slot) for path, slot in _slot_folders(parent) if slot.get("jobId") == job_id]
    if len(candidates) != 1:
        raise ValueError("Matching planned measurement group was not found")
    path, slot = candidates[0]
    if (slot.get("batchId") != batch_id or slot.get("physicalLayout") != SIMPLE_LAYOUT
            or slot.get("firstCode") != manifest.get("firstCode")
            or slot.get("lastCode") != manifest.get("lastCode")):
        raise ValueError("Run threshold range or batch differs from its planned group")
    if slot.get("status") == "skipped":
        raise ValueError("A skipped planned measurement group cannot acquire a run")
    settings = manifest.get("settings")
    if not isinstance(settings, dict) or any(settings.get(key) != value for key, value in slot["settings"].items()):
        raise ValueError("Run settings differ from the planned measurement group")
    campaign = manifest.get("campaignCondition", {})
    for key in ("phase", "supplyAction", "powerAction"):
        if key in slot and campaign.get(key) != slot[key] and manifest.get(key) != slot[key]:
            raise ValueError("Run supply or power condition differs from its planned measurement group")
    if slot.get("runName") is not None or _sidecar(path) is not None or (path / "run.json").exists():
        raise FileExistsError("Planned measurement group already contains an actual run; resume it instead")
    allowed = {CONDITION_NAME, GROUP_NAME, "README_文件说明.txt"}
    if any(entry.name not in allowed for entry in path.iterdir()):
        raise FileExistsError("Planned measurement group contains unexpected source files")
    slot["runName"] = run_id
    _atomic_json(path / CONDITION_NAME, slot)
    _record(root, run_id, path, "run", batch_id)
    sidecar = _sidecar(path)
    sidecar["physicalLayout"] = SIMPLE_LAYOUT
    _atomic_json(path / SIDECAR_NAME, sidecar)
    sync_run_group(path, {**manifest, "runName": run_id})
    return path


def _create(root, identity, manifest, kind):
    identity = _valid_id(identity)
    root = preflight_storage(root)
    if not is_managed(root):
        return _mkdir(root / identity, exist_ok=False)
    with _locked(root):
        if identity in _index(root)["entries"] or (root / identity).exists():
            raise FileExistsError(f"Measurement identity already exists: {identity}")
        if _recover_index(root, identity, None) is not None:
            raise FileExistsError(f"Measurement identity already exists: {identity}")
        campaign_id = identity
        if kind == "batch":
            # Validate the complete plan before leaving an allocated directory.
            list(_planned_jobs(manifest))
            path = _exclusive_name(root, batch_folder_name(identity, manifest), identity)
        elif kind == "run" and isinstance(manifest.get("batchContext"), dict):
            campaign_id = _valid_id(manifest["batchContext"].get("batchId"))
            parent = resolve_id(root, campaign_id, kind="batch")
            if (_sidecar(parent) or {}).get("physicalLayout") == SIMPLE_LAYOUT:
                path = _claim_group_slot(root, parent, identity, manifest)
                from asc_test.storage.run_folder_guide import write_folder_guide
                write_folder_guide(path, identity, manifest, kind)
                return path
            # A saved older batch keeps its established folder layout.
            path = parent / "conditions" / _folder(identity, manifest)
        elif kind == "manual":
            path = root / _folder(identity, manifest, manual=True)
        else:
            path = _exclusive_name(root, run_folder_name(identity, manifest), identity)
        _mkdir(path, exist_ok=False)
        _record(root, identity, path, kind, campaign_id)
        if kind == "batch":
            sidecar = _sidecar(path)
            sidecar["physicalLayout"] = SIMPLE_LAYOUT
            _atomic_json(path / SIDECAR_NAME, sidecar)
            _create_group_slots(path, identity, manifest)
        # A readable guide is part of every newly-created managed directory.
        # Existing directories and original measurement files are never renamed.
        from asc_test.storage.run_folder_guide import write_folder_guide
        write_folder_guide(path, identity, manifest, kind)
        return path


def create_batch_path(root, batch_id, manifest):
    return _create(root, batch_id, manifest, "batch")


def create_run_path(root, run_id, manifest):
    return _create(root, run_id, manifest, "run")


def create_manual_path(root, base_name, metadata):
    return _create(root, base_name, metadata, "manual")


def logical_id(path, manifest=None):
    path = _safe(path)
    record = _sidecar(path) if path.is_dir() else None
    if record is not None:
        return record["logicalId"]
    if isinstance(manifest, dict):
        for key in ("id", "runName", "runId", "baseName"):
            if manifest.get(key) is not None:
                return _valid_id(manifest[key])
    return _valid_id(path.name)


def _legacy_kind(path):
    if path.name.startswith(".") or path.name.lower() in {"analysis", "conditions", "archives"}:
        return None
    if (path / "batch.json").is_file() or re.fullmatch(r"\d{8}_\d{6}_\d{6}_T06_(?:batch|PGA_compare)", path.name):
        return "batch"
    if (path / "run.json").is_file() or re.fullmatch(r"\d{8}_\d{6}_\d{6}_T06_CH[0-3]_baseline", path.name):
        return "run"
    if (path / f"{path.name}.json").is_file() or (path / "INCOMPLETE.txt").is_file():
        return "manual"
    if any(path.glob(f"{path.name}_CH*.csv")):
        return "manual"
    return None


def _registered_folders(root):
    """Discover direct groups and marked containers, never code leaves."""
    for parent in root.iterdir():
        # Concurrent preflight checks create/remove hidden write probes. Ignore
        # them before stat: the probe may disappear after directory enumeration.
        if parent.name.startswith("."):
            continue
        if parent.is_symlink() or getattr(parent.lstat(), "st_file_attributes", 0) & 0x400:
            continue
        if not parent.is_dir():
            continue
        _safe(parent, root, exists=True)
        record = _sidecar(parent)
        if record is not None:
            yield parent, record
        direct_groups = (record is not None and record.get("physicalLayout") == SIMPLE_LAYOUT
                         and (record.get("kind") == "batch"
                              or record.get("kind") == "manual"
                              and record.get("organizationalContainer") is True))
        if direct_groups:
            for child in parent.iterdir():
                if child.is_symlink() or getattr(child.lstat(), "st_file_attributes", 0) & 0x400:
                    continue
                if child.is_dir() and child.name != "conditions":
                    child_record = _sidecar(child)
                    if child_record is not None:
                        yield _safe(child, root, exists=True), child_record
        conditions = parent / "conditions"
        if not conditions.exists():
            continue
        _safe(conditions, root, exists=True)
        for child in conditions.iterdir():
            if child.is_symlink() or getattr(child.lstat(), "st_file_attributes", 0) & 0x400:
                continue
            if not child.is_dir():
                continue
            _safe(child, root, exists=True)
            record = _sidecar(child)
            if record is not None:
                yield child, record


def _recover_index(root, identity, kind):
    """Repair a crash between atomic sidecar and index replacements."""
    matches = [(path, record) for path, record in _registered_folders(root)
               if record["logicalId"] == identity]
    if len(matches) > 1:
        raise ValueError("Multiple storage directories claim the same measurement identity")
    if not matches:
        return None
    path, record = matches[0]
    if kind is not None and kind != record["kind"]:
        raise ValueError("Measurement kind differs from its storage identity")
    with _locked(root):
        _record(root, identity, path, record["kind"], record["campaignId"])
    return path


def resolve_id(root, logical_id, kind=None):
    identity = _valid_id(logical_id)
    if kind is not None and kind not in KINDS:
        raise ValueError("Invalid storage kind")
    root = _safe(root)
    if is_managed(root):
        entry = _index(root)["entries"].get(identity)
        if entry is not None:
            if not isinstance(entry, dict) or entry.get("kind") not in KINDS:
                raise ValueError("Invalid storage index entry")
            if kind is not None and entry["kind"] != kind:
                raise ValueError("Measurement kind differs from its storage identity")
            path = _relative_path(root, entry.get("path"))
            _safe(path, root, exists=True)
            record = _sidecar(path)
            if (record is None or record["logicalId"] != identity or record["kind"] != entry["kind"]
                    or record["campaignId"] != entry.get("campaignId")):
                raise ValueError("Storage sidecar and index identity differ")
            return path
        recovered = _recover_index(root, identity, kind)
        if recovered is not None:
            return recovered
    path = _safe(root / identity, root, exists=True)
    actual_kind = _legacy_kind(path)
    if kind is not None and actual_kind is not None and kind != actual_kind:
        raise ValueError("Measurement kind differs from its storage identity")
    return path


def iter_runs(root, kind=None):
    if kind is not None and kind not in KINDS:
        raise ValueError("Invalid storage kind")
    root = _safe(root)
    managed = is_managed(root)
    if not root.exists():
        return
    found = {}
    if managed:
        for identity, entry in _index(root)["entries"].items():
            _valid_id(identity)
            if not isinstance(entry, dict) or entry.get("kind") not in KINDS:
                raise ValueError("Invalid storage index entry")
            if kind is None or entry["kind"] == kind:
                found[identity] = resolve_id(root, identity, kind)
        for path, record in _registered_folders(root):
            identity = record["logicalId"]
            if kind is None or kind == record["kind"]:
                if identity in found and found[identity] != path:
                    raise ValueError("Multiple storage directories claim the same measurement identity")
                if identity not in found:
                    found[identity] = _recover_index(root, identity, kind)
    for path in root.iterdir():
        if path.is_symlink() or getattr(path.lstat(), "st_file_attributes", 0) & 0x400:
            continue
        if not path.is_dir():
            continue
        record = _sidecar(path)
        if record is not None:
            if kind is None or kind == record["kind"]:
                found.setdefault(record["logicalId"], _safe(path, root, exists=True))
            continue
        actual_kind = _legacy_kind(path)
        if actual_kind is not None and (kind is None or actual_kind == kind):
            try:
                identity = _valid_id(path.name)
            except ValueError:
                continue
            found.setdefault(identity, _safe(path, root, exists=True))
    yield from sorted(found.items(), reverse=True)


def _managed_ancestor(path):
    path = _safe(path)
    for candidate in (path, *path.parents):
        if (candidate / CONFIG_NAME).exists() or _key(candidate) in _CONFIGURED_ROOTS:
            _config(candidate)
            return candidate
    return None


def campaign_path(path):
    path = _safe(path, exists=True)
    root = _managed_ancestor(path)
    if root is None:
        return path
    for candidate in (path, *path.parents):
        if candidate == root:
            break
        record = _sidecar(candidate)
        if record is not None:
            return resolve_id(root, record["campaignId"])
    raise ValueError("No registered measurement campaign contains this path")


def request_archive(path):
    """Schedule one campaign snapshot; archive failures deliberately propagate."""
    path = _safe(path, exists=True)
    if _managed_ancestor(path) is None:
        return {"status": "not-managed", "requested": False}
    campaign = campaign_path(path)
    return importlib.import_module("run_archive").request_archive(campaign)
