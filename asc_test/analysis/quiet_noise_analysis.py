"""Quiet-input observations from saved simultaneous RAW samples.

Rates describe sampled windows only. Input RMS includes the source, probes and
oscilloscope; this module never estimates intrinsic chip noise or SNR.
"""
import math
from collections.abc import Mapping

DIAGNOSTIC_LIMIT = 1000
_SIGNAL_NAMES = ("vp", "vn", "differential", "commonMode")


def _finite_result(value):
    """Never let extreme but finite caller inputs emit JSON NaN/Infinity."""
    if isinstance(value, dict):
        for child in value.values():
            _finite_result(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            _finite_result(child)
    elif isinstance(value, float) and not math.isfinite(value):
        raise ValueError("Observation statistics exceed the finite numeric range")
    return value


def _number(value, name, positive=False):
    if isinstance(value, (bool, str, bytes)):
        raise ValueError(f"{name} must be a finite number")
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError(f"{name} must be a finite number") from error
    if not math.isfinite(value) or (positive and value <= 0):
        raise ValueError(f"{name} must be a finite {'positive ' if positive else ''}number")
    return value


def _sum(values):
    try:
        result = math.fsum(values)
    except (OverflowError, ValueError) as error:
        raise ValueError("Observation statistics exceed the finite numeric range") from error
    if not math.isfinite(result):
        raise ValueError("Observation statistics exceed the finite numeric range")
    return result


def _signal(values):
    count = len(values)
    total = _sum(values)
    mean = total / count
    m2 = _sum((value - mean) ** 2 for value in values)
    square_sum = _sum(value * value for value in values)
    lo, hi = min(values), max(values)
    return {"sampleCount": count, "meanVolts": mean, "acRmsVolts": math.sqrt(m2 / count),
            "minVolts": lo, "maxVolts": hi, "rawVppVolts": hi - lo,
            "sumVolts": total, "sumSquaresVolts2": square_sum, "m2Volts2": m2,
            "constant": lo == hi}


def _crossing(left, right, index, level):
    return index - 1 + (level - left) / (right - left)


def _events(values, dt, high, low, minimum_width, resolution_good, duration):
    armed = values[0] <= low
    ever_armed = armed
    leading_high = values[0] >= high
    initial_unarmed = low < values[0] < high
    events, widths = [], []
    event_count = qualified = short = complete = 0
    width_sum = width_square_sum = 0.0
    width_min = width_max = None
    pending = None
    peak, trough = max(values), min(values)
    for index in range(1, len(values)):
        left, right = values[index - 1], values[index]
        if pending is not None and left >= high > right:
            fall_point = _crossing(left, right, index, high)
            width = (fall_point - pending["samplePoint"]) * dt
            complete += 1
            width_sum += width
            width_square_sum += width * width
            width_min = width if width_min is None else min(width_min, width)
            width_max = width if width_max is None else max(width_max, width)
            status = ("qualified-width" if width >= minimum_width or math.isclose(width, minimum_width, rel_tol=1e-12)
                      else "short-candidate")
            qualified += status == "qualified-width"
            short += status == "short-candidate"
            pending.update(fallingTimeSeconds=fall_point * dt, widthSeconds=width, status=status)
            if len(widths) < DIAGNOSTIC_LIMIT:
                widths.append(width)
            pending = None
        if right <= low:
            armed = True
            ever_armed = True
        if armed and left < high <= right:
            point = _crossing(left, right, index, high)
            event_count += 1
            pending = {"samplePoint": point, "timeSeconds": point * dt,
                       "fallingTimeSeconds": None, "widthSeconds": None,
                       "status": "right-censored"}
            if len(events) < DIAGNOSTIC_LIMIT:
                events.append(pending)
            armed = False
    right_censored = int(pending is not None)
    reliable = resolution_good and ever_armed
    warnings = []
    if leading_high:
        warnings.append("Leading high level has no observed rising edge and is not counted as a new event.")
    if initial_unarmed:
        warnings.append("Initial intermediate level is unarmed until an observed low level.")
    if right_censored:
        warnings.append("A detected rising candidate has no complete falling edge in this window.")
    if not ever_armed:
        warnings.append("Output never reached the low arming level; a zero event count is not a valid quiet-output conclusion.")
    if not resolution_good:
        warnings.append("Sample spacing does not resolve the configured minimum pulse width.")
    if short:
        warnings.append("Short candidates are retained in eventCount and reported separately.")
    width_mean = width_sum / complete if complete else None
    width_variance = max(0.0, width_square_sum / complete - width_mean ** 2) if complete else None
    return {"eventCount": event_count, "qualifiedPulseCount": qualified, "shortPulseCount": short,
            "completePulseCount": complete, "censoredPulseCount": int(leading_high) + right_censored,
            "leadingCensoredPulseCount": int(leading_high), "rightCensoredPulseCount": right_censored,
            "leadingHigh": leading_high, "trailingHigh": values[-1] >= high,
            "initialLevelUnarmed": initial_unarmed, "everArmedLow": ever_armed,
            "minVolts": trough, "maxVolts": peak, "rateReliable": reliable,
            "ratePerSecond": event_count / duration if reliable else None,
            "detectedRatePerSecond": event_count / duration,
            "qualifiedRatePerSecond": qualified / duration if reliable else None,
            "events": events, "eventsTotal": event_count, "eventsTruncated": event_count > len(events),
            "pulseWidthsSeconds": widths, "pulseWidthsTotal": complete,
            "pulseWidthsTruncated": complete > len(widths),
            "pulseWidthStatistics": {"count": complete, "meanSeconds": width_mean,
                                     "rmsScatterSeconds": math.sqrt(width_variance) if complete else None,
                                     "minSeconds": width_min, "maxSeconds": width_max,
                                     "sumSeconds": width_sum, "sumSquaresSeconds2": width_square_sum},
            "warnings": warnings}


def analyze_quiet_waveforms(traces, sample_interval_seconds, *, event_high_volts=2.5,
                            event_low_volts=1.0, minimum_pulse_width_seconds=100e-9,
                            minimum_points_per_pulse=8, measurement_mode="events",
                            vout_sample_pd=1):
    """Analyze one simultaneous RAW window in an explicit signal mapping."""
    if measurement_mode == "vout":
        return _analyze_vout(traces, sample_interval_seconds, vout_sample_pd)
    if measurement_mode != "events":
        raise ValueError("Unknown quiet-input measurement mode")
    dt = _number(sample_interval_seconds, "sample interval", True)
    high = _number(event_high_volts, "high event threshold")
    low = _number(event_low_volts, "low rearm threshold")
    width = _number(minimum_pulse_width_seconds, "minimum pulse width", True)
    if high <= low:
        raise ValueError("High event threshold must exceed low rearm threshold")
    if type(minimum_points_per_pulse) is not int or minimum_points_per_pulse < 2:
        raise ValueError("Minimum points per pulse must be an integer >= 2")
    if not isinstance(traces, Mapping) or set(traces) != {1, 2, 3, 4} or any(type(key) is not int for key in traces):
        raise ValueError("Quiet analysis needs integer scope channels 1, 2, 3 and 4")
    signals = {}
    for channel in (1, 2, 3, 4):
        try:
            signals[channel] = [_number(value, f"CH{channel} sample") for value in traces[channel]]
        except TypeError as error:
            raise ValueError(f"CH{channel} must contain numeric samples") from error
    n = len(signals[1])
    if n < 2 or any(len(values) != n for values in signals.values()):
        raise ValueError("All quiet traces must have the same length and at least two points")
    record_duration = _number(n * dt, "record duration", True)
    duration = _number((n - 1) * dt, "crossing observation duration", True)
    points_per_width = _number(width / dt, "points per minimum pulse", True)
    good = points_per_width >= minimum_points_per_pulse
    vp, vn = signals[1], signals[2]
    diff = [_number(p - q, "differential sample") for p, q in zip(vp, vn)]
    cm = [_number(p / 2 + q / 2, "common-mode sample") for p, q in zip(vp, vn)]
    stats = {name: _signal(values) for name, values in zip(_SIGNAL_NAMES, (vp, vn, diff, cm))}
    up = _events(signals[3], dt, high, low, width, good, duration)
    down = _events(signals[4], dt, high, low, width, good, duration)
    constants = [name for name, stat in stats.items() if stat["constant"]]
    result = {"version": 1, "kind": "quiet-input-observation", "status": "observed", "measurementMode": "events",
            "continuousObservation": False, "unknownBetweenWindows": True,
            "settings": {"eventHighVolts": high, "eventLowVolts": low,
                         "minimumPulseWidthSeconds": width, "minimumPointsPerPulse": minimum_points_per_pulse},
            "timing": {"sampleIntervalSeconds": dt, "pointsPerChannel": n,
                       "totalSamples": n, "blockCount": 1,
                       "recordDurationSeconds": record_duration, "observationDurationSeconds": duration},
            "resolution": {"rateReliable": good and up["rateReliable"] and down["rateReliable"],
                           "sampleSpacingAdequate": good, "pointsPerMinimumPulse": points_per_width,
                           "minimumPointsPerPulse": minimum_points_per_pulse,
                           "minimumPulseWidthSeconds": width,
                           "basis": "Configured minimum pulse width; this is not independent proof of no missed pulses."},
            "signals": stats, "up": up, "down": down,
            "diagnostics": {"constantSignals": constants, "clippingAssessment": "not-available-without-scope-rail-metadata",
                            "inputRmsMeaning": "Observed input-chain AC RMS, including source, probes and scope; not intrinsic chip noise.",
                            "constantMeaning": "No resolved variation in this record; not proof of zero intrinsic noise.",
                            "rateMeaning": "Observed hysteresis rising candidates per sampled interval, including short candidates.",
                            "boundaryPolicy": "Leading partial highs are censored; right-censored detected rises are retained.",
                            "observationMeaning": "One saved RAW window. Acquisition, transfer and gaps outside it are not observed.",
                            "noSNR": True}}
    return _finite_result(result)


def _analyze_vout(traces, sample_interval_seconds, sample_pd):
    """Three analog traces; CH3 is VOUT and is never interpreted as UP."""
    dt = _number(sample_interval_seconds, "sample interval", True)
    if type(sample_pd) is not int or sample_pd not in (0, 1):
        raise ValueError("VOUT sampling state must be integer 0 or 1")
    if (not isinstance(traces, Mapping) or set(traces) != {1, 2, 3}
            or any(type(key) is not int for key in traces)):
        raise ValueError("VOUT analysis needs integer scope channels 1, 2 and 3")
    signals = {}
    for channel in (1, 2, 3):
        try:
            signals[channel] = [_number(value, f"CH{channel} sample") for value in traces[channel]]
        except TypeError as error:
            raise ValueError(f"CH{channel} must contain numeric samples") from error
    n = len(signals[1])
    if n < 2 or any(len(values) != n for values in signals.values()):
        raise ValueError("All VOUT traces must have the same length and at least two points")
    vp, vn = signals[1], signals[2]
    diff = [_number(p - q, "differential sample") for p, q in zip(vp, vn)]
    cm = [_number(p / 2 + q / 2, "common-mode sample") for p, q in zip(vp, vn)]
    stats = {name: _signal(values) for name, values in
             zip((*_SIGNAL_NAMES, "vout"), (vp, vn, diff, cm, signals[3]))}
    return _finite_result({"version": 1, "kind": "quiet-input-observation", "status": "observed",
        "measurementMode": "vout", "monitorMode": "continuous" if sample_pd else "normal-residual",
        "continuousObservation": False, "unknownBetweenWindows": True,
        "settings": {"measurementMode": "vout", "voutSamplePd": sample_pd},
        "timing": {"sampleIntervalSeconds": dt, "pointsPerChannel": n, "totalSamples": n, "blockCount": 1,
                   "recordDurationSeconds": _number(n * dt, "record duration", True),
                   "observationDurationSeconds": _number((n - 1) * dt, "observation duration", True)},
        "resolution": {"pulseDetectionApplicable": False, "noiseFloorVerified": False}, "signals": stats,
        "diagnostics": {"constantSignals": [name for name, stat in stats.items() if stat["constant"]],
            "clippingAssessment": "not-available-without-scope-rail-metadata",
            "inputRmsMeaning": "Observed input-chain AC RMS includes source, probes and scope; not intrinsic chip noise.",
            "voutRmsMeaning": "VOUT monitor-path AC RMS includes source, chip monitor path, probe and scope.",
            "monitorStateMeaning": ("Continuous monitor test state suppresses normal sampling updates; not equivalent to normal event operation."
                                    if sample_pd else "Normal-sampling VDIFF residual; event-related updates/spikes are included in raw AC RMS."),
            "constantMeaning": "No resolved variation in this record; not proof of zero intrinsic noise.",
            "observationMeaning": "One saved RAW window; transfer gaps are not observed.",
            "pulseDetectionApplicable": False, "inputReferredNoiseCalculated": False, "noSNR": True}})


def _pool_signal(stats):
    counts = [row["sampleCount"] for row in stats]
    if any(type(count) is not int or count < 2 for count in counts):
        raise ValueError("Block signal sample counts must be integers >= 2")
    total = sum(counts)
    mean = _sum(count * row["meanVolts"] for count, row in zip(counts, stats)) / total
    within = _sum(row["m2Volts2"] for row in stats)
    between = _sum(count * (row["meanVolts"] - mean) ** 2 for count, row in zip(counts, stats))
    m2 = within + between
    if not math.isfinite(m2):
        raise ValueError("Pooled signal statistics exceed finite range")
    lo = min(row["minVolts"] for row in stats)
    hi = max(row["maxVolts"] for row in stats)
    return {"sampleCount": total, "meanVolts": mean, "acRmsVolts": math.sqrt(m2 / total),
            "withinBlockAcRmsVolts": math.sqrt(within / total),
            "betweenBlockMeanRmsVolts": math.sqrt(between / total),
            "minVolts": lo, "maxVolts": hi, "rawVppVolts": hi - lo,
            "sumVolts": _sum(row["sumVolts"] for row in stats),
            "sumSquaresVolts2": _sum(row["sumSquaresVolts2"] for row in stats),
            "m2Volts2": m2, "constant": lo == hi}


def aggregate_quiet_blocks(blocks):
    """Pool samples and counts, never concatenate events over transfer gaps."""
    blocks = list(blocks)
    if not blocks:
        raise ValueError("At least one analyzed quiet block is required")
    if any(not isinstance(block, dict) or block.get("kind") != "quiet-input-observation" for block in blocks):
        raise ValueError("Quiet aggregate requires analyzed quiet-input blocks")
    settings = blocks[0]["settings"]
    if any(block["settings"] != settings for block in blocks):
        raise ValueError("Do not combine quiet blocks with different detection settings")
    if settings.get("measurementMode") == "vout":
        return _aggregate_vout(blocks, settings)
    duration = _sum(_number(block["timing"]["observationDurationSeconds"], "block observation duration", True) for block in blocks)
    record_duration = _sum(_number(block["timing"]["recordDurationSeconds"], "block record duration", True) for block in blocks)
    total_samples = sum(block["timing"]["pointsPerChannel"] for block in blocks)
    stats = {name: _pool_signal([block["signals"][name] for block in blocks]) for name in _SIGNAL_NAMES}
    outputs = {}
    top_good = all(block["resolution"].get("rateReliable") is True for block in blocks)
    for direction in ("up", "down"):
        rows = [block[direction] for block in blocks]
        result = {field: sum(row[field] for row in rows) for field in
                  ("eventCount", "qualifiedPulseCount", "shortPulseCount", "completePulseCount", "censoredPulseCount",
                   "leadingCensoredPulseCount", "rightCensoredPulseCount")}
        reliable = top_good and all(row.get("rateReliable") is True for row in rows)
        result.update(rateReliable=reliable, ratePerSecond=result["eventCount"] / duration if reliable else None,
                      detectedRatePerSecond=result["eventCount"] / duration,
                      qualifiedRatePerSecond=result["qualifiedPulseCount"] / duration if reliable else None,
                      leadingHigh=any(row["leadingHigh"] for row in rows),
                      trailingHigh=any(row["trailingHigh"] for row in rows),
                      leadingHighBlocks=sum(row["leadingHigh"] for row in rows),
                      trailingHighBlocks=sum(row["trailingHigh"] for row in rows),
                      minVolts=min(row["minVolts"] for row in rows), maxVolts=max(row["maxVolts"] for row in rows),
                      warnings=sorted({warning for row in rows for warning in row.get("warnings", [])}))
        ws = [row["pulseWidthStatistics"] for row in rows]
        count = sum(row["count"] for row in ws)
        wsum = _sum(row["sumSeconds"] for row in ws)
        wssum = _sum(row["sumSquaresSeconds2"] for row in ws)
        mean = wsum / count if count else None
        result["pulseWidthStatistics"] = {"count": count, "meanSeconds": mean,
            "rmsScatterSeconds": math.sqrt(max(0.0, wssum / count - mean * mean)) if count else None,
            "minSeconds": min(row["minSeconds"] for row in ws if row["count"]) if count else None,
            "maxSeconds": max(row["maxSeconds"] for row in ws if row["count"]) if count else None,
            "sumSeconds": wsum, "sumSquaresSeconds2": wssum}
        outputs[direction] = result
    result = {"version": 1, "kind": "quiet-input-aggregate", "status": "observed", "measurementMode": "events",
            "blockCount": len(blocks), "continuousObservation": False, "unknownBetweenWindows": True,
            "settings": settings, "timing": {"blockCount": len(blocks), "totalSamples": total_samples,
                                            "recordDurationSeconds": record_duration,
                                            "observationDurationSeconds": duration},
            "resolution": {"rateReliable": top_good,
                           "sampleSpacingAdequate": all(block["resolution"].get("sampleSpacingAdequate") is True for block in blocks),
                           "unreliableBlocks": sum(block["resolution"].get("rateReliable") is not True for block in blocks),
                           "pointsPerMinimumPulseMinimum": min(block["resolution"]["pointsPerMinimumPulse"] for block in blocks)},
            "signals": stats, **outputs,
            "diagnostics": {"inputRmsMeaning": "Pooled input-chain AC RMS includes within-window variation and between-window mean drift.",
                            "constantMeaning": "No resolved sample variation is not proof of zero intrinsic noise.",
                            "observationMeaning": "Sum of disjoint saved-window crossing intervals only; all inter-window gaps are unobserved.",
                            "rateMeaning": "Candidate rising counts / summed sampled interval exposure; not a continuous wall-time event rate.",
                            "crossWindowEventsJoined": False, "poissonUpperBound": None, "noSNR": True}}
    return _finite_result(result)


def _aggregate_vout(blocks, settings):
    """Pool analog samples only, preserving different monitor states as separate runs."""
    names = (*_SIGNAL_NAMES, "vout")
    if any(set(block.get("signals", {})) != set(names)
           or block.get("measurementMode") != "vout" for block in blocks):
        raise ValueError("VOUT aggregate requires only VOUT analog blocks")
    stats = {name: _pool_signal([block["signals"][name] for block in blocks]) for name in names}
    return _finite_result({"version": 1, "kind": "quiet-input-aggregate", "status": "observed",
        "measurementMode": "vout", "monitorMode": blocks[0]["monitorMode"],
        "blockCount": len(blocks), "continuousObservation": False, "unknownBetweenWindows": True,
        "settings": settings, "timing": {"blockCount": len(blocks),
            "totalSamples": sum(block["timing"]["pointsPerChannel"] for block in blocks),
            "recordDurationSeconds": _sum(_number(block["timing"]["recordDurationSeconds"], "block record duration", True) for block in blocks),
            "observationDurationSeconds": _sum(_number(block["timing"]["observationDurationSeconds"], "block observation duration", True) for block in blocks)},
        "scopeModeNormal": all(block.get("scopeModeNormal", True) is True for block in blocks),
        "resolution": {"pulseDetectionApplicable": False, "noiseFloorVerified": False}, "signals": stats,
        "diagnostics": {**blocks[0]["diagnostics"],
            "constantSignals": [name for name, stat in stats.items() if stat["constant"]],
            "inputRmsMeaning": "Pooled input-chain AC RMS includes within-window variation and between-window mean drift.",
            "voutRmsMeaning": "Pooled VOUT monitor-path AC RMS includes within-window variation and between-window mean drift; not intrinsic chip noise.",
            "observationMeaning": "Sum of disjoint saved RAW windows only; inter-window gaps are unobserved.",
            "acquisitionModeWarnings": sorted({block["acquisitionModeWarning"] for block in blocks if block.get("acquisitionModeWarning")}),
            "crossWindowEventsJoined": False, "poissonUpperBound": None}})
