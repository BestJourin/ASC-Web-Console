import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from asc_test.storage import run_storage as storage


BATCH = "20261130_104406_381949_T06_batch"
RUN = "20261130_104407_381949_T06_CH1_baseline"


def batch_manifest():
    return {"id": BATCH, "testItem": "T06_batch", "gainCodes": list(range(8)),
            "vrhModes": [0, 2], "firstCode": 1, "lastCode": 255,
            "jobs": [{"settings": {"gainCode": gain, "vrhMode": 0,
                      "amplitudeVpp": amp, "frequencyHz": frequency}}
                     for gain, amp, frequency in ((7, 4, 25000), (0, 1, 1000))]}


def run_manifest(batch=True):
    value = {"testItem": "T06_CH1_baseline", "firstCode": 1, "lastCode": 255,
             "settings": {"gainCode": 7, "vrhMode": 0, "amplitudeVpp": 4, "frequencyHz": 25000}}
    if batch:
        value["batchContext"] = {"batchId": BATCH, "jobId": "job_001"}
    return value


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.root, self.archives = self.base / "source", self.base / "archives"

    def managed(self):
        return storage.configure_storage(self.root, self.archives)

    def test_unmanaged_root_retains_flat_paths_and_identity(self):
        path = storage.create_run_path(self.root, RUN, run_manifest(False))
        self.assertEqual(path, self.root / RUN)
        self.assertEqual(storage.logical_id(path), RUN)
        self.assertEqual(storage.resolve_id(self.root, RUN, "run"), path)
        self.assertFalse(storage.is_managed(self.root))
        self.assertFalse((self.root / storage.SIDECAR_NAME).exists())
        self.assertEqual(storage.request_archive(path), {"status": "not-managed", "requested": False})

    def test_grouped_campaign_uses_stable_ids(self):
        self.managed()
        batch = storage.create_batch_path(self.root, BATCH, batch_manifest())
        run = storage.create_run_path(self.root, RUN, run_manifest())
        self.assertEqual(run.parent, batch)
        self.assertEqual(storage.logical_id(batch), BATCH)
        self.assertEqual(storage.logical_id(run), RUN)
        self.assertEqual(storage.resolve_id(self.root, RUN, "run"), run)
        self.assertEqual(storage.campaign_path(run), batch)
        self.assertTrue((batch / 'README_文件说明.txt').is_file())
        self.assertTrue((run / 'README_文件说明.txt').is_file())
        guide = (run / 'README_文件说明.txt').read_text(encoding='utf-8')
        self.assertIn('标称4倍', guide)
        self.assertIn('实际阈值', guide)
        leaf = run / "CODE_01"
        leaf.mkdir()
        self.assertEqual(storage.campaign_path(leaf), batch)
        self.assertEqual(dict(storage.iter_runs(self.root, "batch")), {BATCH: batch})
        self.assertEqual(dict(storage.iter_runs(self.root, "run")), {RUN: run})
        self.assertLessEqual(len(batch.name), 65)
        self.assertLessEqual(len(run.name), 135)
        for token in ("第001组", "2026-11-30_10-44", "PGA7码4倍", "输入4Vpp", "25kHz", "阈值01-FF", "内部VRH"):
            self.assertIn(token, run.name)

    def test_archive_hook_receives_whole_campaign_and_propagates_errors(self):
        self.managed()
        batch = storage.create_batch_path(self.root, BATCH, batch_manifest())
        run = storage.create_run_path(self.root, RUN, run_manifest())
        archive = mock.Mock()
        archive.request_archive.return_value = {"status": "queued"}
        with mock.patch.object(storage.importlib, "import_module", return_value=archive):
            self.assertEqual(storage.request_archive(run), {"status": "queued"})
            archive.request_archive.assert_called_once_with(batch)
            archive.request_archive.side_effect = OSError("disk full")
            with self.assertRaisesRegex(OSError, "disk full"):
                storage.request_archive(run)

    def test_register_migration_preserves_json_bytes(self):
        self.managed()
        path = self.root / "imported"
        path.mkdir()
        raw = b'{ "testItem": "legacy", "settings": {} }\r\n'
        (path / "run.json").write_bytes(raw)
        storage.register_existing(self.root, RUN, path, "run")
        self.assertEqual((path / "run.json").read_bytes(), raw)
        self.assertEqual(storage.resolve_id(self.root, RUN), path)
        self.assertEqual(storage.logical_id(path), RUN)
        storage.register_existing(self.root, RUN, path, "run")
        other = self.root / "other"
        other.mkdir()
        with self.assertRaises(FileExistsError):
            storage.register_existing(self.root, RUN, other, "run")

    def test_manual_duplicate_identity_exclusive_and_timestamped(self):
        self.managed()
        metadata = {"testType": "latency", "savedTime": "2026-11-30T08:30:00+08:00",
                    "latencySettings": {"frequencyHz": 1000, "amplitudeVpp": 1,
                                        "thresholdMillivolts": 80}}
        path = storage.create_manual_path(self.root, "latency_1MHz_1Vpp_80mV_1", metadata)
        self.assertTrue(path.name.startswith("20261130_083000_000000_latency"))
        self.assertIn("TH80mV", path.name)
        self.assertEqual(storage.logical_id(path), "latency_1MHz_1Vpp_80mV_1")
        with self.assertRaises(FileExistsError):
            storage.create_manual_path(self.root, "latency_1MHz_1Vpp_80mV_1", metadata)

    def test_legacy_manual_discovery_excludes_analysis_and_t06(self):
        self.root.mkdir()
        for name in ("analysis", RUN, BATCH, "080mV_1"):
            (self.root / name).mkdir()
        (self.root / "080mV_1" / "080mV_1.json").write_text("{}")
        self.assertEqual(list(storage.iter_runs(self.root, "manual")), [("080mV_1", self.root / "080mV_1")])

    def test_invalid_ids_and_index_traversal_rejected(self):
        self.managed()
        for identity in ("..", "../outside", "C:escape", "foo/bar", "foo\\bar", "CON", "NUL.txt"):
            with self.subTest(identity=identity), self.assertRaises(ValueError):
                storage.resolve_id(self.root, identity)
        path = storage.create_run_path(self.root, RUN, run_manifest(False))
        index_file = self.root / storage.INDEX_NAME
        index = json.loads(index_file.read_text(encoding="utf-8"))
        index["entries"][RUN]["path"] = "../outside"
        index_file.write_text(json.dumps(index), encoding="utf-8")
        with self.assertRaises(ValueError):
            storage.resolve_id(self.root, RUN)
        self.assertTrue(path.is_dir())

    def test_kind_and_sidecar_identity_must_match(self):
        self.managed()
        path = storage.create_run_path(self.root, RUN, run_manifest(False))
        with self.assertRaises(ValueError):
            storage.resolve_id(self.root, RUN, "batch")
        sidecar = path / storage.SIDECAR_NAME
        value = json.loads(sidecar.read_text(encoding="utf-8"))
        value["logicalId"] = "different"
        sidecar.write_text(json.dumps(value), encoding="utf-8")
        with self.assertRaises(ValueError):
            storage.resolve_id(self.root, RUN)

    def test_missing_managed_config_cannot_fall_back_to_flat(self):
        self.managed()
        (self.root / storage.CONFIG_NAME).unlink()
        with self.assertRaises(OSError):
            storage.preflight_storage(self.root)
        with self.assertRaises(OSError):
            storage.create_run_path(self.root, RUN, run_manifest(False))
        self.assertFalse((self.root / RUN).exists())

    def test_volume_replacement_rejected(self):
        with mock.patch.object(storage, "_volume_serial", return_value="ORIGINAL"):
            self.managed()
        with mock.patch.object(storage, "_volume_serial", return_value="REPLACED"):
            with self.assertRaisesRegex(OSError, "identity changed"):
                storage.preflight_storage(self.root)

    def test_symlink_source_and_indexed_path_rejected(self):
        outside = self.base / "outside"
        outside.mkdir()
        linked = self.base / "linked"
        try:
            linked.symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("Creating symlinks is not permitted")
        with self.assertRaises(ValueError):
            storage.configure_storage(linked, self.archives)
        self.managed()
        (self.root / "escape").symlink_to(outside, target_is_directory=True)
        with self.assertRaises(ValueError):
            storage.register_existing(self.root, RUN, self.root / "escape", "run")

    def test_concurrent_creation_does_not_drop_index_entries(self):
        self.managed()
        identities = [f"20261130_1044{number:02d}_381949_T06_CH1_baseline" for number in range(12)]
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
            paths = list(executor.map(lambda identity: storage.create_run_path(
                self.root, identity, run_manifest(False)), identities))
        self.assertEqual(set(dict(storage.iter_runs(self.root, "run"))), set(identities))
        self.assertEqual(len(set(paths)), len(identities))

    def test_nested_sidecar_recovers_an_interrupted_index_update(self):
        self.managed()
        batch = storage.create_batch_path(self.root, BATCH, batch_manifest())
        path = storage.create_run_path(self.root, RUN, run_manifest())
        index_file = self.root / storage.INDEX_NAME
        index = json.loads(index_file.read_text(encoding="utf-8"))
        del index["entries"][RUN]
        index_file.write_text(json.dumps(index), encoding="utf-8")
        self.assertEqual(storage.resolve_id(self.root, RUN), path)
        self.assertIn(RUN, json.loads(index_file.read_text(encoding="utf-8"))["entries"])
        index_file.unlink()
        self.assertEqual(dict(storage.iter_runs(self.root)), {BATCH: batch, RUN: path})

    def test_marked_manual_container_recovers_child_and_archives_whole_wrapper(self):
        self.managed()
        container_id = RUN + "_collection"
        parent = self.root / "single_test_wrapper"
        child = parent / "group_001"
        child.mkdir(parents=True)
        original = b'{ "testItem": "T06_CH1_baseline", "status": "complete" }\r\n'
        (child / "run.json").write_bytes(original)
        storage.register_existing(self.root, container_id, parent, "manual")
        storage.register_existing(self.root, RUN, child, "run", container_id)
        record = storage._sidecar(parent)
        record.update(physicalLayout=storage.SIMPLE_LAYOUT, organizationalContainer=True)
        storage._atomic_json(parent / storage.SIDECAR_NAME, record)
        (self.root / storage.INDEX_NAME).unlink()
        self.assertEqual(dict(storage.iter_runs(self.root)), {container_id: parent, RUN: child})
        self.assertEqual(storage.resolve_id(self.root, RUN, "run"), child)
        self.assertEqual(storage.campaign_path(child), parent)
        self.assertEqual((child / "run.json").read_bytes(), original)
        archive = mock.Mock()
        archive.request_archive.return_value = {"state": "queued"}
        with mock.patch.object(storage.importlib, "import_module", return_value=archive):
            self.assertEqual(storage.request_archive(child), {"state": "queued"})
        archive.request_archive.assert_called_once_with(parent)

    def test_manual_container_discovery_requires_both_exact_markers_and_stays_one_level(self):
        self.managed()
        container_id = RUN + "_collection"
        parent = self.root / "single_test_wrapper"
        child = parent / "group_001"
        child.mkdir(parents=True)
        storage.register_existing(self.root, container_id, parent, "manual")
        storage.register_existing(self.root, RUN, child, "run", container_id)
        record = storage._sidecar(parent)
        for marker, layout in ((None, storage.SIMPLE_LAYOUT), (False, storage.SIMPLE_LAYOUT),
                               ("true", storage.SIMPLE_LAYOUT), (True, "legacy")):
            storage._atomic_json(parent / storage.SIDECAR_NAME,
                                 {**record, "physicalLayout": layout, "organizationalContainer": marker})
            discovered = {entry["logicalId"]: path for path, entry in storage._registered_folders(self.root)}
            with self.subTest(marker=marker, layout=layout):
                self.assertEqual(discovered, {container_id: parent})
        storage._atomic_json(parent / storage.SIDECAR_NAME,
                             {**record, "physicalLayout": storage.SIMPLE_LAYOUT, "organizationalContainer": True})
        code = child / "code_01_0008mV"
        code.mkdir()
        hidden_id = "hidden_code_leaf"
        storage._atomic_json(code / storage.SIDECAR_NAME,
                             {"layoutVersion": 1, "logicalId": hidden_id, "kind": "run", "campaignId": container_id})
        discovered = {entry["logicalId"]: path for path, entry in storage._registered_folders(self.root)}
        self.assertEqual(discovered, {container_id: parent, RUN: child})
        with self.assertRaises(ValueError):
            storage.resolve_id(self.root, hidden_id, "run")

    def test_manual_pga_name_includes_generator_readback(self):
        self.managed()
        metadata = {"testType": "pga", "pgaSettings": {"gainCode": 7},
                    "generator": {"selectedChannel": 1, "channels": [
                        {"channel": 1, "frequencyHz": 1000, "amplitudeVpp": 4}]}}
        path = storage.create_manual_path(self.root, "pga_CH1_G7_0p001MHz_4Vpp_1", metadata)
        for token in ("PGA7", "IN4Vpp", "F1kHz", "_id"):
            self.assertIn(token, path.name)

    def test_existing_freeform_manual_label_remains_supported(self):
        self.managed()
        identity = "阈值 80mV (0x0A)_1"
        path = storage.create_manual_path(self.root, identity, {"testType": "threshold"})
        self.assertEqual(storage.logical_id(path), identity)
        self.assertEqual(storage.resolve_id(self.root, identity), path)

    def test_crossprocess_creation_preserves_all_index_entries(self):
        self.managed()
        code = ("import sys; from asc_test.storage import run_storage as s; "
                "s.create_run_path(sys.argv[1], sys.argv[2], "
                "{'testItem':'T06_CH1_baseline','settings':{'gainCode':0}})")
        identities = [f"20261130_1159{number:02d}_123456_T06_CH1_baseline" for number in range(4)]
        processes = [subprocess.Popen([sys.executable, "-c", code, str(self.root), identity],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       cwd=Path(__file__).resolve().parents[1]) for identity in identities]
        for process in processes:
            output, errors = process.communicate(timeout=20)
            self.assertEqual(process.returncode, 0, (output, errors))
        self.assertEqual(set(dict(storage.iter_runs(self.root, "run"))), set(identities))

    def test_missing_index_does_not_permit_duplicate_identity(self):
        self.managed()
        path = storage.create_run_path(self.root, RUN, run_manifest(False))
        (self.root / storage.INDEX_NAME).unlink()
        modified = run_manifest(False)
        modified["settings"]["gainCode"] = 0
        with self.assertRaises(FileExistsError):
            storage.create_run_path(self.root, RUN, modified)
        self.assertEqual(storage.resolve_id(self.root, RUN), path)

    def test_live_configuration_cannot_repin_source_drive_or_archive_root(self):
        with mock.patch.object(storage, "_volume_serial", return_value="ORIGINAL"):
            self.managed()
        config_file = self.root / storage.CONFIG_NAME
        original = config_file.read_text(encoding="utf-8")
        for field, replacement in (("volumeSerialNumber", "REPLACED"),
                                   ("archiveRoot", str(self.base / "different-archives"))):
            config = json.loads(original)
            config[field] = replacement
            config_file.write_text(json.dumps(config), encoding="utf-8")
            with self.subTest(field=field), self.assertRaisesRegex(OSError, "configuration changed"):
                storage.is_managed(self.root)
            config_file.write_text(original, encoding="utf-8")
        self.assertTrue(storage.is_managed(self.root))

    def test_explicit_configure_can_change_archive_root_without_repinning_drive(self):
        self.managed()
        replacement = self.base / "replacement-archives"
        storage.configure_storage(self.root, replacement)
        self.assertEqual(json.loads((self.root / storage.CONFIG_NAME).read_text(encoding="utf-8"))["archiveRoot"], str(replacement))
        self.assertTrue(storage.is_managed(self.root))

    def test_local_maintenance_blocks_before_any_external_access(self):
        self.managed()
        local = self.base / "local-storage-config.json"
        config = json.loads((self.root / storage.CONFIG_NAME).read_text(encoding="utf-8"))
        config["maintenance"] = {"blocked": True, "reason": "USB fault", "since": "2026-11-30"}
        local.write_text(json.dumps(config), encoding="utf-8")
        nonexistent_run = self.root / "never-inspect-this-run"
        with mock.patch.object(storage, "PROJECT_CONFIG_PATH", local):
            with mock.patch.object(storage, "_safe", side_effect=AssertionError("source was accessed")):
                with self.assertRaisesRegex(OSError, "USB fault"):
                    storage.preflight_storage(self.root)
            calls = [lambda: storage.create_run_path(self.root, RUN, run_manifest(False)),
                     lambda: storage.create_batch_path(self.root, BATCH, batch_manifest()),
                     lambda: storage.create_manual_path(self.root, "080mV_1", {}),
                     lambda: storage.register_existing(self.root, RUN, nonexistent_run, "run"),
                     lambda: storage.request_archive(nonexistent_run),
                     lambda: storage.resolve_id(self.root, RUN),
                     lambda: list(storage.iter_runs(self.root)),
                     lambda: storage.is_managed(self.root),
                     lambda: storage.configure_storage(self.root, self.archives)]
            original_lstat = Path.lstat
            def guarded_lstat(path, *args, **kwargs):
                if path == self.root or self.root in path.parents:
                    raise AssertionError("source disk lstat reached")
                return original_lstat(path, *args, **kwargs)
            with mock.patch.object(Path, "lstat", guarded_lstat):
                for operation in calls:
                    with self.subTest(operation=operation), self.assertRaisesRegex(OSError, "USB fault"):
                        operation()
            config["maintenance"]["blocked"] = False
            local.write_text(json.dumps(config), encoding="utf-8")
            self.assertEqual(storage.preflight_storage(self.root), self.root)

    def test_authoritative_local_configuration_prevents_fresh_process_repin(self):
        self.managed()
        local = self.base / "local-storage-config.json"
        config = json.loads((self.root / storage.CONFIG_NAME).read_text(encoding="utf-8"))
        config["volumeSerialNumber"] = "DIFFERENT"
        local.write_text(json.dumps(config), encoding="utf-8")
        with mock.patch.object(storage, "PROJECT_CONFIG_PATH", local):
            with self.assertRaisesRegex(OSError, "authoritative local configuration"):
                storage.preflight_storage(self.root)

    def test_all_78_groups_precreated_including_12_skips_without_synthetic_runs(self):
        self.managed()
        manifest = batch_manifest()
        manifest["jobs"] = [{"id": f"job_{number:03d}", "settings": {
            "gainCode": number % 8, "vrhMode": 0, "frequencyHz": 1000, "amplitudeVpp": 1,
            "powerLevels": dict.fromkeys(("pwrCtl", "ampIn", "pga", "sampAmp", "comp"), 3)},
            "firstCode": 1, "lastCode": 255, "status": "skipped" if number > 66 else "planned",
            **({"skipReason": "输入超出有效范围"} if number > 66 else {})}
            for number in range(1, 79)]
        manifest["vrhModes"] = [0]
        batch = storage.create_batch_path(self.root, BATCH, manifest)
        groups = [path for path in batch.iterdir() if path.is_dir()]
        self.assertEqual(len(groups), 78)
        self.assertIn("78组_内部VRH", batch.name)
        self.assertFalse((batch / "conditions").exists())
        self.assertEqual(list(storage.iter_runs(self.root, "run")), [])
        index = json.loads((self.root / storage.INDEX_NAME).read_text(encoding="utf-8"))
        self.assertEqual(set(index["entries"]), {BATCH})
        skipped = 0
        for path in groups:
            slot = json.loads((path / storage.CONDITION_NAME).read_text(encoding="utf-8"))
            group = json.loads((path / storage.GROUP_NAME).read_text(encoding="utf-8"))
            self.assertNotIn("runName", slot)
            self.assertNotIn("runName", group)
            self.assertFalse((path / "run.json").exists())
            self.assertTrue((path / "README_文件说明.txt").is_file())
            self.assertLessEqual(len(path.name), 135)
            leaf = Path("E:/runs") / batch.name / path.name / "code_FF_2040mV" / "CH1.csv"
            self.assertLess(len(str(leaf)), 250)
            if group["status"] == "skipped":
                skipped += 1
                self.assertEqual(group["skipReason"], "输入超出有效范围")
        self.assertEqual(skipped, 12)

    def test_claim_rejects_wrong_job_settings_and_repeated_occupancy(self):
        self.managed()
        batch = storage.create_batch_path(self.root, BATCH, batch_manifest())
        for field, change in (("job", "job_999"), ("settings", 6), ("threshold", 128)):
            run = run_manifest()
            if field == "job":
                run["batchContext"]["jobId"] = change
            elif field == "settings":
                run["settings"]["gainCode"] = change
            else:
                run["lastCode"] = change
            with self.subTest(field=field), self.assertRaises(ValueError):
                storage.create_run_path(self.root, RUN, run)
        run = run_manifest()
        run["settings"].update(nominalGain=4, vrhModeName="internal-default")
        path = storage.create_run_path(self.root, RUN, run)
        with self.assertRaises(FileExistsError):
            storage.create_run_path(self.root, RUN.replace("104407", "104408"), run)
        self.assertEqual(path.parent, batch)

    def test_group_status_sync_separates_plan_and_actual_progress(self):
        self.managed()
        manifest = batch_manifest()
        batch = storage.create_batch_path(self.root, BATCH, manifest)
        run = {**run_manifest(), "startedAt": "2026-11-30T13:05:06+08:00", "status": "running", "captures": []}
        path = storage.create_run_path(self.root, RUN, run)
        run["captures"] = [{"code": 1}, {"code": 2}]
        storage.sync_run_group(path, run)
        storage.sync_batch_groups(batch, manifest)
        group_path = path / storage.GROUP_NAME
        group = json.loads(group_path.read_text(encoding="utf-8"))
        self.assertEqual(group["planStatus"], "planned")
        self.assertEqual(group["status"], "running")
        self.assertEqual(group["actualCompletedCaptures"], 2)
        self.assertEqual(group["actualStartedAt"], run["startedAt"])
        self.assertEqual(group["plannedAt"], "2026-11-30T10:44:06.381949+08:00")
        before = group_path.stat().st_mtime_ns
        storage.sync_batch_groups(batch, manifest)
        self.assertEqual(group_path.stat().st_mtime_ns, before)
        manifest["jobs"][0].update(status="complete", completedCaptures=2)
        storage.sync_batch_groups(batch, manifest)
        self.assertEqual(json.loads(group_path.read_text(encoding="utf-8"))["status"], "complete")
        manifest["jobs"][0]["settings"]["gainCode"] = 5
        with self.assertRaisesRegex(ValueError, "cannot change"):
            storage.sync_batch_groups(batch, manifest)

    def test_batch_name_collision_gets_suffix_without_overwrite(self):
        self.managed()
        first = storage.create_batch_path(self.root, BATCH, batch_manifest())
        other_id = BATCH.replace("381949", "481949")
        other = {**batch_manifest(), "id": other_id}
        second = storage.create_batch_path(self.root, other_id, other)
        self.assertNotEqual(first, second)
        self.assertTrue(second.name.endswith("_481949"))
        self.assertLessEqual(len(second.name), 65)

    def test_supply_and_all_module_power_values_are_readable(self):
        value = run_manifest(False)
        value["settings"]["powerLevels"] = {"pwrCtl": 0, "ampIn": 1, "pga": 2, "sampAmp": 3, "comp": 4}
        value["supplyAction"] = {"mode": "set-voltage", "voltageVolts": 5.5}
        name = storage.run_folder_name(RUN, value)
        self.assertIn("供电5.5V", name)
        self.assertIn("偏置全局25%-输入50%-放大75%-采样100%-比较125%", name)
        self.assertLessEqual(len(name), 135)

    def test_bias_action_names_do_not_claim_measured_power(self):
        value = run_manifest(False)
        value["settings"]["powerLevels"] = {"pwrCtl": 1, "ampIn": 3, "pga": 3, "sampAmp": 3, "comp": 3}
        value["powerAction"] = {"mode": "set-levels", "field": "pwrCtl", "percent": 50, "otherFieldsPercent": 100}
        self.assertIn("全局偏置50%_其余100%", storage.run_folder_name(RUN, value))
        value["powerAction"] = {"mode": "set-levels", "field": "all", "percent": 200}
        self.assertIn("五项偏置200%", storage.run_folder_name(RUN, value))
        self.assertNotIn("功耗", storage.run_folder_name(RUN, value))

    def test_old_batch_keeps_conditions_layout(self):
        self.managed()
        old = self.root / "old-batch-folder"
        old.mkdir()
        storage.register_existing(self.root, BATCH, old, "batch")
        child = storage.create_run_path(self.root, RUN, run_manifest())
        self.assertEqual(child.parent, old / "conditions")
        self.assertFalse((child / storage.CONDITION_NAME).exists())
        storage.sync_batch_groups(old, batch_manifest())
        storage.sync_run_group(child, run_manifest())

    def test_identity_recovery_does_not_scan_standalone_code_directories(self):
        self.managed()
        path = storage.create_run_path(self.root, RUN, run_manifest(False))
        code = path / "code_FF_2040mV"
        code.mkdir()
        index_file = self.root / storage.INDEX_NAME
        index_file.unlink()
        original = Path.iterdir
        def bounded_iterdir(candidate):
            if candidate == path or candidate == code:
                raise AssertionError("Recovery descended into standalone raw data")
            return original(candidate)
        with mock.patch.object(Path, "iterdir", bounded_iterdir):
            self.assertEqual(storage.resolve_id(self.root, RUN), path)


if __name__ == "__main__":
    unittest.main()
