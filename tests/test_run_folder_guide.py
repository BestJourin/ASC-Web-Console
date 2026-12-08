import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from asc_test.storage import run_folder_guide
from asc_test.automation.t06_baseline import PGA_GAINS


class FolderGuideTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / "source"
        self.archive = self.base / "archive"
        self.root.mkdir()
        self.local_config = self.base / "storage-config.json"
        self.local_config.write_text(json.dumps({"sourceRoot": str(self.root), "archiveRoot": str(self.archive)}), encoding="utf-8")
        self.config_patch = patch.object(run_folder_guide, "PROJECT_CONFIG_PATH", self.local_config)
        self.config_patch.start()
        self.addCleanup(self.config_patch.stop)
        self.path = self.root / "20261130_125900_000001_T06batch_PGA0-7_IN1Vpp-4Vpp"
        self.path.mkdir()
        self.manifest = {"status": "planned", "thresholdEncoding": "code-times-8mv-v2", "jobs": [
            {"id": "job_001", "status": "planned", "firstCode": 1, "lastCode": 255,
             "settings": {"gainCode": 3, "vrhMode": 0, "amplitudeVpp": 1, "frequencyHz": 1000}},
            {"id": "job_002", "status": "skipped", "firstCode": 1, "lastCode": 255,
             "settings": {"gainCode": 7, "vrhMode": 2, "amplitudeVpp": 4, "frequencyHz": 250}}]}

    def test_batch_guide_uses_actual_plan_counts_and_settings(self):
        created = run_folder_guide.write_folder_guide(self.path, "stable_batch_id", self.manifest, "batch")
        text = created.read_text(encoding="utf-8")
        self.assertIn("共 2 个条件；已完成 0；已跳过 1；计划待测 1", text)
        self.assertIn("PGA码=3(标称1倍)", text)
        self.assertIn("输入设定=1 Vpp", text)
        self.assertIn("频率=1000 Hz", text)
        self.assertIn("0=内部参考(默认)；2=外部参考输入", text)
        self.assertIn("逻辑ID：stable_batch_id", text)
        self.assertIn("不是0到7倍", text)
        self.assertIn("不是外部实测触发电压", text)
        self.assertIn("首个计划条件示例（并非已采到的证明）", text)
        self.assertIn("第001组_条件摘要/", text)
        self.assertIn("78组计划就有78个组目录", text)
        self.assertIn("group.json", text)
        self.assertIn("是计划快照", text)
        self.assertIn("当前默认允许缺图", text)
        self.assertIn("写盘失败仍暂停", text)
        self.assertIn(str(self.archive / self.path.name / (self.path.name + ".tar.zst")), text)
        self.assertLessEqual(len(text.encode("utf-8")), 6144)
        self.assertEqual(list(self.path.iterdir()), [created])

    def test_existing_guide_is_never_overwritten(self):
        target = self.path / run_folder_guide.GUIDE_NAME
        target.write_bytes("用户已有说明".encode("utf-8"))
        before = target.stat().st_mtime_ns
        self.assertIsNone(run_folder_guide.write_folder_guide(self.path, "id", self.manifest, "batch"))
        self.assertEqual(target.read_text(encoding="utf-8"), "用户已有说明")
        self.assertEqual(before, target.stat().st_mtime_ns)

    def test_placeholder_guide_distinguishes_planned_group_from_run_and_measured_power(self):
        manifest = {"physicalLayout": "simple-groups-v2", "status": "skipped",
            "plannedAt": "2026-11-30T13:00:00+08:00", "settings": {},
            "batchContext": {"batchId": "batch", "jobId": "job_078"}}
        target = run_folder_guide.write_folder_guide(self.path, "job_078", manifest, "run")
        text = target.read_text(encoding="utf-8")
        self.assertIn("这是预建的计划组", text)
        self.assertIn("新建时状态：skipped", text)
        self.assertIn("不是芯片实测功耗", text)

    def test_condition_guide_uses_parent_archive_and_legacy_encoding(self):
        child = self.path / "conditions" / "PGA08_IN200mV_Threshold"
        child.mkdir(parents=True)
        manifest = {"status": "running", "settings": {"gainCode": 8, "vrhMode": 2,
                     "amplitudeVpp": .2, "frequencyHz": 250}, "firstCode": 1, "lastCode": 2,
                    "thresholdEncoding": "code-plus-one-times-8mv-v1",
                    "batchContext": {"batchId": "stable_batch", "jobId": "job_003"}}
        target = run_folder_guide.write_folder_guide(child, "child_id", manifest, "run")
        text = target.read_text(encoding="utf-8")
        self.assertIn("PGA码=8(标称1/4倍)", text)
        self.assertIn("标称 16–24 mV", text)
        self.assertIn("条件ID：job_003", text)
        self.assertIn(str(self.archive / self.path.name / (self.path.name + ".tar.zst")), text)
        self.assertNotIn(str(self.archive / child.name / (child.name + ".tar.zst")), text)
        self.assertLessEqual(target.stat().st_size, 6144)

    def test_unknown_threshold_encoding_is_not_guessed(self):
        manifest = {"firstCode": 1, "lastCode": 255, "settings": {}}
        target = run_folder_guide.write_folder_guide(self.path, "id", manifest, "run")
        self.assertIn("编码版本未明确，不能仅凭文件名推断电压", target.read_text(encoding="utf-8"))

    def test_nominal_pga_mapping_matches_all_sixteen_model_codes(self):
        from fractions import Fraction
        self.assertEqual(len(run_folder_guide.PGA_NOMINAL_GAINS), 16)
        for code, label in enumerate(run_folder_guide.PGA_NOMINAL_GAINS):
            self.assertAlmostEqual(float(Fraction(label)), PGA_GAINS[code])

    def test_missing_directory_is_not_created(self):
        missing = self.root / "not-created"
        with self.assertRaises(FileNotFoundError):
            run_folder_guide.write_folder_guide(missing, "id", {}, "manual")
        self.assertFalse(missing.exists())

    def test_missing_configuration_is_best_effort(self):
        self.local_config.unlink()
        target = run_folder_guide.write_folder_guide(self.path, "manual", {}, "manual")
        self.assertIn("未找到匹配的存储配置", target.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
