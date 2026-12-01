"""Estimate input-referred T06 steps from the measured differential ramps."""

import math
import statistics


EVENT_THRESHOLD_VOLTS = 2.5
PULSE_GUARD_SECONDS = 400e-9
PULSE_GUARD_GAP_FRACTION = 0.20
LOCAL_MEAN_SIDE_SECONDS = 20e-9
MIN_LOCAL_SIDE_SAMPLES = 4
LOCAL_CROSS_CHECK_RELATIVE_TOLERANCE = 0.10
TURN_GUARD_FRACTION = 0.04
MIN_FIT_SAMPLES = 8
MAX_RESIDUAL_FRACTION = 0.05


def rising_crossings(output):
    for index in range(1, len(output)):
        left, right = output[index - 1], output[index]
        if left < EVENT_THRESHOLD_VOLTS <= right:
            fraction = (EVENT_THRESHOLD_VOLTS - left) / (right - left)
            yield index - 1 + fraction


def triangle_peak_phase(differential, radians_per_sample):
    # Use the input's fundamental to locate the alternating rising/falling ramps.
    stride = max(1, len(differential) // 2048)
    mean = statistics.fmean(differential)
    cosine = sine = 0.0
    for index in range(0, len(differential), stride):
        angle = radians_per_sample * index
        value = differential[index] - mean
        cosine += value * math.cos(angle)
        sine += value * math.sin(angle)
    return math.atan2(sine, cosine)


def event_guard_points(events, interval):
    """Keep guard windows from consuming an entire dense train of events.

    Each edge retains the old 400 ns guard when there is enough room. At high
    event rates, cap its radius to 20% of its nearest distinct neighbor's gap.
    Thus two neighboring guards together cover at most 40% of that gap before
    sample rounding. A minimum of one raw sample is still excluded per side.
    """
    distinct_points = sorted({point for point, _ in events})
    guards = {}
    for index, point in enumerate(distinct_points):
        gaps = []
        if index:
            gaps.append(point - distinct_points[index - 1])
        if index + 1 < len(distinct_points):
            gaps.append(distinct_points[index + 1] - point)
        cap = PULSE_GUARD_SECONDS / interval
        if gaps:
            cap = min(cap, PULSE_GUARD_GAP_FRACTION * min(gaps))
        guards[point] = max(1, cap)
    return [guards[point] for point, _ in events]


def fit_ramps(differential, events, half_period_points, peak_point, interval, guards=None):
    size = len(differential)
    clean = bytearray(b"\x01") * size
    if guards is None:
        guards = event_guard_points(events, interval)
    for (point, _), guard in zip(events, guards):
        start = max(0, math.ceil(point - guard))
        stop = min(size, math.floor(point + guard) + 1)
        clean[start:stop] = bytes(stop - start)

    first_ramp = math.floor(-peak_point / half_period_points)
    last_ramp = math.floor((size - 1 - peak_point) / half_period_points)
    fits = {}
    diagnostics = []
    for ramp in range(first_ramp, last_ramp + 1):
        start = max(0, math.ceil(peak_point + (ramp + TURN_GUARD_FRACTION) * half_period_points))
        stop = min(size, math.ceil(peak_point + (ramp + 1 - TURN_GUARD_FRACTION) * half_period_points))
        points = [point for point in range(start, stop) if clean[point]]
        rising = bool(ramp % 2)
        details = {"rampIndex": ramp, "direction": "up" if rising else "down", "sampleCount": len(points),
                   "startSample": start, "endSampleExclusive": stop}
        diagnostics.append(details)
        if len(points) < MIN_FIT_SAMPLES or points[-1] - points[0] < (stop - start - 1) / 2:
            details["status"] = "insufficient-coverage"
            continue

        voltages = [differential[point] for point in points]
        slope, intercept = statistics.linear_regression(points, voltages)
        rms = math.sqrt(statistics.fmean((voltage - (slope * point + intercept)) ** 2
                                        for point, voltage in zip(points, voltages)))
        details.update(slopeMillivoltsPerMicrosecond=slope * 1e-3 / interval,
                       residualRmsMillivolts=rms * 1000,
                       slopeVoltsPerSample=slope, interceptVolts=intercept)
        if slope == 0 or (slope > 0) != rising or rms > MAX_RESIDUAL_FRACTION * abs(slope) * (points[-1] - points[0]):
            details["status"] = "unusable-fit"
            continue
        details["status"] = "ok"
        fits[ramp] = slope, intercept
    return fits, diagnostics


class LocalEventMeans:
    """Integrate the piecewise-linear raw trace without inventing samples.

    Interpolated integration boundaries avoid a half-sample voltage bias from
    rounding the edge time to an integer sample. A window is usable only when
    each side contains at least four actual sample intervals.
    """

    def __init__(self, differential, interval):
        self.voltages = differential
        self.side_points = LOCAL_MEAN_SIDE_SECONDS / interval
        self.integral = [0.0]
        total = 0.0
        for left, right in zip(differential, differential[1:]):
            total += (left + right) / 2
            self.integral.append(total)

    def integral_at(self, point):
        index = math.floor(point)
        fraction = point - index
        if not fraction:
            return self.integral[index]
        left, right = self.voltages[index], self.voltages[index + 1]
        return self.integral[index] + left * fraction + (right - left) * fraction * fraction / 2

    def read(self, point, ramp, half_period_points, peak_point):
        if self.side_points + 1e-9 < MIN_LOCAL_SIDE_SAMPLES:
            return {"status": "insufficient-time-resolution"}
        first, last = point - self.side_points, point + self.side_points
        if first < 0 or last > len(self.voltages) - 1:
            return {"status": "incomplete-window"}
        ramp_start = peak_point + ramp * half_period_points
        ramp_stop = ramp_start + half_period_points
        if first < ramp_start or last >= ramp_stop:
            return {"status": "crosses-ramp-turn"}
        before = (self.integral_at(point) - self.integral_at(first)) / self.side_points
        after = (self.integral_at(last) - self.integral_at(point)) / self.side_points
        return {"status": "ok", "beforeMeanMillivolts": before * 1000,
                "afterMeanMillivolts": after * 1000,
                "eventInputMillivolts": (before + after) * 500}


def step_pairs(events, value_key):
    """Only the immediately preceding event can be the held-input reference."""
    same, opposite = {3: [], 4: []}, {3: [], 4: []}
    previous = None
    for event in events:
        channel, ramp = event["channel"], event["rampIndex"]
        volts = event.get(value_key)
        if volts is not None and previous is not None:
            last_volts = previous.get(value_key)
            if last_volts is not None:
                pairing = None
                if channel == previous["channel"] and ramp == previous["rampIndex"]:
                    pairing = "same-direction"
                elif channel != previous["channel"] and ramp == previous["rampIndex"] + 1:
                    pairing = "opposite-direction"
                step = volts - last_volts if channel == 3 else last_volts - volts
                if pairing and event["samplePoint"] > previous["samplePoint"] and step > 0:
                    target = same if pairing == "same-direction" else opposite
                    target[channel].append({"previousEventIndex": previous["eventIndex"],
                                            "eventIndex": event["eventIndex"],
                                            "previousInputMillivolts": last_volts,
                                            "inputMillivolts": volts,
                                            "stepMillivolts": step,
                                            "intervalSeconds": event["timeSeconds"] - previous["timeSeconds"]})
        # An unusable/wrong-direction event must not be silently skipped.
        previous = event
    return same, opposite


def direction_summary(channel, events, same, opposite, value_key):
    selected = same[channel] or opposite[channel]
    pairing = "same-direction" if same[channel] else "opposite-direction" if opposite[channel] else None
    levels = [event[value_key] for event in events if event["channel"] == channel and event.get(value_key) is not None]
    values = [pair["stepMillivolts"] for pair in selected]
    count = sum(event["channel"] == channel for event in events)
    reason = None if values else "no-events" if not count else "no-valid-event-voltages" if not levels else "no-eligible-pairs"
    return {"eventCount": count, "eligibleEventCount": len(levels), "count": len(values), "pairing": pairing,
            "meanMillivolts": statistics.fmean(values) if values else None,
            "stdDevMillivolts": statistics.stdev(values) if len(values) > 1 else None,
            "meanEventInputMillivolts": statistics.fmean(levels) if levels else None,
            "reason": reason, "steps": selected}


def assess_threshold(differential, up_output, down_output, interval, frequency):
    if (not math.isfinite(interval) or interval <= 0 or not math.isfinite(frequency) or frequency <= 0
            or len(differential) < 2 or len(up_output) != len(differential) or len(down_output) != len(differential)):
        raise ValueError("T06 assessment needs aligned traces, a positive sample interval and frequency")
    half_period_points = 1 / (2 * frequency * interval)
    radians_per_sample = math.pi / half_period_points
    peak_point = triangle_peak_phase(differential, radians_per_sample) / radians_per_sample
    events = sorted((point, channel)
                    for channel, output in ((3, up_output), (4, down_output))
                    for point in rising_crossings(output))
    guards = event_guard_points(events, interval)
    fits, diagnostics = fit_ramps(differential, events, half_period_points, peak_point, interval, guards)
    local_means = LocalEventMeans(differential, interval)
    event_records = []
    for index, ((point, channel), guard) in enumerate(zip(events, guards)):
        ramp = math.floor((point - peak_point) / half_period_points)
        direction_matches = bool(ramp % 2) == (channel == 3)
        record = {"eventIndex": index, "channel": channel, "samplePoint": point,
                  "timeSeconds": point * interval, "rampIndex": ramp,
                  "pulseGuardSeconds": guard * interval, "directionMatchesRamp": direction_matches,
                  "fitInputMillivolts": None, "localInputMillivolts": None}
        if direction_matches and ramp in fits:
            slope, intercept = fits[ramp]
            record["fitInputMillivolts"] = (slope * point + intercept) * 1000
        record["fitStatus"] = "ok" if record["fitInputMillivolts"] is not None else (
            "wrong-ramp-direction" if not direction_matches else "no-valid-ramp-fit")
        local = local_means.read(point, ramp, half_period_points, peak_point)
        nearby = [abs(point - events[neighbor][0]) * interval
                  for neighbor in (index - 1, index + 1) if 0 <= neighbor < len(events)]
        if local["status"] == "ok" and nearby and min(nearby) <= LOCAL_MEAN_SIDE_SECONDS:
            local = {"status": "window-contains-another-event"}
        record["localMeans"] = local
        if direction_matches and local["status"] == "ok":
            record["localInputMillivolts"] = local["eventInputMillivolts"]
        event_records.append(record)

    same, opposite = step_pairs(event_records, "fitInputMillivolts")
    local_same, local_opposite = step_pairs(event_records, "localInputMillivolts")
    up, down = [direction_summary(channel, event_records, same, opposite, "fitInputMillivolts") for channel in (3, 4)]
    local_summary = {direction: direction_summary(channel, event_records, local_same, local_opposite,
                                                 "localInputMillivolts")
                     for direction, channel in (("up", 3), ("down", 4))}
    for direction, primary in (("up", up), ("down", down)):
        comparison = local_summary[direction]
        left, right = primary["meanMillivolts"], comparison["meanMillivolts"]
        difference = right - left if left is not None and right is not None else None
        comparison["differenceFromFitMillivolts"] = difference
        comparison["comparisonStatus"] = ("unavailable" if difference is None else "consistent"
            if abs(difference) <= LOCAL_CROSS_CHECK_RELATIVE_TOLERANCE * left else "disagreement")
    warnings = []
    for direction, primary in (("up", up), ("down", down)):
        residuals = [fit["residualRmsMillivolts"] for fit in diagnostics
                     if fit["status"] == "ok" and fit["direction"] == direction]
        mean = primary["meanMillivolts"]
        primary["maximumRampResidualRmsMillivolts"] = max(residuals) if residuals else None
        primary["qualityWarnings"] = []
        if mean is not None and residuals and max(residuals) > mean * 0.25:
            primary["qualityWarnings"].append("input-ramp-residual-large-relative-to-step")
        if mean is not None and primary["count"] < 2:
            primary["qualityWarnings"].append("single-eligible-step")
        if local_summary[direction]["comparisonStatus"] == "disagreement":
            primary["qualityWarnings"].append("local-mean-cross-check-disagrees")
        warnings.extend(f"{direction}:{warning}" for warning in primary["qualityWarnings"])
    status = "ok" if up["count"] and down["count"] else "partial" if up["count"] or down["count"] else "insufficient"
    return {"status": status, "eventThresholdVolts": EVENT_THRESHOLD_VOLTS,
            "method": "fitted-ramp-input-steps", "algorithmVersion": 2,
            "quality": "review-required" if warnings else "computed" if status == "ok" else "insufficient",
            "qualityWarnings": warnings, "eventTimeReference": "seconds-from-first-saved-sample",
            "voltageBasis": "CH1-minus-CH2", "pulseGuardSeconds": PULSE_GUARD_SECONDS,
            "pulseGuardPolicy": {"mode": "adaptive-nearest-event-gap", "maximumSeconds": PULSE_GUARD_SECONDS,
                "nearestGapFraction": PULSE_GUARD_GAP_FRACTION, "minimumRawSamplesPerSide": 1,
                "minimumAppliedSeconds": min(guards) * interval if guards else None,
                "maximumAppliedSeconds": max(guards) * interval if guards else None},
            "turnGuardFraction": TURN_GUARD_FRACTION, "rampFits": diagnostics,
            "events": event_records, "up": up, "down": down,
            "localMeanCrossCheck": {"method": "adjacent-event-differences-of-symmetric-local-means",
                "windowSecondsPerSide": LOCAL_MEAN_SIDE_SECONDS, "minimumRawSamplesPerSide": MIN_LOCAL_SIDE_SAMPLES,
                "samplesPerSide": LOCAL_MEAN_SIDE_SECONDS / interval,
                "relativeComparisonTolerance": LOCAL_CROSS_CHECK_RELATIVE_TOLERANCE,
                "eventVoltageFormula": "(mean(input[t-20ns:t])+mean(input[t:t+20ns]))/2",
                "stepFormula": "UP: V(event)-V(previous); DOWN: V(previous)-V(event)",
                **local_summary}}
