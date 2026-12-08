"""Lossless per-campaign archives; importable by the Python 3.12 bridge.

Compression runs in an independent Python 3.14 process, using streaming tar and
Zstandard level 9 with frame checksums. A verified archive is replaced only after
all archived file SHA-256 values and the source snapshot have been checked.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

ARCHIVE_VERSION = 1
COMPRESSION_LEVEL = 9
MANIFEST_NAME = ".archive-integrity.json"
STATUS_NAME = ".archive-status.json"
REQUEST_NAME = ".archive-request.json"
WORKER_LOCK = ".archive-worker.lock"
WRITE_LOCK = ".archive-write.lock"
GLOBAL_LOCK = ".archive-io.lock"
_TRANSIENT = {STATUS_NAME, REQUEST_NAME, WORKER_LOCK, WRITE_LOCK}
PROJECT_CONFIG_PATH = Path(os.path.abspath(__file__)).parent / "storage-config.json"


def _absolute(path):
    """Lexical normalization only: resolving can touch an unhealthy drive."""
    return Path(os.path.abspath(os.path.expanduser(os.fspath(path))))


def _same_or_child(path, root):
    path, root = _absolute(path), _absolute(root)
    try:
        return os.path.commonpath((os.path.normcase(str(path)), os.path.normcase(str(root)))) == os.path.normcase(str(root))
    except ValueError:
        return False


def _local_authority():
    """Read only the app's local configuration; never search source storage."""
    path = _absolute(PROJECT_CONFIG_PATH)
    if not path.is_file():
        return None
    config = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(config, dict) or not isinstance(config.get("sourceRoot"), str):
        raise ValueError("Invalid local storage configuration: " + str(path))
    return config


def _maintenance_guard(source=None, *, archive_root=None):
    """Fail before resolve/stat on a blocked managed source or archive root."""
    config = _local_authority()
    if config is None:
        return None
    matches = source is not None and _same_or_child(source, config["sourceRoot"])
    if source is None and archive_root is not None and isinstance(config.get("archiveRoot"), str):
        matches = _same_or_child(archive_root, config["archiveRoot"])
    maintenance = config.get("maintenance")
    if matches and isinstance(maintenance, dict) and maintenance.get("blocked") is True:
        raise OSError("External storage is blocked for maintenance: " +
                      str(maintenance.get("reason") or "External storage requires inspection"))
    return config if matches else None


def _now():
    return datetime.now(timezone.utc).isoformat()


def _read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {} if default is None else default


def _write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as output:
            json.dump(value, output, ensure_ascii=False, indent=2)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _file_sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def verified_manifest(source, archive_root=None, *, check_source=True, check_archive_hash=True):
    """Load a fully verified manifest, bound to unchanged archive/source proofs.

    A new destructive migration should retain the default compressed-archive
    hash check. This reads only the compressed local D: file, never E: payloads.
    """
    source, folder, archive = _paths(source, archive_root)
    status = _read_json(folder / STATUS_NAME)
    if status.get("state") != "verified" or not status.get("verified"):
        raise ValueError("No current fully verified campaign archive")
    proof = status.get("archiveProof", {})
    current = archive.stat()
    if (proof.get("size"), proof.get("mtimeNs")) != (current.st_size, current.st_mtime_ns):
        raise ValueError("Published archive changed since verification")
    manifest_path = folder / MANIFEST_NAME
    if _file_sha256(manifest_path) != status.get("manifestSha256"):
        raise ValueError("External archive integrity manifest changed")
    manifest = _read_json(manifest_path)
    if (manifest.get("version") != ARCHIVE_VERSION or manifest.get("campaignName") != source.name or
            manifest.get("sourceSignature") != status.get("sourceSignature")):
        raise ValueError("External archive integrity proof does not match status")
    if check_archive_hash:
        if not proof.get("sha256") or _file_sha256(archive) != proof["sha256"]:
            raise ValueError("Published archive SHA256 no longer matches its verified proof")
    if check_source and _snapshot(source)[2] != manifest.get("sourceSignature"):
        raise ValueError("Source campaign changed since archive verification")
    return manifest


def _configuration(source):
    authority = _maintenance_guard(source)
    if authority is not None:
        return authority
    source = Path(source).resolve()
    for parent in (source, *source.parents, Path(__file__).resolve().parent):
        for name in (".storage-config.json", "storage-config.json"):
            candidate = parent / name
            if candidate.is_file():
                config = _read_json(candidate)
                if config.get("archiveRoot") or config.get("archive_root"):
                    return config
    return {}


def _paths(source, archive_root=None):
    _maintenance_guard(source, archive_root=archive_root)
    source = Path(source).resolve()
    config = _configuration(source)
    archive_root = Path(archive_root or config.get("archiveRoot") or
                        config.get("archive_root") or Path(__file__).resolve().parent / "runs").resolve()
    folder = archive_root / source.name
    if folder == source or source in folder.parents:
        raise ValueError("Archive destination must be outside the source campaign")
    return source, folder, folder / (source.name + ".tar.zst")


def _status(folder, **changes):
    value = _read_json(folder / STATUS_NAME)
    value.update(changes)
    value["updatedAt"] = _now()
    _write_json(folder / STATUS_NAME, value)
    return value


def get_archive_status(source, archive_root=None):
    source, folder, archive = _paths(source, archive_root)
    value = _read_json(folder / STATUS_NAME)
    return {"source": str(source), "archive": str(archive),
            "state": "not-requested", **value}


def _capture_completion(source, *, allow_container=True):
    """Inspect only documented completion metadata, never infer from names."""
    batch_path, run_path = source / "batch.json", source / "run.json"
    if batch_path.is_file():
        batch = _read_json(batch_path)
        state, jobs = batch.get("status"), batch.get("jobs")
        ready = (state == "complete" and isinstance(jobs, list) and bool(jobs) and
                 all(isinstance(job, dict) and job.get("status") in ("complete", "skipped") for job in jobs))
        return ready, state or "unknown", "Batch and every planned job must be complete or skipped"
    if (source / "INCOMPLETE.txt").exists():
        return False, "incomplete", "Capture retains its INCOMPLETE marker"
    if run_path.is_file():
        state = _read_json(run_path).get("status")
        return state == "complete", state or "unknown", "Standalone run must be complete"
    record = _read_json(source / ".storage.json")
    identity = record.get("logicalId")
    if (allow_container and record.get("organizationalContainer") is True and
            record.get("physicalLayout") == "simple-groups-v2" and isinstance(identity, str)):
        children = []
        for child in source.iterdir():
            if not child.is_dir():
                continue
            child_record = _read_json(child / ".storage.json")
            if child_record.get("campaignId") == identity and child_record.get("kind") in ("run", "manual"):
                children.append(_capture_completion(child, allow_container=False))
        return (bool(children) and all(item[0] for item in children),
                "complete" if children and all(item[0] for item in children) else "incomplete",
                "Every registered measurement in the organizational container must be complete")
    try:
        if not isinstance(identity, str) or len(_safe_member(identity).parts) != 1:
            return False, "unknown", "Manual capture has no valid measurement identity"
    except ValueError:
        return False, "unknown", "Manual capture has no valid measurement identity"
    # ScopeCaptureStore writes exactly <sidecar logicalId>.json, including for
    # free-form threshold labels. Do not choose an arbitrary report JSON.
    measurement = _read_json(source / (identity + ".json"))
    if measurement.get("complete") is not True:
        return False, "incomplete", "Manual measurement JSON must report complete=true"
    required = measurement.get("requiredFiles")
    if not isinstance(required, list) or not required:
        return False, "incomplete", "Manual measurement must declare its required files"
    for filename in required:
        try:
            valid = isinstance(filename, str) and len(_safe_member(filename).parts) == 1
        except ValueError:
            valid = False
        if not valid or not (source / filename).is_file():
            return False, "incomplete", "Manual measurement is missing a declared required file"
    return True, "complete", "Manual measurement and its declared files are complete"


def _automatic_completion(source):
    """The local after-complete policy applies only to its own source tree."""
    config = _maintenance_guard(source)
    if config is None or config.get("archiveTrigger") != "after-complete":
        return {"constrained": False, "ready": True}
    source = _absolute(source)
    try:
        ready, state, reason = _capture_completion(source)
    except (OSError, ValueError, TypeError) as error:
        ready, state, reason = False, "unavailable", "Completion metadata is unavailable: " + str(error)
    return {"constrained": True, "ready": ready, "acquisitionState": state, "reason": reason}


def _defer_automatic(source, folder, archive, decision):
    old = _read_json(folder / STATUS_NAME)
    return _status(folder, state="deferred", queued=False, verified=False, retryPending=False,
                   completionRequired=True, acquisitionState=decision.get("acquisitionState"),
                   deferredReason=decision.get("reason"), source=str(source), archive=str(archive),
                   previousArchiveRetained=archive.is_file(),
                   previousArchiveVerified=bool(old.get("previousArchiveVerified") or old.get("verified") or old.get("archiveProof")),
                   error=None)


def _python314(explicit=None):
    if explicit:
        return str(explicit)
    candidates = [os.environ.get("ASC_ARCHIVE_PYTHON")]
    if sys.version_info >= (3, 14):
        candidates.append(sys.executable)
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates.append(str(Path(local) / "Programs/Python/Python314/python.exe"))
    candidates += [shutil.which("python3.14"), shutil.which("python314")]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(candidate)
    raise RuntimeError("Lossless archives require Python 3.14 (compression.zstd); set ASC_ARCHIVE_PYTHON")


def _process_alive(pid):
    if not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        kernel = ctypes.windll.kernel32
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.OpenProcess.argtypes = (ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong)
        kernel.GetExitCodeProcess.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong))
        kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        code = ctypes.c_ulong()
        ok = kernel.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel.CloseHandle(handle)
        return bool(ok and code.value == 259)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _acquire_lock(path, token=None):
    token = token or uuid.uuid4().hex
    path.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(3):
        try:
            with path.open("x", encoding="utf-8") as output:
                json.dump({"pid": os.getpid(), "token": token, "created": time.time()}, output)
            return token
        except FileExistsError:
            existing = _read_json(path)
            if _process_alive(existing.get("pid")):
                return None
            # An incomplete lock can be observed while its owner is writing.
            try:
                if not existing and time.time() - path.stat().st_mtime < 10:
                    return None
            except FileNotFoundError:
                continue
            path.unlink(missing_ok=True)
    return None


def _release_lock(path, token):
    if _read_json(path).get("token") == token:
        path.unlink(missing_ok=True)


_WINDOWS_FILE_METADATA = None


def _source_change_ns(path, stat):
    """Read NTFS change-time without opening a waveform for payload access.

    FILE_READ_ATTRIBUTES avoids antivirus treating the snapshot as an 80,000
    file payload scan. FileBasicInfo.ChangeTime equals Windows fstat ctime.
    """
    if os.name != "nt":
        return stat.st_ctime_ns
    global _WINDOWS_FILE_METADATA
    if _WINDOWS_FILE_METADATA is None:
        import ctypes
        from ctypes import wintypes
        class FileBasicInfo(ctypes.Structure):
            _fields_ = [("CreationTime", ctypes.c_longlong), ("LastAccessTime", ctypes.c_longlong),
                        ("LastWriteTime", ctypes.c_longlong), ("ChangeTime", ctypes.c_longlong),
                        ("FileAttributes", wintypes.DWORD)]
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                      wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
        kernel.CreateFileW.restype = wintypes.HANDLE
        kernel.GetFileInformationByHandleEx.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
        kernel.GetFileInformationByHandleEx.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel.CloseHandle.restype = wintypes.BOOL
        _WINDOWS_FILE_METADATA = (ctypes, kernel, FileBasicInfo)
    ctypes, kernel, structure = _WINDOWS_FILE_METADATA
    handle = kernel.CreateFileW(str(path), 0x80, 0x7, None, 3, 0x02000000, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        info = structure()
        if not kernel.GetFileInformationByHandleEx(handle, 0, ctypes.byref(info), ctypes.sizeof(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        return (info.ChangeTime - 116444736000000000) * 100
    finally:
        kernel.CloseHandle(handle)


def _snapshot(source):
    if not source.is_dir():
        raise FileNotFoundError("Source campaign is unavailable: " + str(source))
    files = []
    directories = []
    def walk_error(error):
        # os.walk otherwise ignores unreadable/detached subtrees, which could
        # incorrectly publish an archive containing only the readable subset.
        raise error

    for root, names, filenames in os.walk(source, followlinks=False, onerror=walk_error):
        root = Path(root)
        names.sort()
        filenames.sort()
        for name in names:
            path = root / name
            if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
                raise ValueError("Source links/junctions are not archived: " + str(path))
            directories.append(path.relative_to(source).as_posix())
        for name in filenames:
            if root == source and (name in _TRANSIENT or name.startswith(".archive-") and name.endswith(".tmp")):
                continue
            path = root / name
            if path.is_symlink() or not path.is_file():
                raise ValueError("Source contains a non-regular file: " + str(path))
            if path.relative_to(source).as_posix() == MANIFEST_NAME:
                raise ValueError("Reserved archive integrity filename exists in source")
            stat = path.stat()
            # Windows Path.stat().ctime is creation-time; metadata-only handle
            # change-time detects rewrites followed by mtime reset efficiently.
            change_ns = _source_change_ns(path, stat)
            after_path = path.stat()
            if ((after_path.st_size, after_path.st_mtime_ns, after_path.st_ctime_ns, after_path.st_ino, after_path.st_dev) !=
                    (stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_ino, stat.st_dev)):
                raise RuntimeError("Source changed while taking its archive snapshot: " + str(path))
            files.append({"path": path.relative_to(source).as_posix(), "size": stat.st_size,
                          "mtimeNs": stat.st_mtime_ns, "ctimeNs": stat.st_ctime_ns,
                          "changeNs": change_ns, "inode": stat.st_ino, "device": stat.st_dev})
    files.sort(key=lambda item: item["path"])
    payload = json.dumps({"files": files, "directories": sorted(directories)},
                         sort_keys=True, separators=(",", ":")).encode()
    return files, sorted(directories), hashlib.sha256(payload).hexdigest()


def _safe_member(name):
    if not isinstance(name, str):
        raise ValueError("Archive paths must be strings")
    path = PurePosixPath(name)
    if (not name or name == "." or path.is_absolute() or path.as_posix() != name or
            any(part in (".", "..") for part in path.parts) or
            any(character in name for character in '\\:<>"|?*') or
            any(ord(character) < 32 for character in name)):
        raise ValueError("Unsafe archive member: " + name)
    reserved = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    reserved.update(stem + str(number) for stem in ("COM", "LPT") for number in range(1, 10))
    for part in path.parts:
        if part.endswith((".", " ")) or part.split(".", 1)[0].upper() in reserved:
            raise ValueError("Unsafe Windows archive member: " + name)
    return path


def _manifest_layout(manifest):
    if not isinstance(manifest, dict) or manifest.get("version") != ARCHIVE_VERSION:
        raise ValueError("Missing or unsupported archive integrity manifest")
    if manifest.get("hashAlgorithm") != "sha256":
        raise ValueError("Unsupported archive hash algorithm")
    root = manifest.get("campaignName")
    if len(_safe_member(root).parts) != 1 or root.casefold() == MANIFEST_NAME.casefold():
        raise ValueError("Invalid archive campaign root")
    if not isinstance(manifest.get("files"), list) or not isinstance(manifest.get("directories"), list):
        raise ValueError("Integrity manifest requires file and directory lists")
    expected_files, expected_dirs = {}, {root}
    canonical = {root.casefold(): root, MANIFEST_NAME.casefold(): MANIFEST_NAME}
    def register(name):
        folded = name.casefold()
        if folded in canonical:
            raise ValueError("Duplicate or colliding manifest path: " + name)
        canonical[folded] = name
    for relative in manifest["directories"]:
        _safe_member(relative)
        name = root + "/" + relative
        register(name)
        expected_dirs.add(name)
    for item in manifest["files"]:
        if not isinstance(item, dict):
            raise ValueError("Invalid file entry in integrity manifest")
        relative = item.get("path")
        _safe_member(relative)
        size, digest = item.get("size"), item.get("sha256")
        if type(size) is not int or size < 0 or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("Invalid file size or SHA256 in integrity manifest")
        if "mtimeNs" in item and type(item["mtimeNs"]) is not int:
            raise ValueError("Invalid file timestamp in integrity manifest")
        name = root + "/" + relative
        register(name)
        expected_files[name] = {"size": size, "sha256": digest}
    for name in list(expected_files) + list(expected_dirs - {root}):
        for parent in PurePosixPath(name).parents:
            if parent.as_posix() == ".":
                break
            if parent.as_posix() not in expected_dirs:
                raise ValueError("Missing parent directory in integrity manifest: " + str(parent))
    return root, expected_files, expected_dirs


def _no_reparse_ancestors(path):
    import stat
    path = _absolute(path)
    for ancestor in (*reversed(path.parents), path):
        try:
            info = ancestor.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("Restore paths must not contain symlinks or reparse points: " + str(ancestor))
    return path


def _restore_file(root, name):
    relative = _safe_member(name)
    path = _no_reparse_ancestors(root.joinpath(*relative.parts))
    path.relative_to(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    _no_reparse_ancestors(path)
    return path


def verify_archive(archive, progress=None):
    """Fully decode a .tar.zst and verify every file against its embedded SHA256."""
    if sys.version_info < (3, 14):
        if progress is not None:
            raise ValueError("Verification progress callbacks require the Python 3.14 helper")
        result = subprocess.run([_python314(), str(Path(__file__).resolve()), "verify", "--archive", str(archive)],
                                capture_output=True, text=True,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode:
            raise ValueError(result.stderr.strip() or "Archive verification helper failed")
        return json.loads(result.stdout)
    return _inspect_archive(archive, progress)


def _inspect_archive(archive, progress=None, restore_root=None):
    """One shared streaming parser for verification and safe restoration."""
    import tarfile
    from compression import zstd
    archive = Path(archive)
    observed = {}
    directories = set()
    members = {}
    manifest = None
    manifest_sha256 = None
    total_bytes = 0
    last_progress = time.monotonic()
    class HashingInput:
        def __init__(self, raw):
            self.raw = raw
            self.digest = hashlib.sha256()
            self.count = 0
        def read(self, size=-1):
            data = self.raw.read(size)
            self.digest.update(data)
            self.count += len(data)
            return data

    raw_archive = archive.open("rb")
    hashed_archive = HashingInput(raw_archive)
    with raw_archive, zstd.open(hashed_archive, "rb") as compressed:
        with tarfile.open(fileobj=compressed, mode="r|") as stream:
            for member in stream:
                _safe_member(member.name)
                folded = member.name.casefold()
                if folded in members:
                    raise ValueError("Duplicate or Windows-colliding archive member: " + member.name)
                members[folded] = member.name
                if member.isdir():
                    directories.add(member.name)
                    if restore_root is not None:
                        target = _restore_file(restore_root, member.name)
                        target.mkdir(exist_ok=True)
                    continue
                if not member.isfile():
                    raise ValueError("Archive contains a non-regular member")
                if member.name == MANIFEST_NAME:
                    if manifest is not None or member.size > 128 * 1024 * 1024:
                        raise ValueError("Duplicate or excessive integrity manifest")
                    payload = stream.extractfile(member).read()
                    manifest = json.loads(payload)
                    manifest_sha256 = hashlib.sha256(payload).hexdigest()
                    if restore_root is not None:
                        with _restore_file(restore_root, member.name).open("xb") as output:
                            output.write(payload)
                            output.flush()
                            os.fsync(output.fileno())
                    continue
                if member.name in observed:
                    raise ValueError("Duplicate archive member: " + member.name)
                digest = hashlib.sha256()
                count = 0
                extracted = stream.extractfile(member)
                output = _restore_file(restore_root, member.name).open("xb") if restore_root is not None else None
                try:
                    while True:
                        block = extracted.read(1024 * 1024)
                        if not block:
                            break
                        count += len(block)
                        total_bytes += len(block)
                        digest.update(block)
                        if output is not None:
                            output.write(block)
                        if progress and time.monotonic() - last_progress >= 1:
                            progress(len(observed), total_bytes)
                            last_progress = time.monotonic()
                    if output is not None:
                        output.flush()
                        os.fsync(output.fileno())
                finally:
                    if output is not None:
                        output.close()
                if count != member.size:
                    raise ValueError("Truncated member: " + member.name)
                observed[member.name] = {"size": count, "sha256": digest.hexdigest()}
        # tar terminates at its end marker; drain zstd to validate its checksum.
        while compressed.read(1024 * 1024):
            pass
        # Also include any accepted trailing compressed bytes in the proof.
        while hashed_archive.read(1024 * 1024):
            pass
    root, expected, expected_dirs = _manifest_layout(manifest)
    if directories != expected_dirs:
        raise ValueError("Archive directory integrity mismatch: " + str({
            "missing": sorted(expected_dirs - directories)[:3], "unexpected": sorted(directories - expected_dirs)[:3]}))
    if expected != observed:
        missing = sorted(set(expected) - set(observed))[:3]
        unexpected = sorted(set(observed) - set(expected))[:3]
        bad = [name for name in expected.keys() & observed.keys() if expected[name] != observed[name]][:3]
        raise ValueError("Archive integrity mismatch: " + str({"missing": missing, "unexpected": unexpected, "bad": bad}))
    if progress:
        progress(len(observed), total_bytes)
    return {"verified": True, "fileCount": len(observed), "sourceBytes": total_bytes,
            "sourceSignature": manifest.get("sourceSignature"), "manifest": manifest,
            "archiveSha256": hashed_archive.digest.hexdigest(), "archiveBytes": hashed_archive.count,
            "manifestSha256": manifest_sha256, "directoryCount": len(directories)}


def restore_archive(archive, destination, progress=None):
    """Restore into an empty/new destination; never overwrite source data.

    Work stays in a uniquely named sibling staging directory until the archive
    and every extracted on-disk byte, directory and filename have been checked.
    Failure retains staging with an explicit failure marker for inspection.
    """
    _maintenance_guard(destination)
    destination = _no_reparse_ancestors(destination)
    if sys.version_info < (3, 14):
        if progress is not None:
            raise ValueError("Restore progress callbacks require the Python 3.14 helper")
        result = subprocess.run([_python314(), str(Path(__file__).resolve()), "restore", "--archive", str(archive),
                                 "--destination", str(destination)], capture_output=True, text=True,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode:
            raise ValueError(result.stderr.strip() or "Archive restore helper failed")
        return json.loads(result.stdout)
    archive = _absolute(archive)
    if destination.exists() and (not destination.is_dir() or any(destination.iterdir())):
        raise FileExistsError("Restore destination must be empty or nonexistent: " + str(destination))
    if _same_or_child(archive, destination):
        raise ValueError("Restore destination must not contain its input archive")
    destination.parent.mkdir(parents=True, exist_ok=True)
    _no_reparse_ancestors(destination.parent)
    staging = destination.with_name(destination.name + ".restore-staging-" + uuid.uuid4().hex)
    staging.mkdir(exist_ok=False)
    try:
        before = archive.stat()
        proof = _inspect_archive(archive, progress, staging)
        after = archive.stat()
        if (before.st_size, before.st_mtime_ns, before.st_ino, before.st_dev) != (
                after.st_size, after.st_mtime_ns, after.st_ino, after.st_dev):
            raise RuntimeError("Archive changed during restore")
        manifest = proof["manifest"]
        root, expected_files, expected_dirs = _manifest_layout(manifest)
        files, directories, _ = _snapshot(staging / root)
        observed_files = {root + "/" + item["path"]: item for item in files}
        if set(observed_files) != set(expected_files) or {root, *(root + "/" + d for d in directories)} != expected_dirs:
            raise ValueError("Restored directory/file layout differs from archive manifest")
        if {entry.name for entry in staging.iterdir()} != {root, MANIFEST_NAME}:
            raise ValueError("Unexpected entry in restored staging root")
        if _file_sha256(staging / MANIFEST_NAME) != proof["manifestSha256"]:
            raise ValueError("Restored integrity manifest disk bytes differ")
        for item in manifest["files"]:
            path = _no_reparse_ancestors(staging / root / item["path"])
            stat = path.stat()
            if stat.st_size != item["size"] or _file_sha256(path) != item["sha256"]:
                raise ValueError("Restored file disk SHA256 mismatch: " + item["path"])
            if "mtimeNs" in item:
                os.utime(path, ns=(stat.st_atime_ns, item["mtimeNs"]))
            with path.open("r+b") as flushed:
                os.fsync(flushed.fileno())
            if "mtimeNs" in item and path.stat().st_mtime_ns != item["mtimeNs"]:
                raise ValueError("Restore filesystem cannot preserve exact modification time: " + item["path"])
            if progress:
                progress(proof["fileCount"], proof["sourceBytes"])
        _no_reparse_ancestors(destination)
        if destination.exists():
            if not destination.is_dir() or any(destination.iterdir()):
                raise FileExistsError("Restore destination changed during restore")
            destination.rmdir()
        # rename (not replace) refuses an existing nonempty destination.
        staging.rename(destination)
        return {"restored": True, "verified": True, "destination": str(destination),
                "campaignPath": str(destination / root), "fileCount": proof["fileCount"],
                "directoryCount": proof["directoryCount"], "sourceBytes": proof["sourceBytes"],
                "archiveSha256": proof["archiveSha256"], "manifestPath": str(destination / MANIFEST_NAME)}
    except Exception as error:
        try:
            _write_json(staging / ".restore-failed.json", {"state": "failed", "restored": False,
                        "archive": str(archive), "destination": str(destination), "error": str(error), "at": _now()})
        except OSError:
            pass
        raise RuntimeError("Restore failed; incomplete staging retained at " + str(staging) + ": " + str(error)) from error


class _AutomaticArchiveDeferred(Exception):
    def __init__(self, decision):
        self.decision = decision


def _create_archive(source, folder, archive, force=False, *, automatic=False):
    _maintenance_guard(source, archive_root=folder.parent)
    import io
    import tarfile
    from compression import zstd
    folder.mkdir(parents=True, exist_ok=True)
    lock_path = folder / WRITE_LOCK
    token = _acquire_lock(lock_path)
    if not token:
        return get_archive_status(source, folder.parent)
    partial = folder / (archive.name + ".partial")
    global_token = None
    try:
        # One campaign at a time per archive root avoids removable-disk thrash.
        while global_token is None:
            _maintenance_guard(source, archive_root=folder.parent)
            if automatic:
                decision = _automatic_completion(source)
                if not decision["ready"]:
                    raise _AutomaticArchiveDeferred(decision)
            global_token = _acquire_lock(folder.parent / GLOBAL_LOCK)
            if global_token is None:
                _status(folder, state="waiting", retryPending=True, source=str(source), archive=str(archive))
                time.sleep(1)
        _maintenance_guard(source, archive_root=folder.parent)
        if automatic:
            decision = _automatic_completion(source)
            if not decision["ready"]:
                raise _AutomaticArchiveDeferred(decision)
        files, directories, signature = _snapshot(source)
        previous = _read_json(folder / STATUS_NAME)
        if not force and previous.get("verified") and previous.get("sourceSignature") == signature and archive.is_file():
            stat = archive.stat()
            proof = previous.get("archiveProof", {})
            if (proof.get("size") == stat.st_size and proof.get("mtimeNs") == stat.st_mtime_ns and
                    proof.get("sha256") and previous.get("manifestSha256") and
                    (folder / MANIFEST_NAME).is_file() and
                    _file_sha256(folder / MANIFEST_NAME) == previous["manifestSha256"] and
                    _file_sha256(archive) == proof["sha256"]):
                return _status(folder, state="verified", skippedUnchanged=True, retryPending=False)
        source_bytes = sum(item["size"] for item in files)
        previous_verified = bool(archive.is_file() and previous.get("archiveProof"))
        _status(folder, state="compressing", verified=False, previousArchiveRetained=previous_verified,
                source=str(source), archive=str(archive), codec="tar+zstd", compressionLevel=COMPRESSION_LEVEL,
                sourceSignature=signature, fileCount=len(files), sourceBytes=source_bytes,
                filesProcessed=0, bytesProcessed=0, error=None, retryPending=False, skippedUnchanged=False,
                startedAt=_now())
        if shutil.disk_usage(folder).free < min(source_bytes, 256 * 1024 * 1024) + 16 * 1024 * 1024:
            raise OSError(28, "Insufficient free space for an archive on the local archive drive")
        manifest_files = []
        count = 0
        processed = 0
        last_progress = time.monotonic()
        owner = {"digest": None}

        class HashedReader:
            def __init__(self, raw):
                self.raw = raw
            def read(self, amount=-1):
                nonlocal processed, last_progress
                data = self.raw.read(amount)
                owner["digest"].update(data)
                processed += len(data)
                if time.monotonic() - last_progress >= 1:
                    _status(folder, filesProcessed=count, bytesProcessed=processed, archiveBytes=partial.stat().st_size)
                    last_progress = time.monotonic()
                return data

        options = {zstd.CompressionParameter.compression_level: COMPRESSION_LEVEL,
                   zstd.CompressionParameter.checksum_flag: 1}
        # Bounded parallel compression is available in the bundled libzstd.
        options[zstd.CompressionParameter.nb_workers] = min(4, max(1, (os.cpu_count() or 2) - 1))
        with zstd.open(partial, "wb", options=options) as compressed:
            with tarfile.open(fileobj=compressed, mode="w|", format=tarfile.PAX_FORMAT) as stream:
                for name in ["", *directories]:
                    info = tarfile.TarInfo(source.name + ("/" + name if name else ""))
                    info.type = tarfile.DIRTYPE
                    info.mode = 0o755
                    stream.addfile(info)
                for item in files:
                    path = source / item["path"]
                    if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
                        raise RuntimeError("Source replaced by a link during compression: " + item["path"])
                    with path.open("rb") as raw:
                        before = os.fstat(raw.fileno())
                        # Windows fstat ctime can mean change-time while path.stat
                        # ctime means creation-time; compare each API consistently.
                        before_path = path.stat()
                        if ((before.st_size, before.st_mtime_ns, before.st_ctime_ns, before.st_ino, before.st_dev) !=
                                (item["size"], item["mtimeNs"], item["changeNs"], item["inode"], item["device"]) or
                                (before_path.st_size, before_path.st_mtime_ns, before_path.st_ctime_ns) !=
                                (item["size"], item["mtimeNs"], item["ctimeNs"])):
                            raise RuntimeError("Source changed during compression: " + item["path"])
                        info = stream.gettarinfo(str(path), arcname=source.name + "/" + item["path"], fileobj=raw)
                        if not info.isfile() or info.size != item["size"]:
                            raise RuntimeError("Source type or size changed during compression: " + item["path"])
                        owner["digest"] = hashlib.sha256()
                        stream.addfile(info, HashedReader(raw))
                        after = os.fstat(raw.fileno())
                        if (after.st_size, after.st_mtime_ns, after.st_ctime_ns) != (before.st_size, before.st_mtime_ns, before.st_ctime_ns):
                            raise RuntimeError("Source changed while reading: " + item["path"])
                    manifest_files.append({**item, "sha256": owner["digest"].hexdigest()})
                    count += 1
                manifest = {"version": ARCHIVE_VERSION, "createdAt": _now(),
                            "campaignName": source.name, "sourcePath": str(source),
                            "sourceSignature": signature, "hashAlgorithm": "sha256",
                            "codec": "tar+zstd", "compressionLevel": COMPRESSION_LEVEL,
                            "lossless": True, "files": manifest_files, "directories": directories}
                encoded = json.dumps(manifest, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                info = tarfile.TarInfo(MANIFEST_NAME)
                info.size = len(encoded)
                info.mode = 0o644
                stream.addfile(info, io.BytesIO(encoded))
        with partial.open("r+b") as finished:
            os.fsync(finished.fileno())
        _status(folder, state="verifying", filesProcessed=count, bytesProcessed=processed,
                archiveBytes=partial.stat().st_size, verifiedFiles=0, verifiedBytes=0)
        proof = verify_archive(partial, lambda n, b: _status(folder, verifiedFiles=n, verifiedBytes=b))
        if automatic:
            decision = _automatic_completion(source)
            if not decision["ready"]:
                raise _AutomaticArchiveDeferred(decision)
        if proof["sourceSignature"] != signature or _snapshot(source)[2] != signature:
            raise RuntimeError("Source changed during archive creation or verification; retry is required")
        os.replace(partial, archive)
        stat = archive.stat()
        _write_json(folder / MANIFEST_NAME, proof["manifest"])
        manifest_sha256 = _file_sha256(folder / MANIFEST_NAME)
        return _status(folder, state="verified", verified=True, verifiedAt=_now(), retryPending=False,
                       archiveBytes=stat.st_size, archiveProof={"size": stat.st_size, "mtimeNs": stat.st_mtime_ns,
                                                             "sha256": proof["archiveSha256"]},
                       manifestSha256=manifest_sha256, manifestPath=str(folder / MANIFEST_NAME),
                       filesProcessed=count, bytesProcessed=processed, verifiedFiles=proof["fileCount"],
                       verifiedBytes=proof["sourceBytes"], error=None)
    except _AutomaticArchiveDeferred as deferred:
        partial.unlink(missing_ok=True)
        return _defer_automatic(source, folder, archive, deferred.decision)
    except Exception as error:
        partial.unlink(missing_ok=True)
        if automatic:
            try:
                decision = _automatic_completion(source)
            except (OSError, ValueError, TypeError):
                decision = {"ready": True}
            if not decision["ready"]:
                return _defer_automatic(source, folder, archive, decision)
        _status(folder, state="error", verified=False, retryPending=True, error=str(error),
                errorType=type(error).__name__, previousArchiveRetained=archive.is_file())
        raise
    finally:
        if global_token:
            _release_lock(folder.parent / GLOBAL_LOCK, global_token)
        _release_lock(lock_path, token)


def archive_campaign(source, archive_root=None, *, python_executable=None, force=False, _automatic=False):
    """Create and fully verify one campaign archive; never remove E: source files."""
    _maintenance_guard(source, archive_root=archive_root)
    source, folder, archive = _paths(source, archive_root)
    if sys.version_info >= (3, 14):
        return _create_archive(source, folder, archive, force=force, automatic=_automatic)
    folder.mkdir(parents=True, exist_ok=True)
    command = [_python314(python_executable), str(Path(__file__).resolve()), "create",
               "--source", str(source), "--archive-root", str(folder.parent)]
    if force:
        command.append("--force")
    if _automatic:
        command.append("--automatic")
    result = subprocess.run(command, capture_output=True, text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        status = get_archive_status(source, folder.parent)
        raise RuntimeError(status.get("error") or result.stderr.strip() or "Archive helper failed")
    return get_archive_status(source, folder.parent)


def _campaign_source(path):
    _maintenance_guard(path)
    path = Path(path).resolve()
    try:
        from asc_test.storage import run_storage
        resolver = getattr(run_storage, "campaign_path", None)
        if resolver:
            resolved = resolver(path)
            if resolved:
                path = Path(resolved).resolve()
    except (ImportError, ValueError, FileNotFoundError):
        pass
    if not any((parent / ".storage-config.json").is_file() for parent in (path, *path.parents)) and not (path / ".storage.json").is_file():
        return None
    return path


def request_archive(source, archive_root=None, *, python_executable=None):
    """Persist/coalesce an archive request and start a detached background worker."""
    _maintenance_guard(source, archive_root=archive_root)
    if archive_root is None or _maintenance_guard(source) is not None:
        source = _campaign_source(source)
        if source is None:
            return {"state": "unmanaged", "queued": False}
    source, folder, archive = _paths(source, archive_root)
    existing_request = _read_json(folder / REQUEST_NAME)
    existing_status = _read_json(folder / STATUS_NAME)
    if (existing_request.get("suspended") is True or existing_status.get("migrationSuspended") or
            existing_status.get("state") == "suspended"):
        return {"source": str(source), "archive": str(archive), "state": "suspended", "queued": False,
                "migrationSuspended": bool(existing_status.get("migrationSuspended"))}
    decision = _automatic_completion(source)
    if not decision["ready"]:
        return _defer_automatic(source, folder, archive, decision)
    folder.mkdir(parents=True, exist_ok=True)
    request = {"token": uuid.uuid4().hex, "requestedAt": _now(), "source": str(source)}
    _write_json(folder / REQUEST_NAME, request)
    current = _read_json(folder / STATUS_NAME)
    if current.get("state") not in ("compressing", "verifying"):
        _status(folder, state="queued", source=str(source), archive=str(archive), retryPending=True)
    lock_path = folder / WORKER_LOCK
    token = _acquire_lock(lock_path)
    if token:
        try:
            command = [_python314(python_executable), str(Path(__file__).resolve()), "worker",
                       "--source", str(source), "--archive-root", str(folder.parent), "--claim-token", token]
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL, close_fds=True,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            threading.Thread(target=process.wait, name="archive-worker-reaper", daemon=True).start()
            # The worker claims the same token before processing persisted requests.
            existing = _read_json(lock_path)
            if existing.get("token") == token and existing.get("pid") == os.getpid():
                _write_json(lock_path, {"pid": process.pid, "token": token, "created": time.time()})
        except Exception as error:
            _release_lock(lock_path, token)
            return _status(folder, state="error", verified=False, retryPending=True, error=str(error))
    return {**get_archive_status(source, folder.parent), "queued": True}


def retry_pending(archive_root=None, *, python_executable=None):
    """Restart durable requests after a process/app restart; serialize disk I/O."""
    authority = _local_authority()
    root = _absolute(archive_root or (authority or {}).get("archiveRoot") or
                     Path(os.path.abspath(__file__)).parent / "runs")
    _maintenance_guard(archive_root=root)
    root = root.resolve()
    restarted = []
    for folder in sorted(root.iterdir()):
        if not folder.is_dir():
            continue
        request = _read_json(folder / REQUEST_NAME)
        status = _read_json(folder / STATUS_NAME)
        if not request.get("source"):
            continue
        if request.get("suspended") is True or status.get("migrationSuspended") or status.get("state") == "suspended":
            continue
        decision = _automatic_completion(request["source"])
        if not decision["ready"]:
            _, actual_folder, actual_archive = _paths(request["source"], root)
            _defer_automatic(_absolute(request["source"]), actual_folder, actual_archive, decision)
            continue
        if status.get("state") == "verified" and status.get("processedRequestToken") == request.get("token"):
            continue
        restarted.append(request_archive(request["source"], root, python_executable=python_executable))
    return restarted


def _worker(source, archive_root=None, claim_token=None):
    _maintenance_guard(source, archive_root=archive_root)
    source, folder, archive = _paths(source, archive_root)
    lock_path = folder / WORKER_LOCK
    if claim_token:
        if _read_json(lock_path).get("token") != claim_token:
            return
        token = claim_token
        _write_json(lock_path, {"pid": os.getpid(), "token": token, "created": time.time()})
    else:
        token = _acquire_lock(lock_path)
        if not token:
            return
    processed = None
    try:
        while True:
            _maintenance_guard(source, archive_root=folder.parent)
            request = _read_json(folder / REQUEST_NAME)
            status = _read_json(folder / STATUS_NAME)
            if request.get("suspended") is True or status.get("migrationSuspended") or status.get("state") == "suspended":
                processed = request.get("token")
                break
            if not request or request.get("token") == processed:
                break
            processed = request.get("token")
            decision = _automatic_completion(source)
            if not decision["ready"]:
                _defer_automatic(source, folder, archive, decision)
                break
            try:
                result = archive_campaign(source, folder.parent, _automatic=True)
                if result.get("state") == "verified" and result.get("verified"):
                    _status(folder, processedRequestToken=processed)
                elif result.get("state") == "deferred":
                    break
                else:
                    _status(folder, state="queued", retryPending=True)
                    time.sleep(1)
                    processed = None
                    continue
            except Exception:
                # Keep a visible retryable failure, without a busy retry loop.
                if _read_json(folder / REQUEST_NAME).get("token") == processed:
                    break
            if _read_json(folder / REQUEST_NAME).get("token") == processed:
                break
    finally:
        _release_lock(lock_path, token)
    # Close the race between a final request check and releasing the worker lock.
    if _read_json(folder / REQUEST_NAME).get("token") != processed:
        _worker(source, folder.parent)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("create", "verify", "restore", "worker", "retry", "retry-pending"))
    parser.add_argument("--source")
    parser.add_argument("--archive-root")
    parser.add_argument("--archive")
    parser.add_argument("--destination")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--claim-token")
    parser.add_argument("--automatic", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        if args.command == "restore":
            if not args.archive or not args.destination:
                parser.error("restore requires --archive and --destination")
            result = restore_archive(args.archive, args.destination)
        elif args.command == "retry-pending":
            result = retry_pending(args.archive_root)
        elif args.command == "retry":
            if not args.source:
                parser.error("retry requires --source")
            result = request_archive(args.source, args.archive_root)
        elif args.command == "verify":
            if not args.archive:
                parser.error("verify requires --archive")
            result = verify_archive(args.archive)
            result.pop("manifest", None)
        else:
            if not args.source:
                parser.error("create/worker require --source")
            if args.command == "worker":
                _worker(args.source, args.archive_root, args.claim_token)
                result = get_archive_status(args.source, args.archive_root)
            else:
                result = archive_campaign(args.source, args.archive_root, force=args.force, _automatic=args.automatic)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except Exception as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
