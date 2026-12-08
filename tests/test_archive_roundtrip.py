import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from tools import archive_roundtrip
import run_archive


class BoundedRoundtripTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.source = self.base / "2026-12-01_旧测试_2组"
        self.source.mkdir()
        (self.source / "空组_已跳过").mkdir()
        group = self.source / "第001组_PGA3_输入1Vpp"
        code = group / "code_08_0064mV"
        code.mkdir(parents=True)
        (self.source / "batch.json").write_text('{"jobs":[{"status":"complete"},{"status":"skipped"}]}', encoding="utf-8")
        (group / "README_文件说明.txt").write_text("逐文件恢复验证，不把跳过当成测量。", encoding="utf-8")
        for channel in range(1, 5):
            (code / f"CH{channel}.csv").write_bytes(b'time,voltage\n' + b'0.000001,2.70001\n' * (4000 + channel))
        (code / "capture.json").write_bytes(b'{"points":4000}')
        (code / "scope.jpg").write_bytes(bytes(range(256)) * 5)
        (code / "empty.dat").write_bytes(b'')
        self.expected_files = {p.relative_to(self.source).as_posix(): p.read_bytes()
                               for p in self.source.rglob('*') if p.is_file()}
        self.status = run_archive.archive_campaign(self.source, self.base / "archives")
        self.archive = Path(self.status["archive"])
        self.work = self.base / "work"

    def custom_bound_archive(self, filename, entries, manifest):
        from compression import zstd
        folder = self.base / filename
        folder.mkdir()
        archived = folder / (filename + ".tar.zst")
        with zstd.open(archived, "wb", level=9) as compressed:
            with tarfile.open(fileobj=compressed, mode="w|", format=tarfile.PAX_FORMAT) as stream:
                for name, payload in entries:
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
        run_archive._write_json(folder / run_archive.MANIFEST_NAME, manifest)
        stat = archived.stat()
        run_archive._write_json(folder / run_archive.STATUS_NAME, {
            "state": "verified", "verified": True, "sourceSignature": manifest.get("sourceSignature"),
            "manifestSha256": run_archive._file_sha256(folder / run_archive.MANIFEST_NAME),
            "archiveProof": {"size": stat.st_size, "mtimeNs": stat.st_mtime_ns,
                             "sha256": run_archive._file_sha256(archived)}})
        return archived

    def test_valid_every_byte_reaches_disk_and_empty_groups_are_retained(self):
        proof = archive_roundtrip.roundtrip_archive(self.archive, self.work,
                    expected_archive_sha=self.status["archiveProof"]["sha256"], max_batch_bytes=1024 * 1024)
        self.assertTrue(proof["verified"])
        self.assertTrue(proof["restoredEveryFileToDiskAndReadBack"])
        self.assertTrue(proof["notFullTreeRetained"])
        self.assertEqual(proof["mode"], "bounded-per-file-roundtrip")
        self.assertEqual(proof["fileCount"], len(self.expected_files))
        self.assertEqual(proof["sourceBytes"], sum(map(len, self.expected_files.values())))
        workspace = Path(proof["workspace"])
        self.assertTrue((Path(proof["campaignPath"]) / "空组_已跳过").is_dir())
        remaining = [p.relative_to(workspace).as_posix() for p in workspace.rglob('*') if p.is_file()]
        self.assertEqual(remaining, ['.roundtrip-proof.json'])
        self.assertLessEqual(proof["peakPayloadBytes"], 1024 * 1024)
        self.assertLess(proof["peakPayloadBytes"], proof["sourceBytes"])
        self.assertGreater(proof["diskBytesWrittenAndReadBack"], proof["sourceBytes"])
        self.assertEqual({p.relative_to(self.source).as_posix(): p.read_bytes()
                          for p in self.source.rglob('*') if p.is_file()}, self.expected_files)

    def test_wrong_expected_archive_sha_rejects_before_workspace(self):
        with self.assertRaises((ValueError, RuntimeError)):
            archive_roundtrip.roundtrip_archive(self.archive, self.work, expected_archive_sha="0" * 64)
        self.assertFalse(self.work.exists())

    def test_too_large_member_rejects_before_workspace(self):
        with self.assertRaises((ValueError, RuntimeError)):
            archive_roundtrip.roundtrip_archive(self.archive, self.work, max_batch_bytes=10)
        self.assertFalse(self.work.exists())

    def test_missing_declared_empty_group_is_not_marked_complete(self):
        if sys.version_info < (3, 14):
            self.skipTest("custom fixture uses Python 3.14")
        manifest = {"version": 1, "campaignName": "campaign", "hashAlgorithm": "sha256",
                    "directories": ["empty_skipped"], "files": [], "sourceSignature": "fixture"}
        archived = self.custom_bound_archive("missing-empty", [("campaign", None)], manifest)
        with self.assertRaisesRegex(RuntimeError, "coverage"):
            archive_roundtrip.roundtrip_archive(archived, self.work)
        workspaces = list(self.work.iterdir())
        self.assertEqual(len(workspaces), 1)
        self.assertTrue((workspaces[0] / '.roundtrip-failed.json').is_file())
        self.assertFalse((workspaces[0] / '.roundtrip-proof.json').exists())

    def test_traversal_is_rejected_without_writing_outside_workspace(self):
        if sys.version_info < (3, 14):
            self.skipTest("custom fixture uses Python 3.14")
        manifest = {"version": 1, "campaignName": "campaign", "hashAlgorithm": "sha256",
                    "directories": [], "files": [], "sourceSignature": "fixture"}
        archived = self.custom_bound_archive("traversal", [("campaign", None), ("../escape.bin", b'bad')], manifest)
        with self.assertRaisesRegex(RuntimeError, "Unsafe archive"):
            archive_roundtrip.roundtrip_archive(archived, self.work)
        self.assertFalse((self.work / "escape.bin").exists())
        self.assertTrue(list(self.work.glob('*/.roundtrip-failed.json')))

    def test_disk_reread_hash_failure_retains_unverified_payload_evidence(self):
        if sys.version_info < (3, 14):
            self.skipTest("in-process disk hash hook requires Python 3.14")
        real_hash = run_archive._file_sha256
        def wrong_disk_hash(path):
            if "roundtrip_" in str(path) and Path(path).name == "CH1.csv":
                return "0" * 64
            return real_hash(path)
        with patch.object(run_archive, "_file_sha256", side_effect=wrong_disk_hash):
            with self.assertRaisesRegex(RuntimeError, "disk reread SHA256"):
                archive_roundtrip.roundtrip_archive(self.archive, self.work)
        self.assertEqual(len(list(self.work.glob('*/.roundtrip-failed.json'))), 1)
        self.assertEqual(len(list(self.work.rglob('CH1.csv'))), 1)
        self.assertFalse(list(self.work.glob('*/.roundtrip-proof.json')))

    def test_compressed_corruption_rejects_and_retains_failed_evidence(self):
        content = bytearray(self.archive.read_bytes())
        stat = self.archive.stat()
        content[len(content) // 2] ^= 1
        self.archive.write_bytes(content)
        os.utime(self.archive, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        with self.assertRaises((RuntimeError, ValueError)):
            archive_roundtrip.roundtrip_archive(self.archive, self.work)
        self.assertTrue(list(self.work.glob('*/.roundtrip-failed.json')))


if __name__ == "__main__":
    unittest.main()
