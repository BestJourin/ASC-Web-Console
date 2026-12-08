import json
import hashlib
import io
import os
import tarfile
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import run_archive


class RunArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.source_root = self.base / "external"
        self.archive_root = self.base / "local"
        self.source = self.source_root / "20261130_123456_T06_PGA00-07_Input200mV_Th008-2040mV"
        self.source.mkdir(parents=True)
        (self.source_root / ".storage-config.json").write_text(
            json.dumps({"sourceRoot": str(self.source_root), "archiveRoot": str(self.archive_root)}), encoding="utf-8")
        (self.source / ".storage.json").write_text('{"logicalId":"test","kind":"batch"}', encoding="utf-8")
        (self.source / "batch.json").write_text('{"status":"complete","中文":"原始数据"}', encoding="utf-8")
        (self.source / "retry_01").mkdir()
        (self.source / "empty").mkdir()
        (self.source / "retry_01" / "CH1.csv").write_bytes(b'time,voltage\n' + b'0.000001,2.700001\n' * 1000)
        (self.source / "scope.jpg").write_bytes(bytes(range(256)) * 20)
        self.folder = self.archive_root / self.source.name
        self.archive = self.folder / (self.source.name + ".tar.zst")

    def create(self, **kwargs):
        return run_archive.archive_campaign(self.source, **kwargs)

    def verify(self, archive=None):
        archive = archive or self.archive
        if sys.version_info >= (3, 14):
            return run_archive.verify_archive(archive)
        result = subprocess.run([run_archive._python314(), str(Path(run_archive.__file__)),
                                 "verify", "--archive", str(archive)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_streaming_archive_preserves_raw_retry_metadata_and_empty_directories(self):
        status = self.create()
        self.assertTrue(status["verified"])
        self.assertEqual(status["state"], "verified")
        self.assertEqual(status["compressionLevel"], 9)
        self.assertEqual(status["verifiedFiles"], 4)
        result = self.verify()
        self.assertEqual(result["fileCount"], 4)
        self.assertEqual(result["sourceBytes"], sum(p.stat().st_size for p in self.source.rglob('*') if p.is_file()))
        self.assertTrue((self.source / "retry_01" / "CH1.csv").is_file())
        if "manifest" in result:
            self.assertIn("empty", result["manifest"]["directories"])
            self.assertTrue(result["manifest"]["lossless"])

    def test_full_typical_campaign_extracts_every_source_file_byte_for_byte(self):
        if sys.version_info < (3, 14):
            self.skipTest("streaming extraction uses Python 3.14 codec")
        import tarfile
        from compression import zstd
        condition = "conditions/20261130_123457_PGA03_Input200mV_Threshold0064mV"
        capture = condition + "/code_08_0064mV"
        retry = condition + "/retry_attempts/attempt_01/code_08_0064mV"
        extra = {
            "README_数据说明.txt": "本轮完整原始数据；输入幅值 200mV，PGA=3，阈值64mV。\n".encode("utf-8"),
            "campaign-index.json": '{"名称":"自动化测试","conditions":1}'.encode("utf-8"),
            condition + "/.storage.json": b'{"logicalId":"child","campaignId":"batch"}',
            condition + "/run.json": b'{"status":"complete","savedCaptures":1}',
            condition + "/summary.json": b'{"pga":3,"inputMv":200,"thresholdMv":64}',
            capture + "/capture.json": b'{"channels":[1,2,3,4],"points":100}',
            capture + "/assessment.json": b'{"pulseDetected":true,"actualThresholdMv":70.2}',
            capture + "/scope.jpg": b'\xff\xd8\xff' + bytes(range(256)) * 5 + b'\xff\xd9',
            capture + "/raw.bin": bytes(range(256)) * 3 + b'\x00\xff\x00',
            retry + "/CH1.partial.csv": b'time,voltage\r\n0.00001,2.71\r\n',
            retry + "/capture.json": b'{"status":"failed","reason":"short record"}',
            retry + "/error.txt": "第一次采集超时，原始片段保留。".encode("utf-8"),
            "reports/threshold_summary.csv": b'pga,nominal,measured\n3,64,70.2\n',
            "reports/report.json": b'{"gainRatio":1.097}',
            "reports/README_分析.md": "# 分析报告\n保留测量值，不填充、不插值。\n".encode("utf-8"),
            "checksums/sha256.json": b'{"CH1.csv":"example-existing-checksum-file"}',
            "module_power/measurements.csv": b'module,voltage,current,power\nPGA,3.3,0.001,0.0033\n',
            "module_power/settings.json": b'{"voltageUnit":"V","currentUnit":"A"}',
            "无数据说明/zero-byte.dat": b'',
        }
        for channel in range(1, 5):
            extra[capture + "/CH%d.csv" % channel] = ("time,voltage\n" +
                "".join("%.9f,%.9f\n" % (i / 25000000, 2.7 + channel * i / 1000000) for i in range(100))).encode("ascii")
        for name, payload in extra.items():
            path = self.source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(payload)
        (self.source / "空文件夹" / "第二级").mkdir(parents=True)
        expected = {p.relative_to(self.source).as_posix(): (p.stat().st_size, hashlib.sha256(p.read_bytes()).hexdigest())
                    for p in self.source.rglob('*') if p.is_file()}
        expected_dirs = {p.relative_to(self.source).as_posix() for p in self.source.rglob('*') if p.is_dir()}
        status = self.create()
        restored_root = self.base / "restored"
        restored_root.mkdir()
        with zstd.open(self.archive, "rb") as decoded:
            with tarfile.open(fileobj=decoded, mode="r|") as archive:
                archive.extractall(restored_root, filter="data")
        restored = restored_root / self.source.name
        actual = {p.relative_to(restored).as_posix(): (p.stat().st_size, hashlib.sha256(p.read_bytes()).hexdigest())
                  for p in restored.rglob('*') if p.is_file()}
        actual_dirs = {p.relative_to(restored).as_posix() for p in restored.rglob('*') if p.is_dir()}
        manifest = run_archive.verified_manifest(self.source)
        self.assertEqual(expected, actual)
        self.assertEqual(expected_dirs, actual_dirs)
        self.assertEqual(set(expected), {f["path"] for f in manifest["files"]})
        self.assertEqual(len(expected), status["verifiedFiles"])
        self.assertEqual(sum(value[0] for value in expected.values()), status["verifiedBytes"])
        self.assertTrue((restored_root / run_archive.MANIFEST_NAME).is_file())
        print("roundtrip_coverage=" + json.dumps({"files": len(expected), "directories": len(expected_dirs),
              "sourceBytes": status["verifiedBytes"], "archiveBytes": status["archiveBytes"],
              "allPathsSizesAndSha256Match": True}, ensure_ascii=False))

    def test_78_direct_groups_share_one_archive_and_roundtrip_every_file(self):
        if sys.version_info < (3, 14):
            self.skipTest("full extraction uses Python 3.14 codec")
        import tarfile
        from compression import zstd
        # Entirely temporary fixture for the new bigtest/group/source layout.
        for existing in self.source.iterdir():
            if existing.is_file():
                existing.unlink()
            else:
                import shutil
                shutil.rmtree(existing)
        jobs = []
        for index in range(1, 79):
            skipped = index > 66
            name = f"{index:03d}_PGA{(index - 1) % 16:02d}_IN1Vpp_F1kHz_VRH-int_TH01-FF"
            group = self.source / name
            group.mkdir()
            settings = {"gainCode": (index - 1) % 16, "amplitudeVpp": 1, "frequencyHz": 1000, "vrhMode": 0}
            status = "skipped" if skipped else "complete"
            job = {"id": f"job_{index:03d}", "settings": settings, "status": status,
                   "firstCode": 1, "lastCode": 255, "skipReason": "fixture pruning" if skipped else None}
            jobs.append(job)
            (group / "group.json").write_text(json.dumps(job), encoding="utf-8")
            (group / "README_文件说明.txt").write_text("本文件夹是一组固定PGA/输入/VRH条件。跳过时无CSV，不代表采到零值。", encoding="utf-8")
            if skipped:
                continue
            (group / ".storage.json").write_text(json.dumps({"logicalId": f"child_{index:03d}", "campaignId": "batch_78", "kind": "run", "layoutVersion": 1}), encoding="utf-8")
            (group / "run.json").write_text(json.dumps({"status": status, "settings": settings}), encoding="utf-8")
            code = group / "code_08_0064mV"
            code.mkdir()
            for channel in range(1, 5):
                (code / f"CH{channel}.csv").write_bytes(f"time_s,voltage_V\n0,{2.7 + channel / 1000:.6f}\n0.000001,2.71\n".encode())
            for filename, payload in {
                    "capture.json": b'{"status":"saved","pointsPerChannel":2}',
                    "assessment.json": b'{"pulseDetected":true,"actualThresholdMv":70.2}',
                    "sampling_check.json": b'{"pointTargetMet":true,"interpolation":false}',
                    "scope.jpg": b'\xff\xd8' + bytes(range(256)) + b'\xff\xd9'}.items():
                (code / filename).write_bytes(payload)
            retry = group / "retry_attempts" / "attempt_01"
            retry.mkdir(parents=True)
            (retry / "CH1.partial.csv").write_bytes(b'time_s,voltage_V\n0,2.7\n')
            (retry / "error.txt").write_text("超时片段，未完成，保留用于排查。", encoding="utf-8")
            report = group / "reports"
            report.mkdir()
            (report / "checksums.json").write_text('{"report":"existing bytes retained"}', encoding="utf-8")
        (self.source / "batch.json").write_text(json.dumps({"id": "batch_78", "jobs": jobs}), encoding="utf-8")
        (self.source / ".storage.json").write_text('{"logicalId":"batch_78","kind":"batch","campaignId":"batch_78","layoutVersion":1}', encoding="utf-8")
        (self.source / "README_文件说明.txt").write_text("整轮测试：78组，其中12组跳过；每组按阈值保留源文件。", encoding="utf-8")
        source_files = {file.relative_to(self.source).as_posix(): (file.stat().st_size, hashlib.sha256(file.read_bytes()).hexdigest())
                        for file in self.source.rglob('*') if file.is_file()}
        source_dirs = {folder.relative_to(self.source).as_posix() for folder in self.source.rglob('*') if folder.is_dir()}
        direct_groups = [folder for folder in self.source.iterdir() if folder.is_dir()]
        self.assertEqual(len(direct_groups), 78)
        self.assertFalse((self.source / "conditions").exists())
        skipped_groups = [folder for folder in direct_groups if json.loads((folder / "group.json").read_text())["status"] == "skipped"]
        self.assertEqual(len(skipped_groups), 12)
        self.assertTrue(all(not list(folder.rglob('*.csv')) for folder in skipped_groups))
        result = self.create()
        extracted = self.base / "roundtrip78"
        extracted.mkdir()
        with zstd.open(self.archive, "rb") as decoded:
            with tarfile.open(fileobj=decoded, mode="r|") as archived:
                archived.extractall(extracted, filter="data")
        restored = extracted / self.source.name
        restored_files = {file.relative_to(restored).as_posix(): (file.stat().st_size, hashlib.sha256(file.read_bytes()).hexdigest())
                          for file in restored.rglob('*') if file.is_file()}
        restored_dirs = {folder.relative_to(restored).as_posix() for folder in restored.rglob('*') if folder.is_dir()}
        self.assertEqual(source_files, restored_files)
        self.assertEqual(source_dirs, restored_dirs)
        self.assertEqual(len([folder for folder in restored.iterdir() if folder.is_dir()]), 78)
        self.assertEqual(list(self.archive_root.rglob('*.tar.zst')), [self.archive])
        self.assertEqual(result["verifiedFiles"], len(source_files))
        self.assertEqual(set(source_files), {item["path"] for item in run_archive.verified_manifest(self.source)["files"]})
        print("direct78_coverage=" + json.dumps({"groups": 78, "measuredGroups": 66, "skippedGroups": 12,
              "files": len(source_files), "directories": len(source_dirs), "sourceBytes": result["verifiedBytes"],
              "archiveCount": 1, "allPathsSizesAndSha256Match": True}))

    def test_restart_skips_only_unchanged_source_with_previous_verified_proof(self):
        self.create()
        before = self.archive.stat().st_mtime_ns
        status = self.create()
        self.assertTrue(status["skippedUnchanged"])
        self.assertEqual(self.archive.stat().st_mtime_ns, before)
        with (self.source / "retry_01" / "CH1.csv").open("ab") as output:
            output.write(b'0.999999,2.800000\n')
        status = self.create()
        self.assertFalse(status["skippedUnchanged"])
        self.assertTrue(status["verified"])
        self.assertNotEqual(self.archive.stat().st_mtime_ns, before)

    def test_mutating_source_preserves_previous_archive_and_marks_retry(self):
        if sys.version_info < (3, 14):
            self.skipTest("in-process mutation hook requires Python 3.14")
        self.create()
        previous = self.archive.read_bytes()
        real_verify = run_archive.verify_archive
        def mutate_after_verifying(path, progress=None):
            proof = real_verify(path, progress)
            (self.source / "batch.json").write_text('{"changed":true}', encoding="utf-8")
            return proof
        with patch.object(run_archive, "verify_archive", side_effect=mutate_after_verifying):
            with self.assertRaisesRegex(RuntimeError, "Source changed"):
                self.create(force=True)
        self.assertEqual(self.archive.read_bytes(), previous)
        status = run_archive.get_archive_status(self.source)
        self.assertEqual(status["state"], "error")
        self.assertTrue(status["retryPending"])
        self.assertTrue(status["previousArchiveRetained"])
        self.assertFalse(status["verified"])
        self.assertFalse(list(self.folder.glob('*.partial')))
        self.verify()

    def test_same_size_source_rewrite_with_restored_mtime_is_detected(self):
        if sys.version_info < (3, 14):
            self.skipTest("in-process Windows change-time hook requires Python 3.14")
        self.create()
        previous = self.archive.read_bytes()
        target = self.source / "scope.jpg"
        original = target.stat()
        real_verify = run_archive.verify_archive
        def rewrite_after_verify(path, progress=None):
            proof = real_verify(path, progress)
            data = bytearray(target.read_bytes())
            data[0] ^= 1
            target.write_bytes(data)
            os.utime(target, ns=(original.st_atime_ns, original.st_mtime_ns))
            return proof
        with patch.object(run_archive, "verify_archive", side_effect=rewrite_after_verify):
            with self.assertRaisesRegex(RuntimeError, "Source changed"):
                self.create(force=True)
        self.assertEqual(self.archive.read_bytes(), previous)
        self.assertFalse(run_archive.get_archive_status(self.source)["verified"])
        self.assertTrue(run_archive.get_archive_status(self.source)["retryPending"])

    def test_snapshot_native_change_time_matches_opened_handle_without_payload_open(self):
        file = self.source / "scope.jpg"
        stat = file.stat()
        with file.open("rb") as opened:
            expected = os.fstat(opened.fileno()).st_ctime_ns
        self.assertEqual(run_archive._source_change_ns(file, stat), expected)
        with patch.object(Path, "open", side_effect=AssertionError("snapshot opened file payload")):
            files, _, _ = run_archive._snapshot(self.source)
        item = next(item for item in files if item["path"] == "scope.jpg")
        self.assertEqual(item["changeNs"], expected)
        self.assertEqual((item["inode"], item["device"]), (stat.st_ino, stat.st_dev))

    def test_snapshot_nonwindows_fallback_uses_stat_change_time(self):
        file = self.source / "scope.jpg"
        stat = file.stat()
        with patch.object(run_archive.os, "name", "posix"):
            self.assertEqual(run_archive._source_change_ns(file, stat), stat.st_ctime_ns)

    def test_detached_subdirectory_is_explicit_failure_and_preserves_old_archive(self):
        if sys.version_info < (3, 14):
            self.skipTest("in-process detached drive hook requires Python 3.14")
        self.create()
        previous = self.archive.read_bytes()
        def unreadable_walk(*args, **kwargs):
            kwargs["onerror"](OSError(1117, "simulated detached source disk"))
            return iter(())
        with patch.object(run_archive.os, "walk", side_effect=unreadable_walk):
            with self.assertRaisesRegex(OSError, "detached source disk"):
                self.create(force=True)
        self.assertEqual(previous, self.archive.read_bytes())
        status = run_archive.get_archive_status(self.source)
        self.assertEqual(status["state"], "error")
        self.assertTrue(status["retryPending"])
        self.assertTrue(status["previousArchiveRetained"])
        self.assertFalse(status["verified"])
        self.assertFalse(list(self.folder.glob('*.partial')))

    def test_source_read_io_failure_preserves_original_and_previous_archive(self):
        if sys.version_info < (3, 14):
            self.skipTest("in-process detached read hook requires Python 3.14")
        self.create()
        previous = self.archive.read_bytes()
        original_open = Path.open
        failing_path = self.source / "retry_01" / "CH1.csv"
        original_bytes = failing_path.read_bytes()
        def fail_read(path, mode="r", *args, **kwargs):
            if path == failing_path and mode == "rb":
                raise OSError(1117, "simulated source read I/O failure")
            return original_open(path, mode, *args, **kwargs)
        with patch.object(Path, "open", fail_read):
            with self.assertRaisesRegex(OSError, "source read I/O failure"):
                self.create(force=True)
        self.assertEqual(previous, self.archive.read_bytes())
        self.assertEqual(original_bytes, failing_path.read_bytes())
        status = run_archive.get_archive_status(self.source)
        self.assertEqual(status["state"], "error")
        self.assertTrue(status["retryPending"])
        self.assertTrue(status["previousArchiveRetained"])
        self.assertFalse(status["verified"])
        self.assertFalse(list(self.folder.glob('*.partial')))

    def test_external_manifest_publish_failure_fails_closed(self):
        if sys.version_info < (3, 14):
            self.skipTest("in-process manifest publication hook requires Python 3.14")
        self.create()
        (self.source / "new-readme.txt").write_bytes(b'new original file')
        original_write_json = run_archive._write_json
        def fail_manifest(path, value):
            if Path(path) == self.folder / run_archive.MANIFEST_NAME:
                raise OSError(28, "simulated manifest publication failure")
            return original_write_json(path, value)
        with patch.object(run_archive, "_write_json", side_effect=fail_manifest):
            with self.assertRaisesRegex(OSError, "manifest publication failure"):
                self.create(force=True)
        status = run_archive.get_archive_status(self.source)
        self.assertEqual(status["state"], "error")
        self.assertFalse(status["verified"])
        with self.assertRaisesRegex(ValueError, "No current fully verified"):
            run_archive.verified_manifest(self.source)
        # The archive has independently verified complete contents even if the
        # separately published local proof failed; readers still fail closed.
        self.assertEqual(run_archive.verify_archive(self.archive)["fileCount"], 5)

    def test_truncated_archive_is_rejected(self):
        self.create()
        damaged = self.folder / "damaged.tar.zst"
        raw = self.archive.read_bytes()
        damaged.write_bytes(raw[:len(raw) // 2])
        if sys.version_info >= (3, 14):
            with self.assertRaises(Exception):
                run_archive.verify_archive(damaged)
        else:
            result = subprocess.run([run_archive._python314(), str(Path(run_archive.__file__)),
                                     "verify", "--archive", str(damaged)], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)

    def test_public_verifier_supports_bridge_interpreter(self):
        self.create()
        self.assertTrue(run_archive.verify_archive(self.archive)["verified"])

    def test_external_verified_manifest_binds_to_source_and_archive(self):
        status = self.create()
        manifest = run_archive.verified_manifest(self.source)
        self.assertEqual(len(manifest["files"]), 4)
        self.assertEqual(status["archiveProof"]["sha256"], run_archive._file_sha256(self.archive))
        with (self.source / "scope.jpg").open("ab") as output:
            output.write(b'changed')
        with self.assertRaisesRegex(ValueError, "Source campaign changed"):
            run_archive.verified_manifest(self.source)
        self.assertEqual(len(run_archive.verified_manifest(self.source, check_source=False)["files"]), 4)

    def test_tampered_external_manifest_is_rejected(self):
        self.create()
        with (self.folder / run_archive.MANIFEST_NAME).open("ab") as output:
            output.write(b' ')
        with self.assertRaisesRegex(ValueError, "integrity manifest changed"):
            run_archive.verified_manifest(self.source)

    def test_retry_pending_recovers_persisted_request_after_dead_worker(self):
        self.folder.mkdir(parents=True)
        run_archive._write_json(self.folder / run_archive.REQUEST_NAME,
                                {"source": str(self.source), "token": "old-request"})
        run_archive._write_json(self.folder / run_archive.WORKER_LOCK,
                                {"pid": 99999999, "token": "dead"})
        run_archive._write_json(self.folder / run_archive.STATUS_NAME,
                                {"state": "compressing", "verified": False})
        restarted = run_archive.retry_pending(self.archive_root)
        self.assertEqual(len(restarted), 1)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            status = run_archive.get_archive_status(self.source)
            if status.get("state") == "verified" and not (self.folder / run_archive.WORKER_LOCK).exists():
                break
            time.sleep(0.05)
        self.assertEqual(status["state"], "verified")
        self.assertTrue(run_archive.verified_manifest(self.source))
        self.assertEqual(run_archive.retry_pending(self.archive_root), [])

    def test_different_campaigns_serialize_removable_disk_work(self):
        if sys.version_info < (3, 14):
            self.skipTest("in-process concurrency hook requires Python 3.14")
        second = self.source_root / "second_campaign"
        second.mkdir()
        (second / "wave.csv").write_bytes(b'1,2\n' * 200)
        real_verify = run_archive.verify_archive
        active, peak = 0, 0
        def slow_verify(path, progress=None):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            try:
                time.sleep(0.15)
                return real_verify(path, progress)
            finally:
                active -= 1
        with patch.object(run_archive, "verify_archive", side_effect=slow_verify):
            with ThreadPoolExecutor(max_workers=2) as executor:
                jobs = [executor.submit(run_archive.archive_campaign, source, self.archive_root)
                        for source in (self.source, second)]
                results = [job.result(timeout=10) for job in jobs]
        self.assertTrue(all(result["verified"] for result in results))
        self.assertEqual(peak, 1)

    def blocked_authority(self):
        local_config = self.base / "local-storage-config.json"
        local_config.write_text(json.dumps({"layoutVersion": 1, "sourceRoot": str(self.source_root),
                                             "archiveRoot": str(self.archive_root),
                                             "maintenance": {"blocked": True, "reason": "test disk maintenance"}}),
                                encoding="utf-8")
        return patch.object(run_archive, "PROJECT_CONFIG_PATH", local_config)

    def test_maintenance_blocks_public_source_operations_before_resolve(self):
        operations = [
            lambda: run_archive.archive_campaign(self.source),
            lambda: run_archive.archive_campaign(self.source, self.archive_root),
            lambda: run_archive.request_archive(self.source),
            lambda: run_archive.request_archive(self.source, self.archive_root),
            lambda: run_archive.verified_manifest(self.source),
            lambda: run_archive.verified_manifest(self.source, self.archive_root, check_source=False),
            lambda: run_archive._worker(self.source, self.archive_root),
        ]
        with self.blocked_authority(), patch.object(Path, "resolve", side_effect=AssertionError("resolve touched source")):
            for operation in operations:
                with self.assertRaisesRegex(OSError, "blocked for maintenance"):
                    operation()

    def test_maintenance_blocks_retry_scan_before_archive_resolve_or_directory_read(self):
        with self.blocked_authority(), patch.object(Path, "resolve", side_effect=AssertionError("resolve called")), \
                patch.object(Path, "iterdir", side_effect=AssertionError("directory scanned")):
            with self.assertRaisesRegex(OSError, "blocked for maintenance"):
                run_archive.retry_pending(self.archive_root)
            with self.assertRaisesRegex(OSError, "blocked for maintenance"):
                run_archive.retry_pending()

    def test_retry_pending_does_not_restart_suspended_historical_requests(self):
        for number, (request_suspended, status_suspended) in enumerate(((True, False), (False, True))):
            folder = self.archive_root / str(number)
            folder.mkdir(parents=True)
            run_archive._write_json(folder / run_archive.REQUEST_NAME,
                                    {"source": "unavailable-historical-source", "token": str(number), "suspended": request_suspended})
            run_archive._write_json(folder / run_archive.STATUS_NAME,
                                    {"state": "queued", "migrationSuspended": status_suspended})
        with patch.object(run_archive, "request_archive", side_effect=AssertionError("historical request restarted")):
            self.assertEqual(run_archive.retry_pending(self.archive_root), [])

    def test_explicit_request_and_worker_honor_suspended_historical_request(self):
        self.folder.mkdir(parents=True)
        run_archive._write_json(self.folder / run_archive.REQUEST_NAME,
                                {"source": str(self.source), "token": "historical", "suspended": True})
        with patch.object(run_archive.subprocess, "Popen") as process:
            self.assertEqual(run_archive.request_archive(self.source, self.archive_root)["state"], "suspended")
        process.assert_not_called()
        with patch.object(run_archive, "archive_campaign", side_effect=AssertionError("historical archive started")):
            run_archive._worker(self.source, self.archive_root)
        self.assertFalse((self.folder / run_archive.WORKER_LOCK).exists())

    def test_low_local_disk_space_has_explicit_retryable_status(self):
        if sys.version_info < (3, 14):
            self.skipTest("in-process disk hook requires Python 3.14")
        with patch.object(run_archive.shutil, "disk_usage", return_value=type("Usage", (), {"free": 0})()):
            with self.assertRaisesRegex(OSError, "Insufficient free space"):
                self.create()
        status = run_archive.get_archive_status(self.source)
        self.assertEqual(status["state"], "error")
        self.assertTrue(status["retryPending"])
        self.assertIn("Insufficient free space", status["error"])

    def test_async_request_creates_verified_archive_and_coalesces(self):
        first = run_archive.request_archive(self.source, self.archive_root)
        self.assertTrue(first["queued"])
        run_archive.request_archive(self.source, self.archive_root)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            status = run_archive.get_archive_status(self.source, self.archive_root)
            if status["state"] == "error":
                self.fail(status.get("error"))
            if status["state"] == "verified" and not (self.folder / run_archive.WORKER_LOCK).exists():
                break
            time.sleep(0.05)
        self.assertEqual(status["state"], "verified")
        self.assertFalse((self.folder / run_archive.WORKER_LOCK).exists())
        self.verify()

    def test_direct_group_child_request_archives_managed_campaign_not_group(self):
        from asc_test.storage import run_storage
        root, archives = self.base / "managed-direct", self.base / "managed-archives"
        run_storage.configure_storage(root, archives)
        batch = root / "20261130_120000_000001_大测试"
        batch.mkdir()
        run_storage.register_existing(root, "20261130_120000_000001_T06_batch", batch, "batch")
        group = batch / "001_PGA03_输入1Vpp_频率1kHz_内部VRH"
        group.mkdir()
        run_storage.register_existing(root, "20261130_120001_000001_T06_CH1_baseline", group,
                                      "run", "20261130_120000_000001_T06_batch")
        code = group / "code_08_0064mV"
        code.mkdir()
        (code / "CH1.csv").write_bytes(b'time_s,voltage_V\n0,2.7\n')
        result = run_archive.request_archive(code)
        self.assertTrue(result["queued"])
        self.assertEqual(Path(result["source"]), batch)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            status = run_archive.get_archive_status(batch, archives)
            if status.get("state") == "error":
                self.fail(status.get("error"))
            if status.get("state") == "verified" and not (archives / batch.name / run_archive.WORKER_LOCK).exists():
                break
            time.sleep(.05)
        self.assertEqual(status["state"], "verified")
        self.assertEqual(list(archives.rglob('*.tar.zst')), [archives / batch.name / (batch.name + '.tar.zst')])
        self.assertFalse((archives / group.name).exists())
        self.assertFalse((archives / code.name).exists())

    def test_new_created_group_slot_resolves_whole_test_and_fits_windows_path_budget(self):
        from asc_test.storage import run_storage
        root, archives = self.base / "future-direct", self.base / "future-archives"
        run_storage.configure_storage(root, archives)
        identity = "20261130_120000_000001_T06_batch"
        settings = {"gainCode": 6, "vrhMode": 2, "amplitudeVpp": 4, "frequencyHz": 100000,
                    "powerLevels": {"pwrCtl": 0, "ampIn": 1, "pga": 2, "sampAmp": 3, "comp": 7}}
        job = {"id": "job_001", "status": "planned", "firstCode": 1, "lastCode": 255,
               "settings": settings, "supplyAction": {"voltageVolts": 5.25}}
        batch_manifest = {"id": identity, "startedAt": "2026-11-30T12:00:00+08:00", "testItem": "T06_batch",
                          "vrhModes": [2], "firstCode": 1, "lastCode": 255,
                          "thresholdEncoding": "code-times-8mv-v2", "jobs": [job]}
        batch = run_storage.create_batch_path(root, identity, batch_manifest)
        child_manifest = {"firstCode": 1, "lastCode": 255, "settings": settings,
                          "thresholdEncoding": "code-times-8mv-v2",
                          "batchContext": {"batchId": identity, "jobId": "job_001"},
                          "campaignCondition": {"supplyAction": job["supplyAction"]}}
        child = run_storage.create_run_path(root, "20261130_120001_000001_T06_CH1_baseline", child_manifest)
        self.assertEqual(child.parent, batch)
        self.assertFalse((batch / "conditions").exists())
        self.assertTrue((child / "group.json").is_file())
        code = child / "code_FF_2040mV"
        code.mkdir()
        self.assertEqual(run_storage.campaign_path(code), batch)
        observed = []
        def record_request(path, archive_root=None, **options):
            observed.append(Path(path))
            return {"queued": True}
        with patch.object(run_archive, "request_archive", side_effect=record_request):
            self.assertTrue(run_storage.request_archive(code)["queued"])
        self.assertEqual(observed, [batch])
        from pathlib import PureWindowsPath
        samples = [PureWindowsPath("E:/runs") / batch.name / child.name / "code_FF_2040mV" / leaf
                   for leaf in ("CH1.csv", "capture.json", "assessment.json", "sampling_check.json", "scope.jpg")]
        samples += [PureWindowsPath("E:/runs") / batch.name / child.name / "retry_attempts" /
                    "attempt_01" / "code_FF_2040mV" / "sampling_check.json"]
        longest = max(len(str(path)) for path in samples)
        self.assertLessEqual(longest, 250)
        self.assertLessEqual(len(batch.name), 65)
        self.assertLessEqual(len(child.name), 135)
        print("direct_layout_windows_paths=" + json.dumps({"batchNameCharacters": len(batch.name),
              "groupNameCharacters": len(child.name), "maxSamplePathCharacters": longest,
              "limitCharacters": 250}, ensure_ascii=False))

    def test_unmanaged_test_directory_does_not_start_archive_worker(self):
        unmanaged = self.base / "unmanaged"
        unmanaged.mkdir()
        with patch.object(run_archive.subprocess, "Popen") as process:
            status = run_archive.request_archive(unmanaged)
        self.assertFalse(status["queued"])
        process.assert_not_called()

    def completion_policy(self, **overrides):
        config = self.base / "after-complete-policy.json"
        config.write_text(json.dumps({"layoutVersion": 1, "sourceRoot": str(self.source_root),
            "archiveRoot": str(self.archive_root), "archiveTrigger": "after-complete", **overrides}), encoding="utf-8")
        return patch.object(run_archive, "PROJECT_CONFIG_PATH", config)

    def batch_state(self, state, jobs=None):
        run_archive._write_json(self.source / "batch.json", {"status": state,
            "jobs": jobs if jobs is not None else [{"id": "job_001", "status": state}]})

    def test_after_complete_defers_all_unfinished_batch_states_without_worker(self):
        with self.completion_policy(), patch.object(run_archive.subprocess, "Popen") as process:
            for state in ("planned", "running", "aborted", "failed"):
                self.batch_state(state)
                with self.subTest(state=state):
                    result = run_archive.request_archive(self.source, self.archive_root)
                    self.assertEqual(result["state"], "deferred")
                    self.assertFalse(result["queued"])
                    self.assertEqual(result["acquisitionState"], state)
                    self.assertFalse((self.folder / run_archive.REQUEST_NAME).exists())
            process.assert_not_called()
        self.assertFalse(self.archive.exists())

    def test_after_complete_batch_requires_all_jobs_resolved_before_queueing(self):
        with self.completion_policy(), patch.object(run_archive.subprocess, "Popen") as process:
            for jobs in ([{"status": "complete"}, {"status": "running"}], [], None):
                run_archive._write_json(self.source / "batch.json", {"status": "complete", "jobs": jobs})
                self.assertEqual(run_archive.request_archive(self.source, self.archive_root)["state"], "deferred")
            process.assert_not_called()
            self.batch_state("complete", [{"status": "complete"}, {"status": "skipped"}])
            with patch.object(run_archive, "_acquire_lock", return_value=None):
                result = run_archive.request_archive(self.source, self.archive_root)
            self.assertTrue(result["queued"])
            self.assertEqual(result["state"], "queued")
            self.assertTrue((self.folder / run_archive.REQUEST_NAME).is_file())

    def test_after_complete_standalone_requires_complete_and_no_incomplete_marker(self):
        (self.source / "batch.json").unlink()
        with self.completion_policy(), patch.object(run_archive.subprocess, "Popen") as process:
            for state in ("planned", "running", "aborted", "failed"):
                run_archive._write_json(self.source / "run.json", {"status": state})
                self.assertEqual(run_archive.request_archive(self.source, self.archive_root)["state"], "deferred")
            run_archive._write_json(self.source / "run.json", {"status": "complete"})
            marker = self.source / "INCOMPLETE.txt"
            marker.write_text("not committed")
            self.assertEqual(run_archive.request_archive(self.source, self.archive_root)["state"], "deferred")
            marker.unlink()
            with patch.object(run_archive, "_acquire_lock", return_value=None):
                self.assertTrue(run_archive.request_archive(self.source, self.archive_root)["queued"])
            process.assert_not_called()

    def test_after_complete_manual_uses_exact_identity_json_and_required_files(self):
        (self.source / "batch.json").unlink()
        identity = "阈值 32mV_1"
        run_archive._write_json(self.source / ".storage.json", {"logicalId": identity, "kind": "manual"})
        run_archive._write_json(self.source / "unrelated-report.json", {"complete": True, "requiredFiles": ["scope.jpg"]})
        measurement = self.source / (identity + ".json")
        with self.completion_policy(), patch.object(run_archive.subprocess, "Popen") as process:
            self.assertEqual(run_archive.request_archive(self.source, self.archive_root)["state"], "deferred")
            run_archive._write_json(measurement, {"complete": True, "requiredFiles": ["missing.csv"]})
            self.assertEqual(run_archive.request_archive(self.source, self.archive_root)["state"], "deferred")
            run_archive._write_json(measurement, {"complete": True, "requiredFiles": ["scope.jpg"]})
            marker = self.source / "INCOMPLETE.txt"
            marker.write_text("failed capture")
            self.assertEqual(run_archive.request_archive(self.source, self.archive_root)["state"], "deferred")
            marker.unlink()
            with patch.object(run_archive, "_acquire_lock", return_value=None):
                self.assertTrue(run_archive.request_archive(self.source, self.archive_root)["queued"])
            process.assert_not_called()

    def test_old_request_worker_defers_resumed_capture_and_preserves_previous_archive(self):
        self.create()
        old_archive = self.archive.read_bytes()
        old_proof = run_archive.get_archive_status(self.source)["archiveProof"]
        run_archive._write_json(self.folder / run_archive.REQUEST_NAME,
                                {"source": str(self.source), "token": "previous-completion"})
        self.batch_state("running")
        with self.completion_policy(), patch.object(run_archive, "archive_campaign") as compress:
            run_archive._worker(self.source, self.archive_root)
            compress.assert_not_called()
        result = run_archive.get_archive_status(self.source)
        self.assertEqual(result["state"], "deferred")
        self.assertFalse(result["queued"])
        self.assertTrue(result["previousArchiveRetained"])
        self.assertEqual(result["archiveProof"], old_proof)
        self.assertEqual(old_archive, self.archive.read_bytes())
        self.assertFalse((self.folder / run_archive.WORKER_LOCK).exists())
        self.assertEqual(run_archive._read_json(self.folder / run_archive.REQUEST_NAME)["token"], "previous-completion")

    def test_retry_pending_does_not_wake_unfinished_after_complete_source(self):
        self.folder.mkdir(parents=True)
        run_archive._write_json(self.folder / run_archive.REQUEST_NAME,
                                {"source": str(self.source), "token": "old-token"})
        self.batch_state("aborted")
        with self.completion_policy(), patch.object(run_archive, "request_archive") as request:
            self.assertEqual(run_archive.retry_pending(self.archive_root), [])
            request.assert_not_called()
        self.assertEqual(run_archive.get_archive_status(self.source)["state"], "deferred")

    def test_automatic_rechecks_after_waiting_for_global_io_lock(self):
        if sys.version_info < (3, 14):
            self.skipTest("in-process global lock transition requires Python 3.14")
        self.batch_state("complete", [{"status": "complete"}])
        original_acquire = run_archive._acquire_lock
        def resume_when_global_lock_acquired(path, token=None):
            if Path(path).name == run_archive.GLOBAL_LOCK:
                self.batch_state("running")
            return original_acquire(path, token)
        with self.completion_policy(), patch.object(run_archive, "_acquire_lock", side_effect=resume_when_global_lock_acquired), \
                patch.object(run_archive, "_snapshot", side_effect=AssertionError("snapshot started while source resumed")):
            result = run_archive.archive_campaign(self.source, self.archive_root, _automatic=True)
        self.assertEqual(result["state"], "deferred")
        self.assertFalse(result["queued"])
        self.assertFalse(self.archive.exists())
        self.assertFalse((self.folder / run_archive.WRITE_LOCK).exists())
        self.assertFalse((self.archive_root / run_archive.GLOBAL_LOCK).exists())

    def test_complete_worker_is_allowed_and_does_not_busy_retry_deferred_result(self):
        self.batch_state("complete", [{"status": "complete"}, {"status": "skipped"}])
        self.folder.mkdir(parents=True)
        run_archive._write_json(self.folder / run_archive.REQUEST_NAME,
                                {"source": str(self.source), "token": "completion"})
        with self.completion_policy(), patch.object(run_archive, "archive_campaign", return_value={"state": "deferred", "queued": False}) as compress:
            run_archive._worker(self.source, self.archive_root)
            compress.assert_called_once_with(self.source, self.archive_root, _automatic=True)
        self.assertFalse((self.folder / run_archive.WORKER_LOCK).exists())

    def test_complete_after_complete_worker_publishes_one_verified_campaign(self):
        if sys.version_info < (3, 14):
            self.skipTest("patched local authority stays in-process on Python 3.14")
        self.batch_state("complete", [{"status": "complete"}, {"status": "skipped"}])
        self.folder.mkdir(parents=True)
        run_archive._write_json(self.folder / run_archive.REQUEST_NAME,
                                {"source": str(self.source), "token": "final-completion"})
        with self.completion_policy():
            run_archive._worker(self.source, self.archive_root)
        result = run_archive.get_archive_status(self.source)
        self.assertEqual(result["state"], "verified")
        self.assertEqual(result["processedRequestToken"], "final-completion")
        self.assertTrue(run_archive.verify_archive(self.archive)["verified"])

    def test_automatic_resume_during_verification_defers_without_replacing_old_archive(self):
        if sys.version_info < (3, 14):
            self.skipTest("in-process resume hook requires Python 3.14")
        self.create()
        previous = self.archive.read_bytes()
        self.batch_state("complete", [{"status": "complete"}])
        verify = run_archive.verify_archive
        def resume_after_verification(path, progress=None):
            result = verify(path, progress)
            self.batch_state("running")
            return result
        with self.completion_policy(), patch.object(run_archive, "verify_archive", side_effect=resume_after_verification):
            result = run_archive.archive_campaign(self.source, self.archive_root, _automatic=True)
        self.assertEqual(result["state"], "deferred")
        self.assertFalse(result["queued"])
        self.assertEqual(previous, self.archive.read_bytes())
        self.assertFalse(list(self.folder.glob('*.partial')))

    def test_explicit_archive_root_child_request_still_observes_whole_batch_gate(self):
        self.batch_state("running")
        child = self.source / "child_complete"
        child.mkdir()
        run_archive._write_json(child / "run.json", {"status": "complete"})
        with self.completion_policy(), patch.object(run_archive, "_campaign_source", return_value=self.source) as resolve, \
                patch.object(run_archive.subprocess, "Popen") as process:
            result = run_archive.request_archive(child, self.archive_root)
        resolve.assert_called_once_with(child)
        process.assert_not_called()
        self.assertEqual(result["state"], "deferred")
        self.assertEqual(result["acquisitionState"], "running")

    def test_marked_manual_wrapper_waits_for_its_registered_child(self):
        (self.source / "batch.json").unlink()
        run_archive._write_json(self.source / ".storage.json", {"logicalId": "wrapper", "kind": "manual",
            "organizationalContainer": True, "physicalLayout": "simple-groups-v2"})
        child = self.source / "measurement_group"
        child.mkdir()
        run_archive._write_json(child / ".storage.json", {"logicalId": "child", "campaignId": "wrapper", "kind": "run"})
        run_archive._write_json(child / "run.json", {"status": "aborted"})
        with self.completion_policy():
            self.assertFalse(run_archive._automatic_completion(self.source)["ready"])
            run_archive._write_json(child / "run.json", {"status": "complete"})
            self.assertTrue(run_archive._automatic_completion(self.source)["ready"])

    def test_automatic_resume_before_snapshot_returns_deferred_not_error(self):
        if sys.version_info < (3, 14):
            self.skipTest("in-process acquisition transition hook requires Python 3.14")
        self.batch_state("complete", [{"status": "complete"}])
        def resume_while_snapshot(_source):
            self.batch_state("running")
            raise RuntimeError("source changed during snapshot")
        with self.completion_policy(), patch.object(run_archive, "_snapshot", side_effect=resume_while_snapshot):
            result = run_archive.archive_campaign(self.source, self.archive_root, _automatic=True)
        self.assertEqual(result["state"], "deferred")
        self.assertFalse(result["retryPending"])
        self.assertIsNone(result["error"])

    def test_after_complete_policy_does_not_change_explicit_offline_archive_or_outside_root(self):
        self.batch_state("aborted")
        with self.completion_policy():
            result = run_archive.archive_campaign(self.source, self.archive_root, force=True)
            self.assertTrue(result["verified"])
            self.assertTrue(run_archive._automatic_completion(self.base / "outside-policy-root")["ready"])
        with self.completion_policy(archiveTrigger="after-stop"):
            self.assertTrue(run_archive._automatic_completion(self.source)["ready"])

    def custom_archive(self, filename, members, manifest):
        from compression import zstd
        archive = self.base / filename
        with zstd.open(archive, "wb", level=9) as compressed:
            with tarfile.open(fileobj=compressed, mode="w|", format=tarfile.PAX_FORMAT) as stream:
                for name, payload in members:
                    info = tarfile.TarInfo(name)
                    if payload is None:
                        info.type = tarfile.DIRTYPE
                        stream.addfile(info)
                    else:
                        info.size = len(payload)
                        stream.addfile(info, io.BytesIO(payload))
                encoded = json.dumps(manifest).encode()
                info = tarfile.TarInfo(run_archive.MANIFEST_NAME)
                info.size = len(encoded)
                stream.addfile(info, io.BytesIO(encoded))
        return archive

    def test_fast_skip_rebuilds_equal_size_corrupted_archive_with_preserved_mtime(self):
        self.create()
        before = self.archive.stat()
        content = bytearray(self.archive.read_bytes())
        content[len(content) // 2] ^= 1
        self.archive.write_bytes(content)
        os.utime(self.archive, ns=(before.st_atime_ns, before.st_mtime_ns))
        result = self.create()
        self.assertTrue(result["verified"])
        self.assertFalse(result["skippedUnchanged"])
        self.assertTrue(run_archive.verify_archive(self.archive)["verified"])

    def test_verifier_rejects_missing_extra_duplicate_and_colliding_directories(self):
        if sys.version_info < (3, 14):
            self.skipTest("custom fixture creation uses Python 3.14")
        payload = b'abc'
        base_manifest = {"version": 1, "campaignName": "campaign", "hashAlgorithm": "sha256",
                         "directories": ["empty"], "files": [{"path": "data.csv", "size": 3,
                         "sha256": hashlib.sha256(payload).hexdigest()}]}
        cases = [
            [("campaign", None), ("campaign/data.csv", payload)],
            [("campaign", None), ("campaign/empty", None), ("other-root", None), ("campaign/data.csv", payload)],
            [("campaign", None), ("campaign/empty", None), ("campaign/empty", None), ("campaign/data.csv", payload)],
            [("campaign", None), ("campaign/empty", None), ("campaign/EMPTY", None), ("campaign/data.csv", payload)],
            [("campaign", None), ("campaign/empty", None), ("campaign/data.csv", None), ("campaign/data.csv", payload)],
        ]
        for number, members in enumerate(cases):
            archive = self.custom_archive(f"unsafe-{number}.tar.zst", members, base_manifest)
            with self.subTest(number=number), self.assertRaises(ValueError):
                run_archive.verify_archive(archive)

    def test_path_validation_rejects_aliases_windows_devices_and_unsafe_roots(self):
        for name in (".", "../escape", "campaign/./file", "campaign//file", "campaign/dir/", "campaign\\file",
                     "C:escape", "/absolute", "campaign/NUL.txt", "campaign/trailing.", "campaign/trailing ",
                     "campaign/COM1", "campaign/bad:name", "campaign/bad?name"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                run_archive._safe_member(name)
        for root in ("..", ".", "C:", "campaign/sub", "NUL", ".archive-integrity.json"):
            with self.subTest(root=root), self.assertRaises(ValueError):
                run_archive._manifest_layout({"version": 1, "campaignName": root, "hashAlgorithm": "sha256",
                                              "directories": [], "files": []})

    def test_restore_public_api_roundtrip_empty_directory_and_exact_mtime(self):
        source_data = {file.relative_to(self.source).as_posix(): file.read_bytes()
                       for file in self.source.rglob('*') if file.is_file()}
        timestamps = {file.relative_to(self.source).as_posix(): file.stat().st_mtime_ns
                      for file in self.source.rglob('*') if file.is_file()}
        self.create()
        destination = self.base / "restored-public"
        destination.mkdir()
        result = run_archive.restore_archive(self.archive, destination)
        self.assertTrue(result["restored"])
        self.assertTrue(result["verified"])
        campaign = Path(result["campaignPath"])
        actual = {file.relative_to(campaign).as_posix(): file.read_bytes() for file in campaign.rglob('*') if file.is_file()}
        self.assertEqual(source_data, actual)
        self.assertTrue((campaign / "empty").is_dir())
        self.assertTrue((destination / run_archive.MANIFEST_NAME).is_file())
        for name, expected in timestamps.items():
            self.assertEqual((campaign / name).stat().st_mtime_ns, expected)
        self.assertFalse(list(self.base.glob('*.restore-staging-*')))

    def test_restore_rejects_nonempty_destination_without_overwrite(self):
        self.create()
        destination = self.base / "existing-destination"
        destination.mkdir()
        original = destination / "original.txt"
        original.write_bytes(b'never overwrite')
        with self.assertRaises((FileExistsError, ValueError)):
            run_archive.restore_archive(self.archive, destination)
        self.assertEqual(original.read_bytes(), b'never overwrite')

    def test_restore_failure_retains_staging_and_never_publishes_destination(self):
        self.create()
        bad = self.base / "truncated-restore.tar.zst"
        content = self.archive.read_bytes()
        bad.write_bytes(content[:len(content) // 2])
        destination = self.base / "failed-restore"
        with self.assertRaises((RuntimeError, ValueError)):
            run_archive.restore_archive(bad, destination)
        self.assertFalse(destination.exists())
        staging = list(self.base.glob('failed-restore.restore-staging-*'))
        self.assertEqual(len(staging), 1)
        failure = json.loads((staging[0] / '.restore-failed.json').read_text())
        self.assertEqual(failure["state"], "failed")
        self.assertFalse(failure["restored"])

    def test_restore_rejects_malicious_paths_links_and_missing_empty_groups(self):
        if sys.version_info < (3, 14):
            self.skipTest("malicious fixtures use Python 3.14 compression")
        from compression import zstd
        manifest = {"version": 1, "campaignName": "campaign", "hashAlgorithm": "sha256",
                    "directories": ["empty"], "files": []}
        unsafe = self.custom_archive("traversal-restore.tar.zst", [("campaign", None), ("../escape.txt", b'bad')], manifest)
        missing = self.custom_archive("missing-empty-restore.tar.zst", [("campaign", None)], manifest)
        linked = self.base / "link-restore.tar.zst"
        with zstd.open(linked, "wb", level=9) as compressed:
            with tarfile.open(fileobj=compressed, mode="w|") as stream:
                member = tarfile.TarInfo("campaign/linked")
                member.type = tarfile.SYMTYPE
                member.linkname = "../outside"
                stream.addfile(member)
        for number, archived in enumerate((unsafe, missing, linked)):
            destination = self.base / f"malicious-result-{number}"
            with self.subTest(archive=archived.name), self.assertRaises(RuntimeError):
                run_archive.restore_archive(archived, destination)
            self.assertFalse(destination.exists())
        self.assertFalse((self.base / "escape.txt").exists())

    def test_restore_rereads_disk_files_and_rejects_postwrite_mismatch(self):
        if sys.version_info < (3, 14):
            self.skipTest("in-process disk reread hook requires Python 3.14")
        self.create()
        destination = self.base / "disk-check-failure"
        real_hash = run_archive._file_sha256
        def corrupt_disk_proof(path):
            if ".restore-staging-" in str(path) and Path(path).name == "CH1.csv":
                return "0" * 64
            return real_hash(path)
        with patch.object(run_archive, "_file_sha256", side_effect=corrupt_disk_proof):
            with self.assertRaisesRegex(RuntimeError, "disk SHA256 mismatch"):
                run_archive.restore_archive(self.archive, destination)
        self.assertFalse(destination.exists())

    def test_restore_rejects_reparse_ancestor(self):
        self.create()
        destination = self.base / "reparse-destination"
        with patch.object(run_archive, "_no_reparse_ancestors", side_effect=ValueError("reparse forbidden")):
            with self.assertRaisesRegex(ValueError, "reparse forbidden"):
                run_archive.restore_archive(self.archive, destination)


if __name__ == "__main__":
    unittest.main()
