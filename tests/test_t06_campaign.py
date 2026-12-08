import copy
import unittest

from asc_test.automation.t06_campaign import (POWER_SHIFTS, append_campaign_jobs, campaign_config,
                          target_power_register)
from asc_test.automation.t06_pruning import DEFAULT_PRUNING_POLICY


CHIP = {"ch1Ctrl": 0x010d, "glbCtrl0": 12, "glbCtrl1": 0, "pwCtrl": 0xa2d1}
MAPPING = {"ip": "192.168.110.12", "port": 5025, "channel": 1,
           "rail": "board-input", "confirmed": True}


class T06CampaignTests(unittest.TestCase):
    def test_defaults_create_a_plan_but_unconfirmed_wiring_cannot_execute(self):
        config = campaign_config()
        self.assertEqual((config["gainCodes"], config["vrhModes"]), ([3], [0]))
        self.assertFalse(config["executionReady"])
        jobs = append_campaign_jobs([], CHIP, config)
        self.assertEqual(len(jobs), 30)
        self.assertTrue(all(not job["executionReady"] for job in jobs))
        self.assertTrue(all(job["status"] == "planned" for job in jobs))
        self.assertEqual(campaign_config(config), config)

    def test_supply_six_jobs_have_exact_voltages_inputs_and_preserve_power(self):
        config = campaign_config({"supply": MAPPING})
        jobs = append_campaign_jobs([], CHIP, config)
        self.assertTrue(config["executionReady"])
        supply = jobs[:6]
        self.assertEqual([job["phase"] for job in supply], ["supply"] * 6)
        self.assertEqual([job["supplyAction"]["voltageVolts"] for job in supply], [3, 3, 5, 5, 5.5, 5.5])
        self.assertEqual([(job["settings"]["amplitudeVpp"], job["settings"]["frequencyHz"]) for job in supply],
                         [(1, 10000), (4, 2500)] * 3)
        for job in supply:
            self.assertEqual(job["powerAction"], {"mode": "keep-fixed", "mask": 0, "targetRegister": CHIP["pwCtrl"]})
            self.assertEqual(target_power_register(CHIP, job["settings"]["powerLevels"]), CHIP["pwCtrl"])

    def test_each_power_field_changes_independently_from_one_hundred_percent(self):
        jobs = append_campaign_jobs([], CHIP, {"supply": MAPPING})[6:26]
        self.assertEqual(len(jobs), 20)
        self.assertEqual({job["powerAction"]["field"] for job in jobs}, set(POWER_SHIFTS))
        for job in jobs:
            settings, action = job["settings"], job["powerAction"]
            self.assertEqual((settings["amplitudeVpp"], settings["frequencyHz"]), (4, 2500))
            self.assertEqual((settings["gainCode"], settings["vrhMode"]), (3, 0))
            self.assertEqual(settings["powerLevels"][action["field"]], action["percent"] // 25 - 1)
            self.assertTrue(all(code == 3 for key, code in settings["powerLevels"].items() if key != action["field"]))
            self.assertEqual(action["targetRegister"] & 0x8000, CHIP["pwCtrl"] & 0x8000)
            self.assertEqual(job["supplyAction"]["mode"], "restore-initial-voltage")

    def test_joint_power_four_jobs_set_all_five_levels_and_keep_duplicate_baselines(self):
        jobs = append_campaign_jobs([], CHIP, {"supply": MAPPING})
        joint = jobs[26:]
        self.assertEqual([job["powerAction"]["percent"] for job in joint], [50, 100, 150, 200])
        self.assertEqual([set(job["settings"]["powerLevels"].values()) for job in joint], [{1}, {3}, {5}, {7}])
        # The five single-field 100% conditions and joint 100% are separate records.
        self.assertEqual(sum(set(job["settings"]["powerLevels"].values()) == {3} for job in jobs[6:]), 6)

    def test_append_preserves_base_and_orders_all_new_jobs_after_it(self):
        base = [{"id": "job_001", "index": 0, "settings": {"gainCode": 0}, "status": "complete"}]
        before = copy.deepcopy(base)
        jobs = append_campaign_jobs(base, CHIP, {"supply": MAPPING})
        self.assertEqual(base, before)
        self.assertEqual(jobs[0], before[0])
        self.assertEqual(len(jobs), 31)
        self.assertEqual((jobs[1]["id"], jobs[1]["index"]), ("job_002", 1))
        self.assertEqual((jobs[-1]["id"], jobs[-1]["index"]), ("job_031", 30))

    def test_diagnostics_are_not_discarded_by_old_peak_voltage_estimate(self):
        jobs = append_campaign_jobs([], CHIP, {"supply": MAPPING, "gainCodes": [7]}, DEFAULT_PRUNING_POLICY)
        four_vpp = [job for job in jobs if job["settings"]["amplitudeVpp"] == 4]
        self.assertTrue(four_vpp)
        self.assertTrue(all(job["pruningDecision"]["peakVolts"] > 4.78 for job in four_vpp))
        self.assertTrue(all(job["pruningDecision"]["skipCondition"] is False for job in jobs))
        self.assertTrue(all(job["voltagePruningEnabled"] is False for job in jobs))
        self.assertTrue(all(job["firstCode"] == 1 and job["lastCode"] == 255 for job in jobs))

    def test_multiple_characterization_conditions_expand_without_altering_base_phase(self):
        jobs = append_campaign_jobs([], CHIP, {"supply": MAPPING, "gainCodes": [3, 13], "vrhModes": [0, 2]})
        self.assertEqual(len(jobs), 120)
        self.assertEqual(sum(job["phase"] == "supply" for job in jobs), 24)
        self.assertEqual(sum(job["phase"] == "power-single" for job in jobs), 80)
        self.assertEqual(sum(job["phase"] == "power-all" for job in jobs), 16)

    def test_unmapped_or_wrong_rail_does_not_become_executable(self):
        unconfirmed = campaign_config({"supply": {**MAPPING, "confirmed": False}})
        self.assertFalse(unconfirmed["executionReady"])
        for rail in ("VDD", "core", "", None):
            with self.subTest(rail=rail), self.assertRaises(ValueError):
                campaign_config({"supply": {**MAPPING, "rail": rail}})

    def test_invalid_configurations_and_power_fields_are_rejected(self):
        for value in ({"gainCodes": [True]}, {"gainCodes": [3, 3]}, {"vrhModes": [1]},
                      {"powerStageSupplyVolts": 1.6}, {"powerStageSupplyVolts": float('nan')},
                      {"enabled": 1}, {"unknown": True}, {"supply": {**MAPPING, "channel": 3}}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                campaign_config(value)
        with self.assertRaises(ValueError):
            target_power_register(CHIP, {"pga": 3})
        with self.assertRaises(ValueError):
            target_power_register({"pwCtrl": True}, dict.fromkeys(POWER_SHIFTS, 3))

    def test_disabled_phases_are_not_added_and_selected_power_voltage_is_recorded(self):
        self.assertEqual(append_campaign_jobs([], CHIP, {"enabled": False}), [])
        jobs = append_campaign_jobs([], CHIP, {"supply": MAPPING, "supplyScanEnabled": False,
                                               "powerSingleEnabled": False, "powerStageSupplyVolts": 5})
        self.assertEqual(len(jobs), 4)
        self.assertTrue(all(job["phase"] == "power-all" for job in jobs))
        self.assertTrue(all(job["supplyAction"]["voltageVolts"] == 5 for job in jobs))
        self.assertTrue(all(job["supplyAction"]["mode"] == "set-voltage" for job in jobs))
