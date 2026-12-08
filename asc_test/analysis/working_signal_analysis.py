"""Reference-assisted event reconstruction and fixed-phase repeatability.

The saved P/N reference initializes the first event once per RAW block. Neither
thresholds nor phase/gain are fitted to the scored waveform. Repeatability is a
system measurement, including the source, scope, timing and decoder; it is not
an estimate of intrinsic chip noise or ADC SNR.
"""
from __future__ import annotations

import math
from asc_test.analysis.quiet_noise_analysis import (analyze_quiet_waveforms, aggregate_quiet_blocks,
                                  _finite_result, _number, _sum)

PREVIEW_LIMIT = 600
PHASE_BINS = 64
MIN_COMPLETE_CYCLES = 3
REPEATABILITY_WARNING = (
    "Fixed declared-frequency phase grid; nearest real RAW sample per phase and cycle. "
    "Cycle-to-cycle error scatter includes source variation, time-grid mismatch, "
    "scope/timing uncertainty, drift and decoder behaviour; not pure chip noise. "
    "A wrong declared frequency or non-synchronous input also increases this scatter. "
    "No per-cycle gain, phase, offset or threshold optimization is performed."
)


def _rising_points(values, high, low):
    """Return every hysteresis-qualified rising candidate, without a list cap."""
    armed = values[0] <= low
    events = []
    for index in range(1, len(values)):
        left, right = values[index - 1], values[index]
        if right <= low:
            armed = True
        if armed and left < high <= right:
            events.append(index - 1 + (high - left) / (right - left))
            armed = False
    return events


def _periodic(errors, start_index, dt, frequency, reference_constant=False):
    period_samples = 1 / frequency / dt
    result = {"status": "unavailable", "reason": None,
              "completeCycles": 0, "frequencyHz": frequency,
              "phaseBins": PHASE_BINS, "minimumCompleteCycles": MIN_COMPLETE_CYCLES,
              "withinPhaseRmsVolts": None, "contributingSamples": 0,
              "withinPhaseSquaredErrorVolts2": 0.0,
              "phaseOriginSeconds": start_index * dt,
              "phaseOriginBasis": "first scored real RAW sample; no phase fitting",
              "periodBasis": "operator-declared-frequency", "periodicInputVerified": False,
              "completeCyclesMeaning": "complete declared-period time windows, not detected input cycles",
              "derivedNearestRawSamples": True, "warning": REPEATABILITY_WARNING}
    if not math.isfinite(period_samples):
        result["reason"] = "The declared input period cannot be resolved within this record."
        return result
    if period_samples < PHASE_BINS * 2:
        result["reason"] = "Fewer than 128 real RAW samples per declared input period."
        return result
    # The score covers real sample instants, not an inferred final sample cell.
    cycles = int(math.floor((len(errors) - 1) / period_samples + 1e-12))
    result["completeCycles"] = cycles
    if cycles < MIN_COMPLETE_CYCLES:
        result["reason"] = "At least three complete declared input periods are needed after initialization."
        return result
    if reference_constant:
        result["reason"] = "The reference has no resolved variation; a periodic working input is not established."
        return result
    squared = []
    phase_means = []
    for phase in range(PHASE_BINS):
        # A single nearby RAW sample per cycle avoids bin-width smearing of
        # deterministic staircase edges. These are derived selections, not
        # interpolated or invented acquisition samples.
        points = [errors[int(math.floor((cycle + (phase + .5) / PHASE_BINS)
                                       * period_samples + .5))]
                  for cycle in range(cycles)]
        mean = _sum(points) / cycles
        phase_means.append({"phase": (phase + .5) / PHASE_BINS,
                            "meanErrorVolts": mean})
        squared.extend((value - mean) ** 2 for value in points)
    square_sum = _sum(squared)
    count = cycles * PHASE_BINS
    result.update(status="available", reason=None, contributingSamples=count,
                  withinPhaseSquaredErrorVolts2=square_sum,
                  withinPhaseRmsVolts=math.sqrt(square_sum / count),
                  meanErrorByPhase=phase_means)
    return result


def analyze_periodic_repeatability(values, sample_interval_seconds, input_frequency_hz):
    """Measure VOUT repeatability while a small periodic input maintains bias.

    Removing the fixed phase-dependent average prevents the intended periodic
    waveform from being directly counted as random fluctuation. This does not
    isolate intrinsic noise, and incorrect frequency/source timing still enters
    the result. No signal model or per-period alignment is fitted.
    """
    dt = _number(sample_interval_seconds, "sample interval", True)
    frequency = _number(input_frequency_hz, "input frequency", True)
    try:
        samples = [_number(value, "VOUT sample") for value in values]
    except TypeError as error:
        raise ValueError("VOUT repeatability needs a numeric sample sequence") from error
    if len(samples) < 2:
        raise ValueError("VOUT repeatability needs at least two real samples")
    _number((len(samples) - 1) * dt, "record interval", True)
    result = _periodic(samples, 0, dt, frequency, min(samples) == max(samples))
    result.update(quantity="VOUT周期重复性/含源和仪器", pureNoiseCalculated=False,
                  averagePeriodicWaveformRemoved=result["status"] == "available",
                  measurementMeaning="Scatter about the fixed declared-frequency phase average; includes source, monitor path and instrument effects.")
    return _finite_result(result)


def _unavailable(frequency, up_step, down_step, step_source, reason, warnings):
    return {"status": "unavailable", "reason": reason, "stepSource": step_source,
            "upStepVolts": up_step, "downStepVolts": down_step,
            "scoreSampleCount": 0, "sumErrorVolts": 0.0,
            "sumSquaredErrorVolts2": 0.0, "rmseVolts": None,
            "meanErrorVolts": None, "errorStdVolts": None,
            "maxAbsErrorVolts": None, "scoreDurationSeconds": 0.0,
            "initialization": None, "warnings": warnings, "preview": [],
            "periodic": {"status": "unavailable", "reason": reason,
                "completeCycles": 0, "frequencyHz": frequency,
                "phaseBins": PHASE_BINS, "withinPhaseRmsVolts": None,
                "contributingSamples": 0, "withinPhaseSquaredErrorVolts2": 0.0,
                "periodBasis": "operator-declared-frequency", "periodicInputVerified": False,
                "completeCyclesMeaning": "complete declared-period time windows, not detected input cycles",
                "warning": REPEATABILITY_WARNING}}


def analyze_working_waveforms(traces, sample_interval_seconds, *,
                              input_frequency_hz, up_step_volts, down_step_volts,
                              step_source="nominal", event_high_volts=2.5,
                              event_low_volts=1.0,
                              minimum_pulse_width_seconds=100e-9,
                              minimum_points_per_pulse=8):
    """Analyze all real events; never estimate a threshold from the test input."""
    frequency = _number(input_frequency_hz, "input frequency", True)
    up_step = _number(up_step_volts, "UP step", True)
    down_step = _number(down_step_volts, "DOWN step", True)
    if step_source not in ("nominal", "preset"):
        raise ValueError("Working step_source must be nominal or preset")
    result = analyze_quiet_waveforms(
        traces, sample_interval_seconds, event_high_volts=event_high_volts,
        event_low_volts=event_low_volts,
        minimum_pulse_width_seconds=minimum_pulse_width_seconds,
        minimum_points_per_pulse=minimum_points_per_pulse)
    result["measurementMode"] = "working"
    result["settings"].update(measurementMode="working", inputFrequencyHz=frequency,
                              upStepVolts=up_step, downStepVolts=down_step,
                              stepSource=step_source)
    result["diagnostics"].update(
        inputRmsMeaning="Dynamic input AC RMS includes the intended small signal; it is not noise RMS.",
        rateMeaning="Actual rising candidates during small-signal operation; not background false triggers.",
        workingMeaning="Reference-assisted single-anchor reconstruction with frozen event steps.",
        pureNoiseCalculated=False, noSNR=True)
    dt = _number(sample_interval_seconds, "sample interval", True)
    # Base analysis has already validated the equal-length finite RAW arrays.
    diff = [float(p) - float(n) for p, n in zip(traces[1], traces[2])]
    ups = _rising_points(traces[3], event_high_volts, event_low_volts)
    downs = _rising_points(traces[4], event_high_volts, event_low_volts)
    events = sorted([(point, up_step) for point in ups]
                    + [(point, -down_step) for point in downs])
    warnings = ["RMSE includes deterministic threshold/staircase errors, drift and random fluctuations; it is not pure noise RMS."]
    if result["up"]["shortPulseCount"] or result["down"]["shortPulseCount"]:
        warnings.append("Short rising candidates remain in the reconstruction; no events were removed to improve the score.")
    if not result["resolution"]["sampleSpacingAdequate"]:
        warnings.append("RAW spacing does not resolve the declared minimum pulse width; event-based scores may miss pulses.")
    if not events:
        result["working"] = _unavailable(
            frequency, up_step, down_step, step_source,
            "No UP/DOWN rising event was observed; reference-assisted event initialization is unavailable.", warnings)
        return _finite_result(result)
    first = events[0][0]
    first_group_end = 1
    while first_group_end < len(events) and events[first_group_end][0] == first:
        first_group_end += 1
    start_index = int(math.ceil(first))
    if len(diff) - start_index < 2:
        result["working"] = _unavailable(
            frequency, up_step, down_step, step_source,
            "Fewer than two real reference samples remain after the first event.", warnings)
        return _finite_result(result)
    left = int(math.floor(first))
    fraction = first - left
    anchor = diff[left] + fraction * (diff[min(left + 1, len(diff) - 1)] - diff[left])
    initialization = {"basis": "first-event-reference-anchor-once-per-block",
        "referenceAssisted": True, "timeSeconds": first * dt, "voltageVolts": anchor,
        "firstEventGroupCount": first_group_end,
        "firstEventGroupStepApplied": False,
        "method": "Linear crossing localization and reference interpolation at first event; subsequent output is zero-order held. No cycle resets."}
    level = anchor
    errors = []
    reconstructed = []
    # Simultaneous events are retained; a group is added atomically so unequal
    # direction steps produce their correct nonzero net change.
    grouped = []
    for point, step in events[first_group_end:]:
        if grouped and grouped[-1][0] == point:
            grouped[-1][1].append(step)
        else:
            grouped.append([point, [step]])
    group_cursor = 0
    for index in range(start_index, len(diff)):
        while group_cursor < len(grouped) and grouped[group_cursor][0] <= index:
            level += _sum(grouped[group_cursor][1])
            group_cursor += 1
        reconstructed.append(level)
        errors.append(level - diff[index])
    count = len(errors)
    error_sum = _sum(errors)
    square_sum = _sum(value * value for value in errors)
    mean = error_sum / count
    m2 = _sum((value - mean) ** 2 for value in errors)
    if count <= PREVIEW_LIMIT:
        preview_indices = range(count)
    else:
        preview_indices = [int(round(i * (count - 1) / (PREVIEW_LIMIT - 1)))
                           for i in range(PREVIEW_LIMIT)]
    preview = [{"timeSeconds": (start_index + i) * dt,
                "referenceVolts": diff[start_index + i],
                "reconstructedVolts": reconstructed[i], "errorVolts": errors[i]}
               for i in preview_indices]
    result["working"] = {"status": "available", "reason": None,
        "stepSource": step_source, "upStepVolts": up_step, "downStepVolts": down_step,
        "inputFrequencyHz": frequency, "scoreSampleCount": count,
        "sumErrorVolts": error_sum, "sumSquaredErrorVolts2": square_sum,
        "errorM2Volts2": m2, "rmseVolts": math.sqrt(square_sum / count),
        "meanErrorVolts": mean, "errorStdVolts": math.sqrt(m2 / count),
        "maxAbsErrorVolts": max(abs(value) for value in errors),
        "scoreDurationSeconds": (count - 1) * dt,
        "scoreFirstSampleIndex": start_index,
        "scoreFirstSampleTimeSeconds": start_index * dt,
        "initialization": initialization, "warnings": warnings,
        "timeReference": "seconds from the first saved RAW sample; original scope time origin is retained in capture metadata",
        "rawUpCandidateCount": len(ups), "rawDownCandidateCount": len(downs),
        "eventsAfterAnchor": len(events) - first_group_end,
        "preview": preview, "previewIsDerivedSelection": True,
        "periodic": _periodic(errors, start_index, dt, frequency,
                              min(diff[start_index:]) == max(diff[start_index:]))}
    return _finite_result(result)


def aggregate_working_blocks(blocks):
    """Pool scores over disjoint blocks; do not join decoder states or gaps."""
    blocks = list(blocks)
    if not blocks:
        raise ValueError("At least one working block is required")
    if any(block.get("measurementMode") != "working" or "working" not in block for block in blocks):
        raise ValueError("Working aggregate accepts only working analyses")
    settings = blocks[0]["settings"]
    if any(block["settings"] != settings for block in blocks):
        raise ValueError("Do not combine working blocks with different frequency or decoder settings")
    normalized = []
    for block in blocks:
        settings_copy = {key: value for key, value in block["settings"].items()
                         if key not in ("measurementMode", "inputFrequencyHz", "upStepVolts",
                                        "downStepVolts", "stepSource")}
        normalized.append({**block, "measurementMode": "events", "settings": settings_copy})
    result = aggregate_quiet_blocks(normalized)
    result["measurementMode"] = "working"
    result["settings"] = settings
    result["scopeModeNormal"] = all(block.get("scopeModeNormal", True) for block in blocks)
    result["diagnostics"].update(
        inputRmsMeaning="Dynamic input AC RMS includes the intended small signal, within-record variation and between-record mean changes; not noise RMS.",
        rateMeaning="Output activity during the sampled small-signal working windows; not a false-trigger rate.",
        pureNoiseCalculated=False, noSNR=True)
    available = [block["working"] for block in blocks
                 if block["working"]["status"] == "available"]
    first = blocks[0]["working"]
    frequency = settings["inputFrequencyHz"]
    working = _unavailable(frequency, first["upStepVolts"], first["downStepVolts"],
                           first["stepSource"], "No block has an available reconstruction score.", [])
    working.update(availableBlocks=len(available), unavailableBlocks=len(blocks) - len(available),
                   initialization={"basis": "first-event-reference-anchor-once-per-block",
                       "referenceAssisted": True, "crossWindowStateJoined": False},
                   warnings=sorted({warning for block in blocks for warning in block["working"].get("warnings", [])}))
    if available:
        count = sum(row["scoreSampleCount"] for row in available)
        total = _sum(row["sumErrorVolts"] for row in available)
        squares = _sum(row["sumSquaredErrorVolts2"] for row in available)
        mean = total / count
        # Stable within/between block decomposition, including anchor offsets.
        m2 = _sum(row["errorM2Volts2"]
                  + row["scoreSampleCount"] * (row["meanErrorVolts"] - mean) ** 2
                  for row in available)
        working.update(status="available", reason=None, scoreSampleCount=count,
                       sumErrorVolts=total, sumSquaredErrorVolts2=squares,
                       errorM2Volts2=m2, rmseVolts=math.sqrt(squares / count),
                       meanErrorVolts=mean, errorStdVolts=math.sqrt(m2 / count),
                       maxAbsErrorVolts=max(row["maxAbsErrorVolts"] for row in available),
                       scoreDurationSeconds=_sum(row["scoreDurationSeconds"] for row in available),
                       preview=available[-1]["preview"], previewFrom="latest-available-block",
                       previewIsDerivedSelection=True)
    periodic = [row["periodic"] for row in available if row["periodic"]["status"] == "available"]
    cycles = sum(row["working"]["periodic"]["completeCycles"] for row in blocks)
    if periodic:
        contributing = sum(row["contributingSamples"] for row in periodic)
        residual_squares = _sum(row["withinPhaseSquaredErrorVolts2"] for row in periodic)
        working["periodic"] = {"status": "available", "reason": None,
            "completeCycles": cycles, "frequencyHz": frequency, "phaseBins": PHASE_BINS,
            "contributingSamples": contributing,
            "withinPhaseSquaredErrorVolts2": residual_squares,
            "withinPhaseRmsVolts": math.sqrt(residual_squares / contributing),
            "availableBlocks": len(periodic), "unavailableBlocks": len(blocks) - len(periodic),
            "periodBasis": "operator-declared-frequency", "periodicInputVerified": False,
            "completeCyclesMeaning": "complete declared-period time windows, not detected input cycles",
            "crossBlockPhaseMeansJoined": False, "derivedNearestRawSamples": True,
            "warning": REPEATABILITY_WARNING}
    else:
        working["periodic"].update(completeCycles=cycles,
            reason="No individual block has three complete, sufficiently resolved declared periods; transfer gaps are not joined.")
    result["working"] = working
    return _finite_result(result)
