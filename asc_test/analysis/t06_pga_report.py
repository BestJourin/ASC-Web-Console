"""Summarize saved PGA screening assessments without changing acquisition files."""

import csv
import json
import math
import re
import statistics
from datetime import datetime, timedelta, timezone
from pathlib import Path
from asc_test.storage.run_storage import resolve_id, logical_id

from asc_test.automation.t06_pruning import PGA_GAINS


PROFILE = "pga-comparison-v1"
PAIRS = ((0, 11), (1, 12), (3, 13), (4, 14), (5, 15))
BATCH_NAME = re.compile(r"\d{8}_\d{6}_\d{6}_T06_PGA_compare")
RUN_NAME = re.compile(r"\d{8}_\d{6}_\d{6}_T06_CH1_baseline")
LIMITATIONS = [
    "Screening uses one 1 Vpp / 1 kHz input and one two-cycle acquisition per threshold; it does not establish an all-frequency winner.",
    "Only equal nominal gain pairs are compared on their common eligible threshold codes. There is no ranking across unequal gains and no automatic eight-code selection.",
    "Step standard deviation describes eligible event-to-event input steps within one acquisition, not a complete input-noise or repeatability measurement.",
    "Absent pulses, invalid analysis, amplitude mismatch and quality warnings are retained but excluded from pair metrics; skipped codes are not measurements.",
    "Triangle-body amplitude is a diagnostic from qualified ramp slopes, not raw peak-to-peak voltage. It never overrides the saved amplitude flag or strict comparison eligibility.",
]


def _number(value):
    return value if type(value) in (int, float) and math.isfinite(value) else None


def _count(value):
    return value if type(value) is int and value >= 0 else None


def _median(values):
    finite = [value for value in values if _number(value) is not None]
    return statistics.median(finite) if finite else None


def input_amplitude_diagnostic(metadata, assessment):
    """Distinguish triangle-body amplitude from excursions, without accepting bad data.

    Full, low-residual ramps of both directions must agree. This is only an
    additional model-based observation; the recorded RAW extrema remain intact.
    """
    settings = metadata.get("settings", {})
    window = metadata.get("window", {})
    settings = settings if isinstance(settings, dict) else {}
    window = window if isinstance(window, dict) else {}
    requested, frequency, interval = (_number(settings.get("amplitudeVpp")),
        _number(settings.get("frequencyHz")), _number(window.get("sampleIntervalSeconds")))
    raw = _number(window.get("inputDifferentialVpp"))
    result = {"method": "qualified-triangle-ramp-slopes-v1", "status": "insufficient",
              "rawPeakToPeakVolts": raw, "bodyAmplitudeVpp": None, "bodyMatchesSetpoint": None,
              "rawMatchesSetpoint": metadata.get("inputAmplitudeVerified"),
              "qualifiedRampCount": 0, "warnings": [], "overridesSavedAmplitudeFlag": False}
    if any(value is None or value <= 0 for value in (requested, frequency, interval)):
        return result
    half_points = 1 / (2 * frequency * interval)
    candidates = {"up": [], "down": []}
    fits = assessment.get("rampFits", [])
    if not isinstance(fits, list):
        return result
    for fit in fits:
        if not isinstance(fit, dict) or fit.get("status") != "ok" or fit.get("direction") not in candidates:
            continue
        direction = fit["direction"]
        slope, residual = _number(fit.get("slopeVoltsPerSample")), _number(fit.get("residualRmsMillivolts"))
        start, end = _number(fit.get("startSample")), _number(fit.get("endSampleExclusive"))
        count = _count(fit.get("sampleCount"))
        if (slope is None or slope == 0 or (slope > 0) != (direction == "up")
                or residual is None or residual < 0 or start is None or end is None
                or end - start < half_points * 0.8 or count is None or count < half_points * 0.6):
            continue
        amplitude = abs(slope) * half_points
        if residual / 1000 <= amplitude * 0.02:
            candidates[direction].append(amplitude)
    all_amplitudes = candidates["up"] + candidates["down"]
    result["qualifiedRampCount"] = len(all_amplitudes)
    if not candidates["up"] or not candidates["down"] or len(all_amplitudes) < 3:
        return result
    body = statistics.median(all_amplitudes)
    if any(abs(value - body) > 0.05 * body for value in all_amplitudes):
        result["warnings"].append("ramp-amplitudes-disagree")
        return result
    result.update(status="estimated", bodyAmplitudeVpp=body,
                  bodyMatchesSetpoint=math.isclose(body, requested, rel_tol=0, abs_tol=requested * 0.05))
    if result["bodyMatchesSetpoint"] and result["rawMatchesSetpoint"] is False:
        result["warnings"].append("raw-excursions-disagree-with-triangle-body")
    return result


def _read(path):
    def reject_constant(value):
        raise ValueError(f"Non-finite JSON value: {value}")

    data = json.loads(path.read_text(encoding="utf-8"), parse_constant=reject_constant)
    if not isinstance(data, dict):
        raise ValueError("JSON record must be an object")
    return data


def _inside(parent, name, *, directory=False):
    if not isinstance(name, str) or not name or Path(name).name != name or name in (".", ".."):
        raise ValueError("Report source must be a single path component")
    path = parent / name
    if path.is_symlink() or path.resolve().parent != parent.resolve():
        raise ValueError("Report path leaves its expected directory")
    if directory and not path.is_dir():
        raise ValueError("Report source directory is missing")
    return path


def _write_json(path, data):
    temporary = _inside(path.parent, path.name + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def _write_csv(path, rows, columns):
    temporary = _inside(path.parent, path.name + ".tmp")
    with temporary.open("w", encoding="utf-8-sig", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: " | ".join(map(str, value)) if isinstance(value, list) else value
                             for key, value in row.items() if key in columns})
    temporary.replace(path)


def _capture_row(root, child, gain_code, capture):
    code = capture["code"]
    gain = PGA_GAINS[gain_code]
    expected = code * 8 / gain
    row = {"gainCode": gain_code, "gainHex": f"0x{gain_code:X}", "nominalGain": gain,
           "code": code, "nominalThresholdMillivolts": code * 8,
           "expectedInputThresholdMillivolts": expected, "runName": logical_id(child),
           "analysisStatus": "missing", "quality": None, "qualityWarnings": [],
           "inputAmplitudeVerified": capture.get("inputAmplitudeVerified"),
           "eligibleForComparison": False, "exclusionReasons": []}
    row.update(rawPeakToPeakVolts=None, triangleBodyAmplitudeVpp=None,
               triangleBodyMatchesSetpoint=None, amplitudeDiagnosticStatus="insufficient", amplitudeDiagnosticWarnings=[])
    for direction in ("up", "down"):
        for field in ("MeanMillivolts", "StdDevMillivolts", "EventCount", "StepCount", "ErrorPercent"):
            row[direction + field] = None
        row[direction + "Reason"] = None
    try:
        expected_folder = f"code_{code:02X}_{code * 8:04d}mV"
        if capture.get("folder") != expected_folder:
            raise ValueError("Capture folder does not match its threshold code")
        folder = _inside(child, expected_folder, directory=True)
        assessment_file = _inside(folder, "assessment.json")
        row["assessmentFile"] = str(assessment_file.relative_to(root))
        assessment = _read(assessment_file)
        if (assessment.get("code", code) != code
                or assessment.get("nominalThresholdMillivolts", code * 8) != code * 8):
            raise ValueError("Assessment threshold does not match its capture")
        row.update(analysisStatus=assessment.get("status", "unknown"), quality=assessment.get("quality"),
                   qualityWarnings=assessment.get("qualityWarnings") if isinstance(assessment.get("qualityWarnings"), list) else [])
        if row["analysisStatus"] != "ok":
            row["exclusionReasons"].append("analysis:" + str(row["analysisStatus"]))
        if row["quality"] != "computed" or row["qualityWarnings"]:
            row["exclusionReasons"].append("analysis-quality-not-computed")
        for direction in ("up", "down"):
            result = assessment.get(direction)
            if not isinstance(result, dict):
                result = {}
            mean = _number(result.get("meanMillivolts"))
            spread = _number(result.get("stdDevMillivolts"))
            row[direction + "MeanMillivolts"] = mean
            row[direction + "StdDevMillivolts"] = spread if spread is not None and spread >= 0 else None
            row[direction + "EventCount"] = _count(result.get("eventCount"))
            row[direction + "StepCount"] = _count(result.get("count"))
            row[direction + "Reason"] = result.get("reason")
            row[direction + "ErrorPercent"] = (mean - expected) / expected * 100 if mean is not None else None
            if mean is None or mean <= 0:
                row["exclusionReasons"].append(direction + ":no-positive-threshold")
            if (row[direction + "StepCount"] or 0) < 2 or row[direction + "StdDevMillivolts"] is None:
                row["exclusionReasons"].append(direction + ":insufficient-step-spread")
            if (row[direction + "EventCount"] or 0) < 1:
                row["exclusionReasons"].append(direction + ":no-verified-event-count")
        metadata = _read(_inside(folder, "capture.json"))
        row["inputAmplitudeVerified"] = metadata.get("inputAmplitudeVerified", row["inputAmplitudeVerified"])
        amplitude = input_amplitude_diagnostic(metadata, assessment)
        row.update(rawPeakToPeakVolts=amplitude["rawPeakToPeakVolts"],
                   triangleBodyAmplitudeVpp=amplitude["bodyAmplitudeVpp"],
                   triangleBodyMatchesSetpoint=amplitude["bodyMatchesSetpoint"],
                   amplitudeDiagnosticStatus=amplitude["status"], amplitudeDiagnosticWarnings=amplitude["warnings"])
        window = metadata.get("window", {})
        row["pointsPerChannel"] = _count(window.get("pointsPerChannel")) if isinstance(window, dict) else None
    except (OSError, ValueError, TypeError, KeyError) as error:
        row["exclusionReasons"].append("unreadable-record:" + str(error))
    if row["inputAmplitudeVerified"] is not True:
        row["exclusionReasons"].append("input-amplitude-not-verified")
    row["eligibleForComparison"] = not row["exclusionReasons"]
    return row


def _metrics(rows):
    return {"thresholdCount": len(rows),
            "medianAbsoluteErrorPercent": _median(abs(row[direction + "ErrorPercent"])
                for row in rows for direction in ("up", "down")),
            "medianStepStdDevMillivolts": _median(row[direction + "StdDevMillivolts"]
                for row in rows for direction in ("up", "down")),
            "medianUpDownDifferenceMillivolts": _median(abs(row["upMeanMillivolts"] - row["downMeanMillivolts"])
                for row in rows)}


def write_comparison_report(root, batch_path, manifest):
    """Write derived summaries; caller may catch report errors without failing RAW acquisition.

    Returns only paths and compact totals. Missing/damaged individual source
    records produce exclusions and warnings while other jobs remain reportable.
    """
    root = Path(root).resolve()
    raw_batch = Path(batch_path)
    batch_path = raw_batch.resolve()
    batch_id = manifest.get("id")
    if (raw_batch.is_symlink() or not isinstance(batch_id, str) or not BATCH_NAME.fullmatch(batch_id)
            or not batch_path.is_dir() or manifest.get("profile") != PROFILE
            or manifest.get("testItem") != "T06_PGA_compare"
            or resolve_id(root, batch_id, kind="batch") != batch_path):
        raise ValueError("PGA report requires its saved comparison batch within runs")
    jobs = manifest.get("jobs")
    if (not isinstance(jobs, list) or len(jobs) != 16
            or [job.get("settings", {}).get("gainCode") for job in jobs] != list(range(16))):
        raise ValueError("PGA report requires the sixteen ordered gain codes")
    report_dir = _inside(batch_path, "analysis")
    report_dir.mkdir(exist_ok=True)
    rows, gain_summaries, warnings = [], [], []
    for job in jobs:
        gain_code = job["settings"]["gainCode"]
        current_rows, skipped, child_status = [], set(), None
        run_name = job.get("runName")
        if job.get("status") == "skipped":
            skipped.update(range(1, 256))
        if run_name:
            try:
                if not isinstance(run_name, str) or not RUN_NAME.fullmatch(run_name):
                    raise ValueError("Invalid child run name")
                child = resolve_id(root, run_name, kind="run")
                run = _read(_inside(child, "run.json"))
                if run.get("batchContext") != {"batchId": manifest["id"], "jobId": job["id"]}:
                    raise ValueError("Child run belongs to a different batch job")
                child_status = run.get("status")
                captures = run.get("captures")
                if not isinstance(captures, list):
                    raise ValueError("Child run has no capture list")
                seen = set()
                for capture in captures:
                    code = capture.get("code") if isinstance(capture, dict) else None
                    if type(code) is not int or not 1 <= code <= 255 or code in seen:
                        warnings.append({"gainCode": gain_code, "runName": run_name, "reason": "invalid-or-duplicate-capture-code"})
                        continue
                    seen.add(code)
                    current_rows.append(_capture_row(root, child, gain_code, capture))
                pruning = run.get("pruning", {})
                ranges = pruning.get("skippedRanges", []) if isinstance(pruning, dict) else []
                if not isinstance(ranges, list):
                    warnings.append({"gainCode": gain_code, "reason": "invalid-skipped-ranges"})
                    ranges = []
                for entry in ranges:
                    first, last = (entry.get("firstCode"), entry.get("lastCode")) if isinstance(entry, dict) else (None, None)
                    if type(first) is not int or type(last) is not int or not 1 <= first <= last <= 255:
                        warnings.append({"gainCode": gain_code, "reason": "invalid-skipped-range"})
                        continue
                    skipped.update(range(first, last + 1))
                if skipped & seen:
                    warnings.append({"gainCode": gain_code, "reason": "skipped-range-overlaps-capture"})
                    skipped.difference_update(seen)
            except (OSError, ValueError, TypeError, KeyError) as error:
                warnings.append({"gainCode": gain_code, "runName": run_name, "reason": str(error)})
        eligible = [row for row in current_rows if row["eligibleForComparison"]]
        gain_summaries.append({"gainCode": gain_code, "gainHex": f"0x{gain_code:X}", "nominalGain": PGA_GAINS[gain_code],
                               "mode": "normal" if gain_code < 8 else "low-noise", "jobStatus": job.get("status"),
                               "childStatus": child_status, "runName": run_name, "capturedThresholdCount": len(current_rows),
                               "eligibleThresholdCount": len(eligible), "prunedThresholdCount": len(skipped),
                               "pendingThresholdCount": max(0, 255 - len(current_rows) - len(skipped)),
                               **_metrics(eligible)})
        rows.extend(current_rows)
    by_gain = {code: {row["code"]: row for row in rows if row["gainCode"] == code and row["eligibleForComparison"]}
               for code in range(16)}
    pairs = []
    pair_csv = []
    for normal, low_noise in PAIRS:
        codes = sorted(set(by_gain[normal]) & set(by_gain[low_noise]))
        normal_metrics = _metrics([by_gain[normal][code] for code in codes])
        low_metrics = _metrics([by_gain[low_noise][code] for code in codes])
        pairs.append({"normalGainCode": normal, "lowNoiseGainCode": low_noise, "nominalGain": PGA_GAINS[normal],
                      "commonEligibleCodes": codes, "commonThresholdCount": len(codes),
                      "normal": normal_metrics, "lowNoise": low_metrics,
                      "status": "descriptive-only" if codes else "insufficient-common-data"})
        pair_csv.append({"normalGainCode": normal, "lowNoiseGainCode": low_noise, "nominalGain": PGA_GAINS[normal],
                         "commonThresholdCount": len(codes), "commonEligibleCodes": codes,
                         **{"normal" + key[0].upper() + key[1:]: value for key, value in normal_metrics.items()},
                         **{"lowNoise" + key[0].upper() + key[1:]: value for key, value in low_metrics.items()}})
    report = {"schemaVersion": 2, "profile": PROFILE, "batchId": manifest["id"], "batchStatus": manifest.get("status"),
              "generatedAt": datetime.now(timezone(timedelta(hours=8))).isoformat(),
              "source": "saved-assessment-json-no-waveform-recalculation", "rawDataModified": False,
              "input": {"amplitudeVpp": 1, "frequencyHz": 1000, "vrhMode": 0},
              "fixedChip": manifest.get("fixedChip"), "powerPolicy": manifest.get("powerPolicy"),
              "supplyPolicy": manifest.get("supplyPolicy"),
              "expectedInputThresholdFormula": "code * 8 mV / nominalGain", "limitations": LIMITATIONS,
              "automaticSelection": None, "gains": gain_summaries, "matchedPairs": pairs,
              "thresholds": rows, "warnings": warnings}
    json_path = _inside(report_dir, "comparison.json")
    csv_path = _inside(report_dir, "thresholds.csv")
    pairs_path = _inside(report_dir, "matched_pairs.csv")
    columns = ["gainCode", "gainHex", "nominalGain", "code", "nominalThresholdMillivolts", "expectedInputThresholdMillivolts",
               "upMeanMillivolts", "downMeanMillivolts", "upStdDevMillivolts", "downStdDevMillivolts",
               "upEventCount", "downEventCount", "upStepCount", "downStepCount", "upErrorPercent", "downErrorPercent",
               "analysisStatus", "quality", "qualityWarnings", "inputAmplitudeVerified", "eligibleForComparison",
               "exclusionReasons", "upReason", "downReason", "pointsPerChannel", "runName", "assessmentFile",
               "rawPeakToPeakVolts", "triangleBodyAmplitudeVpp", "triangleBodyMatchesSetpoint",
               "amplitudeDiagnosticStatus", "amplitudeDiagnosticWarnings"]
    pair_columns = ["normalGainCode", "lowNoiseGainCode", "nominalGain", "commonThresholdCount", "commonEligibleCodes"]
    pair_columns += [side + metric for side in ("normal", "lowNoise") for metric in (
        "MedianAbsoluteErrorPercent", "MedianStepStdDevMillivolts", "MedianUpDownDifferenceMillivolts")]
    _write_csv(csv_path, rows, columns)
    _write_csv(pairs_path, pair_csv, pair_columns)
    _write_json(json_path, report)
    return {"reportPath": str(json_path), "thresholdsPath": str(csv_path), "matchedPairsPath": str(pairs_path),
            "capturedThresholdCount": len(rows), "eligibleThresholdCount": sum(row["eligibleForComparison"] for row in rows),
            "excludedThresholdCount": sum(not row["eligibleForComparison"] for row in rows),
            "matchedPairCount": sum(bool(pair["commonThresholdCount"]) for pair in pairs),
            "warningCount": len(warnings), "automaticSelection": None}
