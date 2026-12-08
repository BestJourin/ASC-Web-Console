"""Explicit, recorded T06 batch pruning; never manufacture missing captures."""

import math


PGA_GAINS = (0.5, 2 / 3, 0.8, 1, 4 / 3, 2, 8 / 3, 4, 0.25, 1 / 3, 0.4, 0.5, 2 / 3, 1, 4 / 3, 2)
DEFAULT_PRUNING_POLICY = {
    "version": 1, "voltageFormula": "biased-differential", "thresholdFormula": "input-times-gain",
    "peakLimitVolts": 4.78, "commonModeVolts": 2.7, "emptyCaptureLimit": 5,
}


def pruning_policy(value=None):
    policy = dict(DEFAULT_PRUNING_POLICY) if value is None else dict(value) if isinstance(value, dict) else None
    if policy is None or set(policy) != set(DEFAULT_PRUNING_POLICY):
        raise ValueError("Invalid T06 pruning policy")
    if (type(policy["version"]) is not int or policy["version"] != 1
            or policy["voltageFormula"] not in ("biased-differential", "user-common-mode-times-gain")
            or policy["thresholdFormula"] not in ("input-times-gain", "input-divided-by-gain")
            or type(policy["peakLimitVolts"]) not in (int, float) or policy["peakLimitVolts"] != 4.78
            or type(policy["commonModeVolts"]) not in (int, float) or policy["commonModeVolts"] != 2.7
            or type(policy["emptyCaptureLimit"]) is not int or policy["emptyCaptureLimit"] != 5):
        raise ValueError("Unsupported T06 pruning formula or limit")
    return policy


def job_pruning(settings, policy=None):
    policy = pruning_policy(policy)
    code, amplitude = settings.get("gainCode"), settings.get("amplitudeVpp")
    if (type(code) is not int or not 0 <= code < 16 or type(amplitude) not in (int, float)
            or not math.isfinite(amplitude) or amplitude <= 0):
        raise ValueError("Invalid PGA or Vpp for T06 pruning")
    gain = PGA_GAINS[code]
    common_mode = policy["commonModeVolts"]
    peak = ((amplitude / 2 + common_mode) * gain if policy["voltageFormula"] == "user-common-mode-times-gain"
            else common_mode + amplitude * gain / 2)
    threshold_mv = 1000 * (amplitude / gain if policy["thresholdFormula"] == "input-divided-by-gain" else amplitude * gain)
    # Equality remains measurable; skip only strictly greater thresholds.
    last_allowed = min(255, max(0, math.floor(threshold_mv / 8 + 1e-9)))
    skip = peak > policy["peakLimitVolts"] and not math.isclose(peak, policy["peakLimitVolts"], abs_tol=1e-12)
    return {"gain": gain, "amplitudeVpp": amplitude, "peakVolts": peak,
            "peakLimitVolts": policy["peakLimitVolts"], "voltageFormula": policy["voltageFormula"],
            "thresholdFormula": policy["thresholdFormula"], "skipCondition": skip,
            "reason": "estimated-peak-above-limit" if skip else None,
            "thresholdLimitMillivolts": threshold_mv, "lastAllowedCode": last_allowed,
            "firstSkippedThresholdCode": last_allowed + 1 if last_allowed < 255 else None,
            "criterionKind": "configured-engineering-estimate"}


def pulse_evidence(up, down):
    """Count raw output crossings independently of the fitted input-threshold result."""
    result = {"valid": False, "eventThresholdVolts": 2.5, "up": None, "down": None}
    if len(up) != len(down) or len(up) < 2:
        return result
    counts = []
    for values in (up, down):
        if any(not math.isfinite(value) for value in values):
            return result
        counts.append(sum(left < 2.5 <= right for left, right in zip(values, values[1:])))
    if any(count == 0 and max(values) >= 2.5 for count, values in zip(counts, (up, down))):
        return {**result, "up": counts[0], "down": counts[1], "reason": "high-output-without-rising-event"}
    return {**result, "valid": True, "up": counts[0], "down": counts[1]}


def pruning_state(captures, policy):
    """Rebuild the no-event streak from committed captures, including after resume."""
    pruning_policy(policy)
    evidence = []
    for entry in reversed(captures):
        pulses = entry.get("pulseCounts")
        if (not isinstance(pulses, dict) or pulses.get("valid") is not True
                or type(pulses.get("up")) is not int or type(pulses.get("down")) is not int
                or pulses.get("up") != 0 or pulses.get("down") != 0
                or entry.get("assessmentStatus") == "error"):
            break
        evidence.append({"code": entry["code"], "up": 0, "down": 0})
    evidence.reverse()
    return {"consecutiveEmptyCaptures": len(evidence), "emptyEvidence": evidence[-policy["emptyCaptureLimit"]:]}


def tail_pruning(settings, captures, first_code, last_code, policy):
    """Return one explicit tail range, or None. The five empty captures remain saved."""
    policy = pruning_policy(policy)
    start = first_code + len(captures)
    if start > last_code:
        return None
    bounds = job_pruning(settings, policy)
    state = pruning_state(captures, policy)
    if state["consecutiveEmptyCaptures"] >= policy["emptyCaptureLimit"]:
        return {"firstCode": start, "lastCode": last_code, "reason": "five-consecutive-empty-captures",
                "evidence": state["emptyEvidence"], "eventThresholdVolts": 2.5}
    if start > bounds["lastAllowedCode"]:
        return {"firstCode": start, "lastCode": last_code, "reason": "threshold-above-input-limit",
                "thresholdLimitMillivolts": bounds["thresholdLimitMillivolts"],
                "formula": policy["thresholdFormula"], "gain": bounds["gain"],
                "amplitudeVpp": settings["amplitudeVpp"]}
    return None


def validate_pruned_completion(run):
    """Validate a full run or a justified pruned tail; raw-file validation is separate."""
    first, last = run.get("firstCode"), run.get("lastCode")
    captures = run.get("captures")
    if type(first) is not int or type(last) is not int or not 0 <= first <= last <= 255 or not isinstance(captures, list):
        raise ValueError("Invalid T06 completion bounds")
    if len(captures) > last - first + 1 or any(entry.get("code") != first + index for index, entry in enumerate(captures)):
        raise ValueError("T06 capture codes are not contiguous")
    remaining = last - first + 1 - len(captures)
    pruning = run.get("pruning", {})
    ranges = pruning.get("skippedRanges", [])
    if not remaining:
        if ranges:
            raise ValueError("T06 skipped range overlaps saved captures")
        return True
    policy = pruning_policy(run.get("pruningPolicy"))
    if run.get("pruningPolicy") is None or pruning.get("policy") != policy:
        raise ValueError("Incomplete T06 capture has no recorded pruning policy")
    expected = tail_pruning(run["settings"], captures, first, last, policy)
    if expected is None or ranges != [expected]:
        raise ValueError("T06 skipped codes are not justified by the saved evidence")
    return True
