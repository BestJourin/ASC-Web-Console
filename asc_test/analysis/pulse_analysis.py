"""Pulse assessment for stopped oscilloscope CSV captures."""

import csv
import json
import math
from pathlib import Path
import re
import statistics


MIN_PULSE_PEAK_VOLTS = 3.0
TOLERANCE_PERCENT = 30.0
MAX_SEQUENCE_SEARCH_NODES = 200_000


def threshold_mv(label):
    match = re.fullmatch(r"\s*(\d+(?:\.\d*)?|\.\d+)\s*(?:mV)?\s*", label, re.I)
    value = float(match.group(1)) if match else None
    return value if value is not None and math.isfinite(value) and value > 0 else None


def recorded_threshold_mv(base_name):
    """Use the numeric prefix preceding the final _trial suffix as mV."""
    if not isinstance(base_name, str):
        return None
    match = re.fullmatch(r"(.+)_([1-9]\d*)", base_name)
    return threshold_mv(match.group(1)) if match else None


def display_window_counts(directory, base_name, rows, events):
    """Estimate the ten-division screen window from saved timebase and RAW times."""
    metadata_path = Path(directory) / f"{base_name}.json"
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        timebase = metadata.get("timebaseSeconds")
        if (not isinstance(timebase, (int, float)) or isinstance(timebase, bool)
                or not math.isfinite(timebase) or timebase <= 0):
            return None
        center = (rows[0][0] + rows[-1][0]) / 2
        half_width = 5 * timebase
        visible = [event for event in events
                   if center - half_width <= event["timeSeconds"] <= center + half_width]
        return {"startSeconds": center - half_width,
                "endSeconds": center + half_width,
                "counts": {"CH3": sum(event["channel"] == 3 for event in visible),
                           "CH4": sum(event["channel"] == 4 for event in visible)},
                "total": len(visible), "basis": "saved-timebase-and-RAW-axis-midpoint"}
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def read_csv(path, expected=None):
    with Path(path).open(newline="", encoding="ascii") as stream:
        reader = csv.reader(stream)
        if next(reader, None) != ["time_s", "voltage_V"]:
            raise ValueError(f"Invalid CSV header: {Path(path).name}")
        rows = []
        for row in reader:
            if len(row) != 2:
                raise ValueError(f"Invalid CSV row: {Path(path).name}")
            pair = tuple(map(float, row))
            if not all(map(math.isfinite, pair)):
                raise ValueError(f"Invalid CSV value: {Path(path).name}")
            rows.append(pair)
    if expected is not None and len(rows) != expected:
        raise ValueError(f"Incomplete CSV: {Path(path).name}, {len(rows)}/{expected}")
    if len(rows) < 2 or any(rows[index][0] <= rows[index - 1][0]
                            for index in range(1, len(rows))):
        raise ValueError(f"Invalid time axis: {Path(path).name}")
    return rows


def pulse_events(rows, channel):
    values = [voltage for _, voltage in rows]
    stride = max(1, len(values) // 4000)
    sample = values[::stride]
    baseline = statistics.median(sample)
    mad = statistics.median(abs(value - baseline) for value in sample)
    cutoff = max(MIN_PULSE_PEAK_VOLTS, baseline + max(0.5, 12 * 1.4826 * mad,
                                                      0.25 * (max(values) - baseline)))
    events = []
    start = None
    for index, value in enumerate(values + [baseline]):
        if value > cutoff and start is None:
            start = index
        elif value <= cutoff and start is not None:
            if index - start >= 1:
                events.append({"channel": channel,
                               "timeSeconds": (rows[start][0] + rows[index - 1][0]) / 2,
                               "peakVolts": max(values[start:index]), "samples": index - start})
            start = None
    return events, {"baselineVolts": baseline, "cutoffVolts": cutoff,
                    "minimumPeakVolts": MIN_PULSE_PEAK_VOLTS}


def fit_triangle(rows, event, increment, other_pulses=(), differential_rows=None):
    inner = max(0.5e-6, 5 * increment)
    outer = max(3e-6, inner + 20 * increment)
    clean = [(index, time - event["timeSeconds"], voltage) for index, (time, voltage) in enumerate(rows)
             if inner <= abs(time - event["timeSeconds"]) <= outer
             and all(abs(time - pulse["timeSeconds"]) > inner for pulse in other_pulses
                     if pulse is not event)]
    before = sum(dt < 0 for _, dt, _ in clean)
    if min(before, len(clean) - before) < 10:
        raise ValueError("Too few clean CH1/CH2 points on each side of pulse")
    def line_fit(pairs):
        xs, ys = zip(*pairs)
        xm, ym = statistics.mean(xs), statistics.mean(ys)
        denominator = sum((x - xm) ** 2 for x in xs)
        slope = sum((x - xm) * (y - ym) for x, y in pairs) / denominator
        intercept = ym - slope * xm
        residual = math.sqrt(sum((y - intercept - slope * x) ** 2 for x, y in pairs) / (len(pairs) - 2))
        return intercept, slope, residual
    intercept, slope, residual = line_fit([(dt, voltage) for _, dt, voltage in clean])
    differential, differential_slope, differential_residual = line_fit(
        [(dt, differential_rows[index][1]) for index, dt, _ in clean])
    event.update(triangleVolts=intercept, triangleSlopeVoltsPerSecond=slope,
                 differentialVolts=differential,
                 ch1Volts=differential + intercept,
                 ch2Volts=intercept,
                 differentialSlopeVoltsPerSecond=differential_slope,
                 fitResidualMillivolts=residual * 1000,
                 differentialFitResidualMillivolts=differential_residual * 1000,
                 fitSamples=len(clean))
    return {"excludeSeconds": inner, "windowSeconds": outer}


def _differences(events, target):
    lower, upper = target * (1 - TOLERANCE_PERCENT / 100), target * (1 + TOLERANCE_PERCENT / 100)
    rows = []
    for first, second in zip(events, events[1:]):
        single_ended = (first["triangleVolts"] - second["triangleVolts"]) * 1000
        signed = (first["differentialVolts"] - second["differentialVolts"]) * 1000
        magnitude = abs(signed)
        rows.append({"firstChannel": first["channel"], "secondChannel": second["channel"],
                     "singleEndedFirstMinusSecondMillivolts": single_ended,
                     "firstMinusSecondMillivolts": signed, "magnitudeMillivolts": magnitude,
                     "relativeErrorPercent": (magnitude / target - 1) * 100,
                     "pass": lower <= magnitude <= upper})
    return rows


def _directional_steps(differences, target):
    """Voltage change from the preceding opposite output pulse to each trigger.

    The first pulse in a capture has no preceding trigger, so its level is not
    an independently measured upper or lower threshold step.
    """
    result = {}
    for channel in (3, 4):
        rows = [row for row in differences if row["secondChannel"] == channel]
        if rows:
            result[f"CH{channel}"] = {
                "count": len(rows),
                "meanStepMillivolts": statistics.mean(row["magnitudeMillivolts"] for row in rows),
                "meanAbsoluteErrorPercent": statistics.mean(
                    abs(row["magnitudeMillivolts"] / target - 1) * 100 for row in rows),
            }
    return result


def _trigger_averages(events):
    """Separate upper/lower pulses by measured CH1-CH2 level."""
    by_channel = {channel: [event["differentialVolts"] for event in events
                            if event["channel"] == channel] for channel in (3, 4)}
    if not all(by_channel.values()):
        return None
    means = {channel: statistics.mean(values) for channel, values in by_channel.items()}
    upper_channel = max(means, key=means.get)
    lower_channel = min(means, key=means.get)
    if means[upper_channel] <= means[lower_channel]:
        return None
    upper, lower = means[upper_channel], means[lower_channel]
    return {"upper": {"channel": upper_channel, "count": len(by_channel[upper_channel]),
                       "meanDifferentialMillivolts": 1000 * upper},
            "lower": {"channel": lower_channel, "count": len(by_channel[lower_channel]),
                       "meanDifferentialMillivolts": 1000 * lower},
            "meanThresholdSpanMillivolts": 1000 * (upper - lower)}


def event_groups(events, half_period_seconds=None, target_mv=None):
    """Group nearby same-output candidates without trusting local CH2 slope.

    Switching spikes and triangle turns can reverse the fitted local slope.
    The output channel and measured half-period identify candidate runs.
    """
    groups = []
    for event in events:
        same_output = bool(groups and event["channel"] == groups[-1][0]["channel"])
        within_half = (half_period_seconds is None or
                       event["timeSeconds"] - groups[-1][0]["timeSeconds"] <= half_period_seconds) if groups else False
        if not (same_output and within_half):
            groups.append([event])
        else:
            groups[-1].append(event)
    return groups


def triangle_half_period(rows):
    """Estimate the half-period from CH2 extrema, without generator settings."""
    if len(rows) < 100:
        return None
    bins = min(500, max(40, len(rows) // 50))
    width = max(1, len(rows) // bins)
    smoothed = []
    for start in range(0, len(rows), width):
        window = rows[start:start + width]
        if window:
            smoothed.append((statistics.mean(t for t, _ in window),
                             statistics.median(v for _, v in window)))
    if len(smoothed) < 15:
        return None
    amplitude = max(v for _, v in smoothed) - min(v for _, v in smoothed)
    if amplitude <= 0:
        return None
    turns = []
    for index in range(2, len(smoothed) - 2):
        before = smoothed[index][1] - smoothed[index - 2][1]
        after = smoothed[index + 2][1] - smoothed[index][1]
        if before * after < 0 and min(abs(before), abs(after)) > amplitude * 0.02:
            if not turns or index - turns[-1] > 3:
                turns.append(index)
    gaps = [smoothed[right][0] - smoothed[left][0]
            for left, right in zip(turns, turns[1:])]
    if not gaps:
        return None
    half_period = statistics.median(gaps)
    return half_period if half_period > 0 else None


def assess_event_groups(groups, target):
    if any(len(group) >= 3 for group in groups):
        return "fail", 0, None, "Three pulses in one triangle half-cycle are abnormal."
    if any(len({event["channel"] for event in group}) != 1 for group in groups):
        return "fail", 0, None, "Both output types pulsed in one triangle half-cycle."
    if any(groups[index][0]["channel"] == groups[index + 1][0]["channel"]
           for index in range(len(groups) - 1)):
        return "fail", 0, None, "Output type did not alternate between triangle half-cycles."
    if len(groups) < 2:
        return "fail", 0, None, "The other output never pulsed in this record."
    count, selected, _ = select_event_sequence(groups, target)
    if count > 1:
        return "inconclusive", count, selected, "Multiple pulse choices meet both directional 30% limits; the true trigger is ambiguous."
    if count == 1:
        return "pass", count, selected, ""
    return ("fail", 0, selected,
            "No complete alternating sequence meets both directional 30% limits. Shown choice is diagnostic, not a confirmed trigger.")


def select_event_sequence(groups, target):
    """Check upper and lower transition errors independently, without cancellation."""
    if not groups:
        return 0, None, []
    limits = {channel: sum(group[0]["channel"] == channel for group in groups[1:])
              * TOLERANCE_PERCENT / 100 for channel in (3, 4)}
    if not all(limits.values()):
        return 0, None, []
    successes = []
    best = None
    visited = 0

    def search(index, path, errors):
        nonlocal best, visited
        visited += 1
        if visited > MAX_SEQUENCE_SEARCH_NODES:
            raise ValueError("Too many pulse combinations to assess safely; review the candidate pulses.")
        if index == len(groups):
            score = max(errors[ch] / limits[ch] for ch in (3, 4))
            if best is None or score < best[0]:
                best = (score, path)
            if all(errors[ch] <= limits[ch] + 1e-12 for ch in (3, 4)):
                successes.append(path)
            return len(successes) >= 2
        for event in groups[index]:
            next_errors = errors.copy()
            if path:
                step = abs(path[-1]["differentialVolts"] - event["differentialVolts"]) * 1000
                next_errors[event["channel"]] += abs(step - target) / target
            # Once either direction exceeds its full-run budget, no extension
            # can make that path pass. Keep a diagnostic path separately below.
            if all(next_errors[ch] <= limits[ch] + 1e-12 for ch in (3, 4)):
                if search(index + 1, path + [event], next_errors):
                    return True
        return False

    search(0, [], {3: 0.0, 4: 0.0})
    if successes:
        return min(2, len(successes)), successes[0], []
    return 0, closest_event_sequence(groups, target), []


def closest_event_sequence(groups, target):
    """Show the lowest total-error path only when no passing path exists."""
    states = [(0.0, [event]) for event in groups[0]]
    for group in groups[1:]:
        next_states = []
        for event in group:
            choices = []
            for error, path in states:
                step = abs(path[-1]["differentialVolts"] - event["differentialVolts"]) * 1000
                choices.append((error + abs(step - target) / target, path + [event]))
            next_states.append(min(choices, key=lambda item: item[0]))
        states = next_states
    return min(states, key=lambda item: item[0])[1]


def analyze_capture(directory, base_name):
    target = recorded_threshold_mv(base_name)
    result = {"status": "not-assessed", "thresholdMillivolts": target,
              "tolerancePercent": TOLERANCE_PERCENT, "source": "CH1/CH2/CH3/CH4 CSV",
              "thresholdSource": "run-folder-name",
              "voltageBasis": "measured-CH1-minus-CH2",
              "commonModeSource": "mean-of-measured-CH1-CH2",
              "commonModeVolts": None,
              "events": [], "differences": []}
    if target is None:
        result["reason"] = "The saved run folder must start with a positive decimal mV threshold followed by _trial."
        return result
    try:
        root = Path(directory)
        data = {ch: read_csv(root / f"{base_name}_CH{ch}.csv") for ch in (1, 2, 3, 4)}
        points = len(data[2])
        if points > 200_000:
            result.update(status="inconclusive", reason="Automatic assessment supports up to 200,000 points per channel.")
            return result
        increment = statistics.median(data[2][index][0] - data[2][index - 1][0]
                                      for index in range(1, min(points, 1001)))
        if increment <= 0 or any(len(data[channel]) != points or
                                  abs(data[channel][0][0] - data[2][0][0]) > increment / 4 or
                                  abs(data[channel][-1][0] - data[2][-1][0]) > increment / 4
                                  for channel in (1, 3, 4)):
            raise ValueError("CH1, CH2, CH3 and CH4 CSV time axes do not align")
        result["sampleCount"] = points
        result["sampleIntervalSeconds"] = increment
        differential_rows = [(ch1[0], ch1[1] - ch2[1])
                             for ch1, ch2 in zip(data[1], data[2])]
        result["commonModeVolts"] = statistics.mean(
            (ch1[1] + ch2[1]) / 2 for ch1, ch2 in zip(data[1], data[2]))
        ch1_span = max(voltage for _, voltage in data[1]) - min(voltage for _, voltage in data[1])
        ch2_span = max(voltage for _, voltage in data[2]) - min(voltage for _, voltage in data[2])
        result["inputSpansVolts"] = {"CH1": ch1_span, "CH2": ch2_span}
        if ch2_span > 0.01 and ch1_span < ch2_span * 0.1:
            result.update(status="inconclusive", reason="CH1 waveform is nearly flat relative to CH2; check the new probe and reacquire all four channels.")
            return result
        found = [pulse_events(data[ch], ch) for ch in (3, 4)]
        events = sorted(found[0][0] + found[1][0], key=lambda event: event["timeSeconds"])
        result.update(events=events, detection={"CH3": found[0][1], "CH4": found[1][1]})
        result["displayWindow"] = display_window_counts(root, base_name, data[2], events)
        if len(events) < 2:
            result.update(status="inconclusive", reason="At least two recorded pulses are needed for a voltage step.")
            return result
        # Narrow outputs may occupy only one 10 MSa/s sample. A >3 V peak,
        # alternating output channels and the CH2 differential steps are
        # checked together; pulse width alone is not a veto.
        # A RAW-memory edge pulse may be outside the displayed four cycles and
        # have no clean samples on both sides. Fit the assessment window only;
        # keep all detected RAW events in result["events"] for audit.
        display = result["displayWindow"]
        eligible = ([event for event in events
                     if display["startSeconds"] <= event["timeSeconds"] <= display["endSeconds"]]
                    if display else events)
        fitted = []
        for event in eligible:
            try:
                result["fit"] = fit_triangle(data[2], event, increment, eligible, differential_rows)
                fitted.append(event)
            except ValueError:
                event["fitRejected"] = True
        if len(fitted) != len(eligible):
            result["triggerAverages"] = _trigger_averages(fitted)
            result["averageSource"] = "fitted-candidates"
            result.update(status="inconclusive", reason="Some pulse times lack clean CH2 data for voltage fitting.")
            return result
        lower, upper = target * (1 - TOLERANCE_PERCENT / 100), target * (1 + TOLERANCE_PERCENT / 100)
        result["acceptableRangeMillivolts"] = [lower, upper]
        half_period = triangle_half_period(data[2])
        result["csvHalfPeriodSeconds"] = half_period
        # RAW memory may extend well beyond the ten-division screen. The user
        # judges the four cycles on screen, so keep every CSV event for audit
        # but assess only events inside the saved main-timebase window.
        assessed = fitted
        result["assessedEventCount"] = len(assessed)
        result["assessmentWindow"] = "saved-display" if display else "full-csv"
        result["triggerAverages"] = _trigger_averages(assessed)
        result["averageSource"] = "fitted-candidates"
        if len(assessed) < 2:
            result.update(status="inconclusive", reason="Fewer than two pulses in the saved display window.")
            return result
        groups = event_groups(assessed, half_period, target)
        result["groupSizes"] = [len(group) for group in groups]
        result["groupChannels"] = [group[0]["channel"] for group in groups]
        if len(groups) > 10000:
            result.update(status="inconclusive", reason="Too many half-cycle groups to assess safely.")
            return result
        status, count, selected, reason = assess_event_groups(groups, target)
        result["passingCandidateCount"] = count
        result["candidateCount"] = math.prod(len(group) for group in groups)
        if selected:
            result["selectedEvents"] = [events.index(event) for event in selected]
            result["rejectedEvents"] = [events.index(event) for event in assessed if event not in selected]
            result["differences"] = _differences(selected, target)
            result["directionalSteps"] = _directional_steps(result["differences"], target)
            result["directionalThresholdBasis"] = "CH1-minus-CH2 change from preceding opposite pulse"
            result["meanStepMillivolts"] = statistics.mean(
                step["magnitudeMillivolts"] for step in result["differences"])
            result["meanAbsoluteErrorPercent"] = statistics.mean(
                abs(step["relativeErrorPercent"]) for step in result["differences"])
            if count == 1:
                result["triggerAverages"] = _trigger_averages(selected)
            if count > 1:
                result["triggerAverages"] = None
            result["averageSource"] = "selected-triggers" if count == 1 else "fitted-candidates"
            result["selectionBasis"] = "confirmed" if count == 1 else "diagnostic-only" if count == 0 else "ambiguous"
        result["status"] = status
        if reason:
            result["reason"] = reason
    except (OSError, ValueError, KeyError, TypeError, ZeroDivisionError) as error:
        reason = str(error) or type(error).__name__
        if isinstance(error, FileNotFoundError) and "_CH1.csv" in reason:
            reason = "CH1 CSV is missing; reacquire all four channels"
        result.update(status="inconclusive", reason=reason)
    return result
