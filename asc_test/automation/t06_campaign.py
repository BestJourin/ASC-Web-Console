"""Pure planning for the supply and power phases appended to a T06 batch.

This module never opens instrument connections. A supply target must be mapped
and explicitly confirmed before an executor may run the appended phases.
"""

import copy
import ipaddress
import math

from asc_test.automation.t06_pruning import PGA_GAINS, job_pruning, pruning_policy


POWER_SHIFTS = {"pwrCtl": 0, "ampIn": 3, "pga": 6, "sampAmp": 9, "comp": 12}
POWER_PERCENTAGES = (50, 100, 150, 200)
SUPPLY_VOLTAGES = (3.0, 5.0, 5.5)
SUPPLY_INPUTS = ((1.0, 10000.0), (4.0, 2500.0))
POWER_INPUT = (4.0, 2500.0)
SUPPLY_RAILS = ("board-input", "AVDD", "IOVDD")


def _bool(value, name):
    if type(value) is not bool:
        raise ValueError(f"{name} must be a boolean")
    return value


def _codes(value, maximum, name, allowed=None):
    if (not isinstance(value, list) or not value
            or any(type(code) is not int or not 0 <= code <= maximum for code in value)
            or len(set(value)) != len(value) or allowed is not None and any(code not in allowed for code in value)):
        raise ValueError(f"Invalid {name}")
    return list(value)


def _supply(value):
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {"ip", "port", "channel", "rail", "confirmed"}:
        raise ValueError("Supply mapping requires ip, port, channel, rail and confirmed")
    ip = str(ipaddress.ip_address(value["ip"]))
    if type(value["port"]) is not int or not 1 <= value["port"] <= 65535:
        raise ValueError("Invalid campaign supply port")
    if type(value["channel"]) is not int or value["channel"] not in (1, 2):
        raise ValueError("Campaign supply channel must be CH1 or CH2")
    if value["rail"] not in SUPPLY_RAILS:
        raise ValueError("Map the supply to board-input, AVDD or IOVDD; 3/5/5.5 V must not target core VDD")
    return {"ip": ip, "port": value["port"], "channel": value["channel"],
            "rail": value["rail"], "confirmed": _bool(value["confirmed"], "Supply confirmation")}


def campaign_config(value=None):
    """Normalize a saved plan, leaving unresolved supply wiring unexecutable.

    ``gainCodes`` / ``vrhModes`` select the fixed characterization condition(s)
    for the appended phases. The default is code 3 (1x), internal reference.
    ``powerStageSupplyVolts=None`` means restore and verify the initial supply
    voltage snapshot before the power scans, retaining its current limit.
    """
    defaults = {"version": 1, "enabled": True, "supplyScanEnabled": True,
                "powerSingleEnabled": True, "powerAllEnabled": True,
                "gainCodes": [3], "vrhModes": [0], "supply": None,
                "powerStageSupplyVolts": None}
    if value is not None:
        if not isinstance(value, dict):
            raise ValueError("Invalid T06 campaign configuration")
        accepted = set(defaults) | {"executionReady", "pendingReasons"}
        if set(value) - accepted:
            raise ValueError("Unknown T06 campaign configuration fields")
        defaults.update({key: item for key, item in value.items() if key in defaults})
    if type(defaults["version"]) is not int or defaults["version"] != 1:
        raise ValueError("Unsupported T06 campaign configuration version")
    for name in ("enabled", "supplyScanEnabled", "powerSingleEnabled", "powerAllEnabled"):
        _bool(defaults[name], name)
    defaults["gainCodes"] = _codes(defaults["gainCodes"], 15, "campaign PGA codes")
    defaults["vrhModes"] = _codes(defaults["vrhModes"], 3, "campaign VRH modes", allowed=(0, 2))
    defaults["supply"] = _supply(defaults["supply"])
    voltage = defaults["powerStageSupplyVolts"]
    if voltage is not None:
        if type(voltage) not in (int, float) or not math.isfinite(voltage) or voltage not in SUPPLY_VOLTAGES:
            raise ValueError("Power-stage voltage must be 3, 5 or 5.5 V, or null for the initial supply setting")
        defaults["powerStageSupplyVolts"] = float(voltage)
    active = defaults["enabled"] and any(defaults[name] for name in
        ("supplyScanEnabled", "powerSingleEnabled", "powerAllEnabled"))
    pending = []
    if active and (defaults["supply"] is None or not defaults["supply"]["confirmed"]):
        pending.append("supply-channel-and-rail-mapping-unconfirmed")
    defaults["executionReady"] = not pending
    defaults["pendingReasons"] = pending
    return defaults


def target_power_register(fixed_chip, levels):
    """Return only the planned word; preserve reserved PW_CTRL bit 15."""
    if (not isinstance(fixed_chip, dict) or type(fixed_chip.get("pwCtrl")) is not int
            or not 0 <= fixed_chip["pwCtrl"] <= 0xffff):
        raise ValueError("A PW_CTRL snapshot is required for campaign planning")
    if (not isinstance(levels, dict) or set(levels) != set(POWER_SHIFTS)
            or any(type(code) is not int or not 0 <= code <= 7 for code in levels.values())):
        raise ValueError("Five valid power level codes are required")
    return (fixed_chip["pwCtrl"] & 0x8000) | sum(levels[key] << shift for key, shift in POWER_SHIFTS.items())


def _fixed_power(fixed_chip):
    if (not isinstance(fixed_chip, dict) or type(fixed_chip.get("pwCtrl")) is not int
            or not 0 <= fixed_chip["pwCtrl"] <= 0xffff):
        raise ValueError("A PW_CTRL snapshot is required for campaign planning")
    return {key: (fixed_chip["pwCtrl"] >> shift) & 7 for key, shift in POWER_SHIFTS.items()}


def append_campaign_jobs(base_jobs, fixed_chip, config=None, pruning=None):
    """Append supply -> one-field power -> all-field power jobs to a copied plan.

    At the default one PGA / one VRH setting this appends 6 + 20 + 4 = 30 jobs.
    Supply jobs keep the original five power levels. Every single-field power
    job starts from a 100% baseline; all-field jobs explicitly set all five.
    Duplicate 100% conditions are retained to match the requested experiment.

    Appended jobs are diagnostic. A fixed 4.78 V swing estimate from the earlier
    waveform phase does not skip them. They still expose the configured nominal
    threshold ceiling and permit recorded empty-capture tail pruning.
    """
    if not isinstance(base_jobs, list):
        raise ValueError("Base T06 jobs must be a list")
    result = copy.deepcopy(base_jobs)
    config = campaign_config(config)
    if not config["enabled"]:
        return result
    original_power = _fixed_power(fixed_chip)
    baseline_power = dict.fromkeys(POWER_SHIFTS, 3)
    policy = pruning_policy(pruning) if pruning is not None else None

    def add(phase, amplitude, frequency, gain, vrh, levels, supply_action, power_action):
        index = len(result)
        settings = {"gainCode": gain, "vrhMode": vrh, "frequencyHz": frequency,
                    "amplitudeVpp": amplitude, "powerLevels": dict(levels)}
        job = {"id": f"job_{index + 1:03d}", "index": index, "phase": phase,
               "inputIndex": None, "settings": settings, "nominalGain": PGA_GAINS[gain],
               "firstCode": 1, "lastCode": 255, "status": "planned", "runName": None,
               "completedCaptures": 0, "supplyAction": copy.deepcopy(supply_action),
               "powerAction": copy.deepcopy(power_action),
               "executionReady": config["executionReady"], "pendingReasons": list(config["pendingReasons"]),
               "diagnosticCondition": True, "voltagePruningEnabled": False}
        if policy is not None:
            decision = job_pruning(settings, policy)
            decision.update(skipCondition=False, reason=None,
                            criterionKind="diagnostic-stage-voltage-pruning-disabled")
            job["pruningDecision"] = decision
            job["pruningPolicy"] = dict(policy)
        result.append(job)

    combinations = [(gain, vrh) for vrh in config["vrhModes"] for gain in config["gainCodes"]]
    supply_common = {"mapping": config["supply"], "currentLimitPolicy": "preserve-initial-snapshot",
                     "outputPolicy": "require-on-no-automatic-enable"}
    if config["supplyScanEnabled"]:
        for voltage in SUPPLY_VOLTAGES:
            for amplitude, frequency in SUPPLY_INPUTS:
                for gain, vrh in combinations:
                    add("supply", amplitude, frequency, gain, vrh, original_power,
                        {**supply_common, "mode": "set-voltage", "voltageVolts": voltage},
                        {"mode": "keep-fixed", "mask": 0, "targetRegister": fixed_chip["pwCtrl"]})
    power_voltage = config["powerStageSupplyVolts"]
    power_supply = {**supply_common,
                    "mode": "restore-initial-voltage" if power_voltage is None else "set-voltage",
                    "voltageVolts": power_voltage}
    if config["powerSingleEnabled"]:
        for field in POWER_SHIFTS:
            for percent in POWER_PERCENTAGES:
                levels = {**baseline_power, field: percent // 25 - 1}
                for gain, vrh in combinations:
                    add("power-single", *POWER_INPUT, gain, vrh, levels, power_supply,
                        {"mode": "set-levels", "field": field, "percent": percent,
                         "otherFieldsPercent": 100, "mask": 0x7fff,
                         "targetRegister": target_power_register(fixed_chip, levels)})
    if config["powerAllEnabled"]:
        for percent in POWER_PERCENTAGES:
            levels = dict.fromkeys(POWER_SHIFTS, percent // 25 - 1)
            for gain, vrh in combinations:
                add("power-all", *POWER_INPUT, gain, vrh, levels, power_supply,
                    {"mode": "set-levels", "field": "all", "percent": percent, "mask": 0x7fff,
                     "targetRegister": target_power_register(fixed_chip, levels)})
    return result
