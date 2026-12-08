import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from asc_test.automation.t06_batch import (BatchStore, check_fixed_chip, check_job_chip, plan_jobs, register_batch_child,
                       serve_t06_batch, validate_batch_child, PGA_COMPARISON_PROFILE)
from asc_test.automation.threshold_encoding import THRESHOLD_ENCODING
from asc_test.automation.t06_pruning import DEFAULT_PRUNING_POLICY, job_pruning, pruning_state, tail_pruning
from asc_test.automation.t06_campaign import campaign_config


CHIP = {"ch1Ctrl": 0x010d, "glbCtrl0": 0x040c, "glbCtrl1": 0, "pwCtrl": 0xb6db}
SCOPE = {"ip": "127.0.0.1", "port": 5025, "memoryDepth": 100000,
         "channels": [{"channel": n, "scaleVolts": .5 if n <= 2 else 1,
                       "offsetVolts": -2.7 if n <= 2 else -2.6} for n in range(1, 5)],
         "trigger": {"sourceChannel": 1, "slope": "rising", "levelVolts": None}}
GENERATOR = {"ip": "127.0.0.1", "port": 5555, "channel": 1, "load": "INF"}
CAMPAIGN = {"supply": {"ip": "127.0.0.1", "port": 5025, "channel": 2,
                       "rail": "board-input", "confirmed": True}}


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.store = BatchStore(self.root)

    def create(self, **overrides):
        state, result = self.store.command({"type": "create", "protocol": 1, "gainCodes": list(range(8)),
            "chip": dict(CHIP), "scope": SCOPE, "generator": GENERATOR, **overrides})
        self.assertEqual(state, "created")
        return result["batch"]

    def reserve(self, batch, job_id="job_001", chip=CHIP):
        return self.store.command({"type": "reserve-job", "protocol": 1, "batchId": batch["id"],
                                  "jobId": job_id, "chip": chip})[1]

    def child(self, batch, *, complete=False, include_files=False, status=None, capture_count=None, pulse_counts=None, job_index=0):
        job = batch["jobs"][job_index]
        run_name = "20261126_120000_123456_T06_CH1_baseline"
        path = self.root / run_name
        path.mkdir()
        captures = []
        if complete:
            end = job["lastCode"] if capture_count is None else job["firstCode"] + capture_count - 1
            for code in range(job["firstCode"], end + 1):
                folder = f"code_{code:02X}_{code * 8:04d}mV"
                entry = {"code": code, "thresholdMillivolts": code * 8, "folder": folder,
                         "window": {"cycles": 2, "pointsPerChannel": 2},
                         "assessmentFile": "assessment.json", "assessmentStatus": "insufficient"}
                if pulse_counts is not None:
                    entry["pulseCounts"] = dict(pulse_counts)
                captures.append(entry)
                if include_files:
                    target = path / folder
                    target.mkdir()
                    for channel in range(1, 5):
                        (target / f"CH{channel}.csv").write_text("time_s,voltage_V\n0,0\n1,1\n")
                    (target / "assessment.json").write_text('{"status":"insufficient"}')
                    (target / "capture.json").write_text(json.dumps({**entry, "thresholdEncoding": THRESHOLD_ENCODING,
                                                                     "scope": {"screenshotStatus": "missing"}}))
        settings = job["settings"]
        chip = {**CHIP, "ch1Ctrl": (CHIP["ch1Ctrl"] & ~0x003c) | (settings["gainCode"] << 2),
                "glbCtrl0": (CHIP["glbCtrl0"] & ~0x1800) | (settings["vrhMode"] << 11)}
        if job.get('phase') in ('power-single', 'power-all'):
            chip['pwCtrl'] = job['powerAction']['targetRegister']
        run = {"testItem": "T06_CH1_baseline", "status": status or ("complete" if complete else "aborted"),
               "batchContext": {"batchId": batch["id"], "jobId": job["id"]},
               "thresholdEncoding": THRESHOLD_ENCODING, "firstCode": job["firstCode"], "lastCode": job["lastCode"],
               "settings": settings, "initialChip": CHIP, "configuredChip": chip, "captures": captures}
        if batch.get("pruningPolicy") is not None:
            policy = batch["pruningPolicy"]
            skipped = tail_pruning(settings, captures, job["firstCode"], job["lastCode"], policy)
            run["pruningPolicy"] = policy
            run["pruning"] = {"policy": policy, **pruning_state(captures, policy),
                              "skippedRanges": [skipped] if skipped else []}
        (path / "run.json").write_text(json.dumps(run), encoding="utf-8")
        return path, run

    def test_cartesian_product_has_96_jobs_and_exact_six_inputs(self):
        batch = self.create()
        self.assertEqual(batch["totalJobs"], 96)
        self.assertEqual(batch["totalCaptures"], 6 * 8 * 2 * 255)
        self.assertEqual(batch["nextJobId"], "job_001")
        self.assertEqual({(j["settings"]["amplitudeVpp"], j["settings"]["frequencyHz"]) for j in batch["jobs"]},
                         {(1, 1000), (1, 10000), (1, 100000), (4, 250), (4, 2500), (4, 25000)})
        self.assertEqual([j["settings"]["vrhMode"] for j in batch["jobs"][:48]], [0] * 48)
        self.assertEqual([j["settings"]["vrhMode"] for j in batch["jobs"][48:]], [2] * 48)
        self.assertEqual(batch["powerPolicy"], "read-and-verify-no-write")
        self.assertEqual(batch["supplyPolicy"], "do-not-write")
        self.assertTrue((Path(batch["savedPath"]) / "batch.json").is_file())

    def test_pga_comparison_has_sixteen_fixed_one_volt_one_kilohertz_internal_conditions(self):
        batch = self.create(profile=PGA_COMPARISON_PROFILE, gainCodes=list(range(16)))
        self.assertEqual(batch["schemaVersion"], 4)
        self.assertEqual(batch["testItem"], "T06_PGA_compare")
        self.assertTrue(batch["id"].endswith("_T06_PGA_compare"))
        self.assertEqual(batch["totalJobs"], 16)
        self.assertEqual(batch["totalCaptures"], 16 * 255)
        self.assertEqual(batch["vrhModes"], [0])
        self.assertEqual(batch["pruningPolicy"], DEFAULT_PRUNING_POLICY)
        self.assertEqual(batch["powerPolicy"], "read-and-verify-no-write")
        self.assertEqual(batch["supplyPolicy"], "do-not-write")
        self.assertNotIn("campaign", batch)
        expected_power = {key: (CHIP["pwCtrl"] >> (index * 3)) & 7
                          for index, key in enumerate(("pwrCtl", "ampIn", "pga", "sampAmp", "comp"))}
        for code, job in enumerate(batch["jobs"]):
            self.assertEqual(job["settings"], {"gainCode": code, "vrhMode": 0, "amplitudeVpp": 1,
                                             "frequencyHz": 1000, "powerLevels": expected_power})
            self.assertEqual((job["firstCode"], job["lastCode"]), (1, 255))
            self.assertEqual(job["status"], "planned")
        _, loaded = self.store.load(batch["id"])
        self.assertEqual(loaded["jobs"], batch["jobs"])

    def test_pga_comparison_prunes_using_input_referred_threshold_and_preserves_equality(self):
        batch = self.create(profile=PGA_COMPARISON_PROFILE, gainCodes=list(range(16)))
        quarter = batch["jobs"][8]["pruningDecision"]
        # 64 mV / 0.25 = 256 mV < 1 V input: retain it. 256 mV / 0.25 = 1.024 V: prune it.
        self.assertEqual(quarter["thresholdLimitMillivolts"], 250)
        self.assertEqual(quarter["lastAllowedCode"], 31)
        self.assertLess(64, quarter["thresholdLimitMillivolts"])
        self.assertEqual(batch["jobs"][5]["pruningDecision"]["lastAllowedCode"], 250)
        self.assertFalse(any(job["pruningDecision"]["skipCondition"] for job in batch["jobs"]))

    def test_comparison_and_regular_latest_status_are_isolated(self):
        normal = self.create()
        compare = self.create(profile=PGA_COMPARISON_PROFILE, gainCodes=list(range(16)))
        self.assertEqual(self.store.command({"type": "status", "protocol": 1})[1]["batch"]["id"], normal["id"])
        self.assertEqual(self.store.command({"type": "status", "protocol": 1,
                                           "profile": PGA_COMPARISON_PROFILE})[1]["batch"]["id"], compare["id"])
        with self.assertRaisesRegex(ValueError, "manifest"):
            self.store.command({"type": "status", "protocol": 1,
                                "profile": PGA_COMPARISON_PROFILE, "batchId": normal["id"]})

    def test_comparison_rejects_partial_gains_references_campaign_and_custom_pruning(self):
        for changes in ({"gainCodes": list(range(8))}, {"gainCodes": list(reversed(range(16)))},
                        {"gainCodes": [False] + list(range(1, 16))}, {"baseVrhModes": [2]},
                        {"baseVrhModes": [0, 2]}, {"includeZero": True}, {"campaign": CAMPAIGN},
                        {"pruningPolicy": {**DEFAULT_PRUNING_POLICY, "thresholdFormula": "input-divided-by-gain"}}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.create(**{"profile": PGA_COMPARISON_PROFILE, "gainCodes": list(range(16)), **changes})

    def test_comparison_report_is_derived_and_does_not_change_queue_progress(self):
        batch = self.create(profile=PGA_COMPARISON_PROFILE, gainCodes=list(range(16)))
        before = (Path(batch["savedPath"]) / "batch.json").read_bytes()
        state, result = self.store.command({"type": "comparison-report", "protocol": 1,
                                          "profile": PGA_COMPARISON_PROFILE, "batchId": batch["id"]})
        self.assertEqual(state, "comparison-report")
        self.assertEqual(result["report"]["capturedThresholdCount"], 0)
        self.assertTrue(Path(result["report"]["reportPath"]).is_file())
        self.assertEqual((Path(batch["savedPath"]) / "batch.json").read_bytes(), before)
        regular = self.create()
        with self.assertRaisesRegex(ValueError, "PGA comparison"):
            self.store.command({"type": "comparison-report", "protocol": 1, "batchId": regular["id"]})

    def test_comparison_fixed_metadata_and_power_actions_cannot_be_tampered(self):
        batch = self.create(profile=PGA_COMPARISON_PROFILE, gainCodes=list(range(16)))
        path, manifest = self.store.load(batch["id"])
        for field, value in (("inputs", [{"amplitudeVpp": 4, "frequencyHz": 1000}]),
                             ("profile", "other"), ("vrhModes", [2]), ("campaign", CAMPAIGN)):
            changed = json.loads(json.dumps(manifest))
            changed[field] = value
            self.store.save(path, changed)
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.store.load(batch["id"])
        changed = json.loads(json.dumps(manifest))
        changed["jobs"][0]["phase"] = "power-single"
        self.store.save(path, changed)
        with self.assertRaisesRegex(ValueError, "phase actions"):
            self.store.load(batch["id"])

    def test_comparison_uses_existing_reservation_child_recovery_and_pruned_completion(self):
        batch = self.create(profile=PGA_COMPARISON_PROFILE, gainCodes=list(range(16)))
        reservation = self.reserve(batch)
        plan = validate_batch_child(self.root, reservation["batchContext"], CHIP,
                                    batch["jobs"][0]["settings"], 1, 255)
        self.assertEqual(plan["batch"]["profile"], PGA_COMPARISON_PROFILE)
        child, _ = self.child(batch, complete=True, include_files=True, capture_count=62)
        # Discover a child left by a disconnected browser without an explicit link.
        status = self.store.command({"type": "status", "protocol": 1,
                                     "profile": PGA_COMPARISON_PROFILE})[1]["batch"]
        self.assertEqual(status["jobs"][0]["runName"], child.name)
        self.assertEqual(status["jobs"][0]["status"], "complete")
        self.assertEqual(status["completedCaptures"], 62)
        self.assertEqual(status["nextJobId"], "job_002")

    def test_campaign_appends_the_30_supply_and_power_conditions_after_internal_48(self):
        batch = self.create(campaign=CAMPAIGN, baseVrhModes=[0], pruningPolicy=DEFAULT_PRUNING_POLICY)
        self.assertEqual(batch['schemaVersion'], 3)
        self.assertEqual(batch['totalJobs'], 78)
        self.assertEqual(batch['vrhModes'], [0])
        self.assertEqual(batch['baseVrhModes'], [0])
        self.assertEqual(batch['campaign'], campaign_config(CAMPAIGN))
        self.assertEqual(batch['powerPolicy'], 'phase-controlled')
        self.assertEqual(batch['supplyPolicy'], 'voltage-scan-preserve-current')
        base, supply, single, together = batch['jobs'][:48], batch['jobs'][48:54], batch['jobs'][54:74], batch['jobs'][74:]
        self.assertTrue(all(job['settings']['vrhMode'] == 0 for job in base))
        self.assertEqual([job['phase'] for job in supply], ['supply'] * 6)
        self.assertEqual([job['supplyAction']['voltageVolts'] for job in supply], [3, 3, 5, 5, 5.5, 5.5])
        self.assertEqual({(j['settings']['amplitudeVpp'], j['settings']['frequencyHz']) for j in supply}, {(1, 10000), (4, 2500)})
        self.assertEqual([job['phase'] for job in single], ['power-single'] * 20)
        self.assertEqual([job['powerAction']['percent'] for job in single[:4]], [50, 100, 150, 200])
        self.assertEqual([job['phase'] for job in together], ['power-all'] * 4)
        self.assertTrue(all(job['settings']['gainCode'] == 3 and job['settings']['vrhMode'] == 0 for job in batch['jobs'][48:]))
        self.assertTrue(all(job['settings']['amplitudeVpp'] == 4 and job['settings']['frequencyHz'] == 2500 for job in batch['jobs'][54:]))
        self.assertTrue(all(job['supplyAction']['mode'] == 'restore-initial-voltage' for job in batch['jobs'][54:]))
        self.assertTrue(all(job['status'] == 'planned' for job in batch['jobs'][48:]))
        _, loaded = self.store.load(batch['id'])
        self.assertEqual(len(loaded['jobs']), 78)

    def test_campaign_power_changes_are_authorized_only_in_the_power_phases(self):
        batch = self.create(campaign=CAMPAIGN)
        base, supply, single, all_fields = batch['jobs'][0], batch['jobs'][48], batch['jobs'][54], batch['jobs'][74]
        changed = {**CHIP, 'pwCtrl': CHIP['pwCtrl'] ^ 1}
        for job in (base, supply):
            with self.subTest(phase=job.get('phase')), self.assertRaisesRegex(ValueError, 'pwCtrl'):
                check_job_chip(CHIP, changed, job)
        self.assertEqual(check_job_chip(CHIP, changed, single), changed)
        target = single['powerAction']['targetRegister']
        self.assertEqual(target & 0x8000, CHIP['pwCtrl'] & 0x8000)
        self.assertEqual(check_job_chip(CHIP, {**CHIP, 'pwCtrl': target}, single, configured=True)['pwCtrl'], target)
        with self.assertRaisesRegex(ValueError, 'condition target'):
            check_job_chip(CHIP, changed, single, configured=True)
        with self.assertRaisesRegex(ValueError, 'reserved bit'):
            check_job_chip(CHIP, {**CHIP, 'pwCtrl': target ^ 0x8000}, all_fields)
        with self.assertRaisesRegex(ValueError, 'glbCtrl1'):
            check_job_chip(CHIP, {**CHIP, 'glbCtrl1': 1}, single)

    def test_campaign_phase_actions_and_supply_mapping_cannot_be_tampered(self):
        batch = self.create(campaign=CAMPAIGN)
        path, manifest = self.store.load(batch['id'])
        manifest['jobs'][48]['supplyAction']['voltageVolts'] = 1.6
        self.store.save(path, manifest)
        with self.assertRaisesRegex(ValueError, 'phase actions changed'):
            self.store.load(batch['id'])

    def test_campaign_supply_snapshot_requires_selected_output_on_and_is_not_overwritten(self):
        batch = self.create(campaign=CAMPAIGN)
        snapshot = {'identity': 'SIGLENT,SPD3303X,SIM,1', 'settings': {'channel': 2, 'voltage': 5, 'current': .2, 'output': True}, 'mismatches': []}
        summary = self.store.bind_supply_snapshot(batch['id'], snapshot)
        self.assertEqual(summary['initialSupply'], snapshot)
        changed = {**snapshot, 'settings': {**snapshot['settings'], 'voltage': 3}}
        second = self.store.bind_supply_snapshot(batch['id'], changed)
        self.assertEqual(second['initialSupply'], snapshot)
        for fields in ({'channel': 1}, {'output': False}, {'voltage': 12}, {'current': float('nan')}):
            with self.subTest(fields=fields), self.assertRaisesRegex(ValueError, 'must be on'):
                self.store.bind_supply_snapshot(batch['id'], {**snapshot, 'settings': {**snapshot['settings'], **fields}})

    def test_campaign_reserve_power_phase_accepts_prior_power_setting_and_rejects_unrelated_drift(self):
        batch = self.create(campaign=CAMPAIGN)
        path, manifest = self.store.load(batch['id'])
        for job in manifest['jobs'][:54]:
            job['status'] = 'complete'
        manifest['cooldown'] = {'afterCompletedJobs': 50, 'state': 'complete',
                                'startedAtUnixSeconds': 1000, 'readyAtUnixSeconds': 1120}
        self.store.save(path, manifest)
        actual = {**CHIP, 'pwCtrl': 0xffff}
        reserved = self.reserve(batch, 'job_055', actual)
        self.assertEqual(reserved['job']['phase'], 'power-single')
        context = reserved['batchContext']
        validated = validate_batch_child(self.root, context, actual, reserved['job']['settings'], 1, 255)
        self.assertEqual(validated['job']['powerAction']['percent'], 50)
        with self.assertRaisesRegex(ValueError, 'glbCtrl0'):
            self.reserve(batch, 'job_055', {**actual, 'glbCtrl0': CHIP['glbCtrl0'] ^ 0x0200})

    def test_campaign_unconfirmed_mapping_can_be_planned_but_not_reserved_for_supply(self):
        batch = self.create(campaign={})
        self.assertFalse(batch['campaign']['executionReady'])
        path, manifest = self.store.load(batch['id'])
        for job in manifest['jobs'][:48]:
            job['status'] = 'complete'
        manifest['cooldown'] = {'afterCompletedJobs': 45, 'state': 'complete',
                                'startedAtUnixSeconds': 1000, 'readyAtUnixSeconds': 1120}
        self.store.save(path, manifest)
        with self.assertRaisesRegex(ValueError, 'mapping must be confirmed'):
            self.reserve(batch, 'job_049')

    def test_campaign_power_child_verifies_target_without_requiring_initial_power_to_match(self):
        batch = self.create(campaign=CAMPAIGN)
        path, run = self.child(batch, job_index=54)
        _, verified = self.store.check_child(batch, batch['jobs'][54], path.name)
        self.assertNotEqual(verified['configuredChip']['pwCtrl'], CHIP['pwCtrl'])
        run['initialChip'] = {**CHIP, 'pwCtrl': 0xffff}
        (path / 'run.json').write_text(json.dumps(run))
        self.store.check_child(batch, batch['jobs'][54], path.name)
        run['configuredChip']['pwCtrl'] ^= 1
        (path / 'run.json').write_text(json.dumps(run))
        with self.assertRaisesRegex(ValueError, 'condition target'):
            self.store.check_child(batch, batch['jobs'][54], path.name)

    def test_eight_arbitrary_distinct_codes_are_preserved_and_new_batches_exclude_zero(self):
        gains = [0, 1, 2, 13, 4, 15, 6, 7]
        batch = self.create(gainCodes=gains)
        self.assertEqual([j["settings"]["gainCode"] for j in batch["jobs"][:8]], gains)
        self.assertEqual(batch["totalCaptures"], 24480)
        self.assertEqual(batch["firstCode"], 1)
        self.assertEqual(batch["zeroCodeKind"], "excluded")
        self.assertEqual(batch["schemaVersion"], 2)
        with self.assertRaisesRegex(ValueError, "0x00 is excluded"):
            self.create(gainCodes=gains, includeZero=True)

    def test_legacy_zero_batch_keeps_saved_plan_without_relabeling(self):
        batch = self.create()
        path, manifest = self.store.load(batch["id"])
        manifest.update(schemaVersion=1, includeZero=True, zeroCodeKind="special-unconfirmed", firstCode=0,
                        jobs=plan_jobs(manifest["gainCodes"], CHIP, True))
        self.store.save(path, manifest)
        _, loaded = self.store.load(batch["id"])
        self.assertEqual(loaded["firstCode"], 0)
        self.assertEqual(loaded["jobs"][0]["firstCode"], 0)
        self.assertEqual(self.store.summary(path, loaded)["totalCaptures"], 24576)

    def test_pruning_skips_entire_conditions_and_updates_order_and_disk_estimate(self):
        batch = self.create(pruningPolicy=DEFAULT_PRUNING_POLICY)
        self.assertEqual(batch["skippedJobs"], 24)
        self.assertEqual(batch["resolvedJobs"], 24)
        self.assertEqual(batch["completedJobs"], 0)
        self.assertEqual(batch["skippedCaptures"], 24 * 255)
        self.assertLess(batch["plannedCaptures"], batch["totalCaptures"])
        skipped = next(job for job in batch["jobs"] if job["status"] == "skipped")
        self.assertGreater(skipped["skipDecision"]["peakVolts"], 4.78)
        self.assertIsNone(skipped["runName"])
        path, loaded = self.store.load(batch["id"])
        loaded["jobs"][0]["status"] = "skipped"
        self.store.save(path, loaded)
        with self.assertRaisesRegex(ValueError, "without pruning evidence"):
            self.store.load(batch["id"])

    def test_user_formula_policy_is_recorded_without_silently_changing_formulas(self):
        policy = {**DEFAULT_PRUNING_POLICY, "voltageFormula": "user-common-mode-times-gain",
                  "thresholdFormula": "input-divided-by-gain"}
        batch = self.create(pruningPolicy=policy)
        self.assertEqual(batch["pruningPolicy"], policy)
        first = batch["jobs"][0]
        self.assertEqual(first["pruningDecision"], job_pruning(first["settings"], policy))
        self.assertEqual(first["pruningDecision"]["thresholdLimitMillivolts"], 2000)
        self.assertTrue(any(job["status"] == "skipped" for job in batch["jobs"]))

    def test_five_empty_capture_tail_is_validated_without_inventing_missing_files(self):
        batch = self.create(pruningPolicy=DEFAULT_PRUNING_POLICY)
        self.reserve(batch)
        path, run = self.child(batch, complete=True, include_files=True, capture_count=5,
                               pulse_counts={"valid": True, "up": 0, "down": 0, "eventThresholdVolts": 2.5})
        self.store.command({"type": "link-job", "protocol": 1, "batchId": batch["id"],
                            "jobId": "job_001", "runName": path.name})
        _, result = self.store.command({"type": "finish-job", "protocol": 1,
            "batchId": batch["id"], "jobId": "job_001"})
        self.assertEqual(result["batch"]["jobs"][0]["status"], "complete")
        self.assertEqual(result["batch"]["completedCaptures"], 5)
        self.assertEqual(result["batch"]["jobs"][0]["skippedCaptures"], 250)
        self.assertEqual(len(list(path.glob("code_*"))), 5)
        self.assertEqual(run["pruning"]["skippedRanges"][0]["firstCode"], 6)
        self.assertEqual(result["batch"]["nextJobId"], "job_002")

    def test_pruned_completion_cannot_hide_unjustified_or_missing_raw_data(self):
        batch = self.create(pruningPolicy=DEFAULT_PRUNING_POLICY)
        self.reserve(batch)
        path, run = self.child(batch, complete=True, include_files=True, capture_count=4,
                               pulse_counts={"valid": True, "up": 0, "down": 0})
        run["pruning"]["skippedRanges"] = [{"firstCode": 5, "lastCode": 255,
                                            "reason": "five-consecutive-empty-captures"}]
        (path / "run.json").write_text(json.dumps(run))
        with self.assertRaisesRegex(ValueError, "not justified"):
            self.store.command({"type": "link-job", "protocol": 1, "batchId": batch["id"],
                                "jobId": "job_001", "runName": path.name})

    def test_no_pulse_evidence_must_match_each_committed_capture_record(self):
        batch = self.create(pruningPolicy=DEFAULT_PRUNING_POLICY)
        self.reserve(batch)
        path, run = self.child(batch, complete=True, include_files=True, capture_count=5,
                               pulse_counts={"valid": True, "up": 0, "down": 0})
        capture_path = path / run["captures"][0]["folder"] / "capture.json"
        committed = json.loads(capture_path.read_text())
        committed["pulseCounts"]["up"] = 1
        capture_path.write_text(json.dumps(committed))
        with self.assertRaisesRegex(ValueError, "evidence differs"):
            self.store.command({"type": "link-job", "protocol": 1, "batchId": batch["id"],
                                "jobId": "job_001", "runName": path.name})

    def test_invalid_gains_or_boolean_zero_option_do_not_create_folder(self):
        for options in ({"gainCodes": []}, {"gainCodes": [0] * 8}, {"gainCodes": list(range(7))},
                        {"gainCodes": [True, 1, 2, 3, 4, 5, 6, 7]}, {"includeZero": 1}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.create(**options)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_fixed_power_and_unrelated_bits_cannot_drift_but_scan_fields_can(self):
        actual = {**CHIP, "ch1Ctrl": (CHIP["ch1Ctrl"] & 0xc3) | 0xab3c,
                  "glbCtrl0": CHIP["glbCtrl0"] | 0x1000}
        self.assertEqual(check_fixed_chip(CHIP, actual), actual)
        for field, bit in (("pwCtrl", 1), ("pwCtrl", 0x8000), ("glbCtrl0", 0x0200),
                           ("glbCtrl1", 0x0001), ("ch1Ctrl", 0x0040)):
            with self.subTest(field=field, bit=bit), self.assertRaises(ValueError):
                check_fixed_chip(CHIP, {**actual, field: actual[field] ^ bit})

    def test_reservation_requires_saved_order_and_validates_fixed_power(self):
        batch = self.create()
        with self.assertRaisesRegex(ValueError, "saved order"):
            self.reserve(batch, "job_002")
        with self.assertRaisesRegex(ValueError, "pwCtrl"):
            self.reserve(batch, chip={**CHIP, "pwCtrl": CHIP["pwCtrl"] ^ 1})
        reserved = self.reserve(batch)
        self.assertEqual(reserved["batch"]["status"], "running")
        self.assertEqual(reserved["batchContext"], {"batchId": batch["id"], "jobId": "job_001"})
        settings = reserved["job"]["settings"]
        result = validate_batch_child(self.root, reserved["batchContext"], CHIP, settings, 1, 255)
        self.assertEqual(result["job"]["id"], "job_001")
        with self.assertRaisesRegex(ValueError, "settings"):
            validate_batch_child(self.root, reserved["batchContext"], CHIP, {**settings, "gainCode": 15}, 1, 255)

    def test_external_reference_reservation_records_declared_voltage_and_requires_confirmation(self):
        batch = self.create()
        path, manifest = self.store.load(batch["id"])
        for job in manifest["jobs"][:48]:
            job["status"] = "complete"
        manifest['cooldown'] = {'afterCompletedJobs': 45, 'state': 'complete',
                                'startedAtUnixSeconds': 1000, 'readyAtUnixSeconds': 1120}
        self.store.save(path, manifest)
        command = {"type": "reserve-job", "protocol": 1, "batchId": batch["id"],
                   "jobId": "job_049", "chip": CHIP}
        with self.assertRaisesRegex(ValueError, "External VRH"):
            self.store.command(command)
        for voltage in (None, 0, float('nan'), True):
            with self.subTest(voltage=voltage), self.assertRaises(ValueError):
                self.store.command({**command, "referenceAcknowledged": True,
                                    "externalReferenceVolts": voltage})
        _, result = self.store.command({**command, "referenceAcknowledged": True, "externalReferenceVolts": 2.048})
        confirmation = result["job"]["referenceConfirmation"]
        self.assertEqual(confirmation["declaredExternalReferenceVolts"], 2.048)
        self.assertEqual(confirmation["voltageSource"], "operator-declared-not-measured")

    def test_server_registers_child_and_resume_discovers_its_aborted_progress(self):
        batch = self.create()
        reserved = self.reserve(batch)
        path, _ = self.child(batch)
        linked = register_batch_child(self.root, reserved["batchContext"], path.name)
        self.assertEqual(linked["batch"]["jobs"][0]["runName"], path.name)
        state, result = self.store.command({"type": "status", "protocol": 1})
        self.assertEqual(state, "status")
        self.assertEqual(result["batch"]["jobs"][0]["status"], "failed")
        self.assertEqual(result["batch"]["nextJobId"], "job_001")

    def test_disconnect_before_browser_link_recovers_child_from_context(self):
        batch = self.create()
        self.reserve(batch)
        path, _ = self.child(batch)
        _, result = self.store.command({"type": "status", "protocol": 1, "batchId": batch["id"]})
        self.assertEqual(result["batch"]["jobs"][0]["runName"], path.name)

    def test_fake_complete_run_without_raw_files_does_not_advance_job(self):
        batch = self.create()
        self.reserve(batch)
        path, _ = self.child(batch, complete=True)
        with self.assertRaisesRegex(ValueError, "capture"):
            self.store.command({"type": "link-job", "protocol": 1, "batchId": batch["id"],
                                "jobId": "job_001", "runName": path.name})
        _, manifest = self.store.load(batch["id"])
        self.assertNotEqual(manifest["jobs"][0]["status"], "complete")

    def test_complete_child_requires_all_255_raw_capture_records_and_advances(self):
        batch = self.create()
        self.reserve(batch)
        path, _ = self.child(batch, complete=True, include_files=True)
        self.store.command({"type": "link-job", "protocol": 1, "batchId": batch["id"],
                            "jobId": "job_001", "runName": path.name})
        state, result = self.store.command({"type": "finish-job", "protocol": 1,
                                           "batchId": batch["id"], "jobId": "job_001"})
        self.assertEqual(state, "job-finished")
        self.assertEqual(result["batch"]["completedJobs"], 1)
        self.assertEqual(result["batch"]["completedCaptures"], 255)
        self.assertEqual(result["batch"]["nextJobId"], "job_002")

    def test_paths_and_tampered_plan_are_rejected(self):
        batch = self.create()
        for name in ("../escape", "D:\\escape", "20261126_120000_123456_T06_batch/../x"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.store.load(name)
        path = Path(batch["savedPath"]) / "batch.json"
        data = json.loads(path.read_text())
        data["jobs"][0]["settings"]["amplitudeVpp"] = 9
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "settings changed"):
            self.store.load(batch["id"])

    def test_websocket_prepare_runtime_error_is_reported_and_keeps_endpoint_usable(self):
        batch = self.create(campaign=CAMPAIGN, baseVrhModes=[0])
        prepare = {"type": "prepare-job", "protocol": 1, "batchId": batch["id"], "jobId": "job_001"}
        status = {"type": "status", "protocol": 1, "batchId": batch["id"]}

        class Client:
            def __init__(self):
                self.connection = self
                self.frames = iter([(1, json.dumps(prepare).encode()), (1, json.dumps(status).encode()), (8, b"")])
                self.messages = []
                self.closed = False

            def settimeout(self, _seconds):
                pass

            def read_frame(self):
                return next(self.frames)

            def send_json(self, message):
                self.messages.append(message)

            def close(self):
                self.closed = True

        def fail_prepare(_store, _command):
            raise RuntimeError("Supply or generator is busy")

        client = Client()
        serve_t06_batch(client, SimpleNamespace(runs_directory=self.root), prepare_job=fail_prepare)
        self.assertEqual([message["state"] for message in client.messages], ["error", "status"])
        self.assertEqual(client.messages[0]["message"], "Supply or generator is busy")
        self.assertTrue(client.closed)

    def test_reservation_clears_stale_current_error_but_preserves_interruption_history(self):
        batch = self.create()
        self.reserve(batch)
        self.store.command({"type": "abort", "protocol": 1, "batchId": batch["id"],
                            "message": "Old probe mismatch"})
        _, result = self.store.command({"type": "reserve-job", "protocol": 1, "batchId": batch["id"],
                                       "jobId": "job_001", "chip": CHIP})
        resumed = result["batch"]
        self.assertEqual(resumed["status"], "running")
        self.assertNotIn("message", resumed)
        self.assertEqual(resumed["jobs"][0]["lastInterruption"]["message"], "Old probe mismatch")
        self.assertTrue(any(event.get("message") == "Old probe mismatch" for event in resumed["events"]))

    def test_websocket_endpoint_handles_create_status_abort_without_instruments(self):
        create = {"type": "create", "protocol": 1, "gainCodes": list(range(8)),
                  "chip": CHIP, "scope": SCOPE, "generator": GENERATOR}

        class Client:
            def __init__(self):
                self.frames = iter([(9, b"ping"), (1, json.dumps(create).encode()),
                                    (1, b'{"type":"status","protocol":1}'),
                                    (1, b'{"type":"abort","protocol":1}'), (8, b"")])
                self.messages = []
                self.connection = self
                self.pong = None
                self.closed = False

            def settimeout(self, _seconds):
                pass

            def read_frame(self):
                return next(self.frames)

            def send_frame(self, opcode, payload):
                self.pong = opcode, payload

            def send_json(self, message):
                self.messages.append(message)

            def close(self):
                self.closed = True

        client = Client()
        serve_t06_batch(client, SimpleNamespace(runs_directory=self.root))
        self.assertEqual([message["state"] for message in client.messages], ["created", "status", "aborted"])
        self.assertEqual(client.pong, (10, b"ping"))
        self.assertTrue(client.closed)


if __name__ == "__main__":
    unittest.main()
