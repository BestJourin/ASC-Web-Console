"""Bounded disk recovery test: write, flush and reread every archived file.

This is a test executor, not a replacement for run_archive.restore_archive.
Only one verified temporary payload is retained at once; no originals change.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid

import run_archive


def _bound_manifest(archive_path, expected_archive_sha):
    folder = archive_path.parent
    manifest_path = folder / run_archive.MANIFEST_NAME
    status = run_archive._read_json(folder / run_archive.STATUS_NAME)
    if not status.get("verified") or status.get("state") != "verified":
        raise ValueError("Bounded recovery test requires a fully verified published archive")
    encoded = manifest_path.read_bytes()
    if hashlib.sha256(encoded).hexdigest() != status.get("manifestSha256"):
        raise ValueError("External archive manifest hash differs from its verified proof")
    manifest = json.loads(encoded)
    run_archive._manifest_layout(manifest)
    published = status.get("archiveProof", {})
    expected = expected_archive_sha or published.get("sha256")
    if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise ValueError("A valid expected compressed archive SHA256 is required")
    if published.get("sha256") and expected != published["sha256"]:
        raise ValueError("Expected compressed SHA256 differs from the published proof")
    current = archive_path.stat()
    if (published.get("size"), published.get("mtimeNs")) != (current.st_size, current.st_mtime_ns):
        raise ValueError("Published archive size or timestamp differs from its verified proof")
    if manifest.get("sourceSignature") != status.get("sourceSignature"):
        raise ValueError("External archive source signature differs from its verified proof")
    return manifest, encoded, expected


def roundtrip_archive(archive_path, work_root, progress=None, expected_archive_sha=None,
                      max_batch_bytes=2 * 1024 * 1024 * 1024):
    """Check recovery of every byte on disk using a bounded owned workspace.

    Success explicitly does not leave a complete restored tree. Use
    run_archive.restore_archive for a retained full restoration. On failure the
    workspace and its .roundtrip-failed.json evidence are retained.
    """
    if type(max_batch_bytes) is not int or max_batch_bytes <= 0:
        raise ValueError("max_batch_bytes must be a positive integer")
    work_root = run_archive._no_reparse_ancestors(work_root)
    run_archive._maintenance_guard(work_root)
    if sys.version_info < (3, 14):
        if progress is not None:
            raise ValueError("Roundtrip progress callbacks require Python 3.14")
        command = [run_archive._python314(), "-m", "tools.archive_roundtrip", "--archive",
                   str(run_archive._absolute(archive_path)),
                   "--work-root", str(work_root), "--max-batch-bytes", str(max_batch_bytes)]
        if expected_archive_sha:
            command += ["--expected-archive-sha", expected_archive_sha]
        result = subprocess.run(command, cwd=Path(__file__).resolve().parents[1],
                                capture_output=True, text=True,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode:
            raise ValueError(result.stderr.strip() or "Bounded recovery helper failed")
        return json.loads(result.stdout)
    import tarfile
    from compression import zstd
    archive_path = run_archive._absolute(archive_path)
    manifest, manifest_bytes, expected_sha = _bound_manifest(archive_path, expected_archive_sha)
    campaign, expected_files, expected_dirs = run_archive._manifest_layout(manifest)
    next_item = {campaign + "/" + item["path"]: item for item in manifest["files"]}
    if any(item["size"] > max_batch_bytes for item in expected_files.values()):
        raise ValueError("An archive member exceeds the bounded disk payload limit")
    work_root.mkdir(parents=True, exist_ok=True)
    run_archive._no_reparse_ancestors(work_root)
    workspace = work_root / ("roundtrip_" + uuid.uuid4().hex[:16])
    workspace.mkdir(exist_ok=False)
    observed, seen_dirs, member_names = {}, set(), set()
    total_bytes, disk_bytes, peak_bytes = 0, 0, 0
    embedded_manifest = None
    start_stat = archive_path.stat()
    last_progress = time.monotonic()

    class HashedInput:
        def __init__(self, stream):
            self.stream, self.digest, self.count = stream, hashlib.sha256(), 0
        def read(self, size=-1):
            data = self.stream.read(size)
            self.digest.update(data)
            self.count += len(data)
            return data

    def emit(force=False):
        nonlocal last_progress
        if progress and (force or time.monotonic() - last_progress >= 1):
            progress(len(observed), total_bytes)
            last_progress = time.monotonic()

    def disk_check_and_remove(path, expected_size, expected_digest, mtime_ns=None):
        nonlocal disk_bytes, peak_bytes
        run_archive._no_reparse_ancestors(path)
        info = path.stat()
        disk_bytes += info.st_size
        peak_bytes = max(peak_bytes, info.st_size)
        if info.st_size != expected_size or run_archive._file_sha256(path) != expected_digest:
            raise ValueError("Temporary disk reread SHA256 mismatch: " + str(path.relative_to(workspace)))
        if mtime_ns is not None:
            os.utime(path, ns=(info.st_atime_ns, mtime_ns))
            with path.open("r+b") as flushed:
                os.fsync(flushed.fileno())
            if path.stat().st_mtime_ns != mtime_ns:
                raise ValueError("Temporary disk cannot preserve exact archive mtime")
        # This exact payload has been disk-verified; no original path is used.
        path.relative_to(workspace)
        path.unlink()

    try:
        for name in sorted(expected_dirs, key=lambda value: (len(Path(value).parts), value)):
            path = run_archive._restore_file(workspace, name)
            path.mkdir(exist_ok=True)
        with archive_path.open("rb") as raw:
            hashed = HashedInput(raw)
            with zstd.open(hashed, "rb") as decoded:
                with tarfile.open(fileobj=decoded, mode="r|") as stream:
                    for member in stream:
                        run_archive._safe_member(member.name)
                        folded = member.name.casefold()
                        if folded in member_names:
                            raise ValueError("Duplicate or Windows-colliding archive member")
                        member_names.add(folded)
                        if member.isdir():
                            if member.name not in expected_dirs:
                                raise ValueError("Unexpected archive directory: " + member.name)
                            seen_dirs.add(member.name)
                            continue
                        if not member.isfile():
                            raise ValueError("Archive contains a link or non-regular member")
                        if member.name == run_archive.MANIFEST_NAME:
                            if embedded_manifest is not None or member.size > 128 * 1024 * 1024:
                                raise ValueError("Duplicate or excessive embedded manifest")
                            payload = stream.extractfile(member).read()
                            embedded_manifest = json.loads(payload)
                            if embedded_manifest != manifest:
                                raise ValueError("Embedded and externally bound archive manifests differ")
                            path = run_archive._restore_file(workspace, member.name)
                            with path.open("xb") as target:
                                target.write(payload)
                                target.flush()
                                os.fsync(target.fileno())
                            disk_check_and_remove(path, len(payload), hashlib.sha256(payload).hexdigest())
                            continue
                        expected = expected_files.get(member.name)
                        if expected is None or member.size != expected["size"]:
                            raise ValueError("Unexpected archive file or file size: " + member.name)
                        path = run_archive._restore_file(workspace, member.name)
                        digest, count = hashlib.sha256(), 0
                        with path.open("xb") as target:
                            extracted = stream.extractfile(member)
                            while True:
                                block = extracted.read(1024 * 1024)
                                if not block:
                                    break
                                target.write(block)
                                digest.update(block)
                                count += len(block)
                                total_bytes += len(block)
                                emit()
                            target.flush()
                            os.fsync(target.fileno())
                        actual = {"size": count, "sha256": digest.hexdigest()}
                        if actual != expected:
                            raise ValueError("Decoded archive file SHA256 mismatch: " + member.name)
                        item = next_item.get(member.name)
                        disk_check_and_remove(path, count, expected["sha256"], item.get("mtimeNs"))
                        observed[member.name] = actual
                        emit()
                while decoded.read(1024 * 1024):
                    pass
                while hashed.read(1024 * 1024):
                    pass
        if hashed.digest.hexdigest() != expected_sha:
            raise ValueError("Compressed archive SHA256 differs from expected proof")
        final_stat = archive_path.stat()
        if (start_stat.st_size, start_stat.st_mtime_ns, start_stat.st_ino, start_stat.st_dev) != (
                final_stat.st_size, final_stat.st_mtime_ns, final_stat.st_ino, final_stat.st_dev):
            raise ValueError("Archive changed during bounded recovery test")
        if embedded_manifest is None or observed != expected_files or seen_dirs != expected_dirs:
            raise ValueError("Archive file or directory coverage differs from its embedded manifest")
        dirs, remaining = set(), []
        def walk_error(error):
            raise error
        for base, names, files in os.walk(workspace, onerror=walk_error, followlinks=False):
            for name in names:
                path = run_archive._no_reparse_ancestors(Path(base) / name)
                dirs.add(path.relative_to(workspace).as_posix())
            remaining += [str(Path(base) / name) for name in files]
        if dirs != expected_dirs or remaining:
            raise ValueError("Bounded workspace directory shape or retained file set differs")
        proof = {"restored": True, "verified": True, "restoredEveryFileToDiskAndReadBack": True,
                 "mode": "bounded-per-file-roundtrip", "notFullTreeRetained": True,
                 "workspace": str(workspace), "campaignPath": str(workspace / campaign),
                 "fileCount": len(observed), "directoryCount": len(seen_dirs), "sourceBytes": total_bytes,
                 "diskBytesWrittenAndReadBack": disk_bytes, "peakPayloadBytes": peak_bytes,
                 "maxBatchBytes": max_batch_bytes, "archiveSha256": expected_sha,
                 "archiveBytes": hashed.count, "manifestMatched": True, "exactDirectorySet": True}
        run_archive._write_json(workspace / ".roundtrip-proof.json", proof)
        emit(True)
        return proof
    except Exception as error:
        try:
            run_archive._write_json(workspace / ".roundtrip-failed.json", {
                "state": "failed", "verified": False, "archive": str(archive_path),
                "error": str(error), "filesVerified": len(observed), "bytesDecoded": total_bytes})
        except OSError:
            pass
        raise RuntimeError("Bounded recovery test failed; evidence retained at " + str(workspace) + ": " + str(error)) from error


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True)
    parser.add_argument("--work-root", required=True)
    parser.add_argument("--expected-archive-sha")
    parser.add_argument("--max-batch-bytes", type=int, default=2 * 1024 * 1024 * 1024)
    args = parser.parse_args(argv)
    try:
        print(json.dumps(roundtrip_archive(args.archive, args.work_root,
              expected_archive_sha=args.expected_archive_sha, max_batch_bytes=args.max_batch_bytes), ensure_ascii=False))
        return 0
    except Exception as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
