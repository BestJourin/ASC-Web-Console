"""Generator sweep plans and sampled-window pulse qualification.

Verdicts describe simultaneous P/N/UP/DOWN records under explicit, editable
criteria. A missing or under-resolved input record cannot establish pulse loss.
"""
from __future__ import annotations

from decimal import Decimal
import math

from asc_test.analysis.quiet_noise_analysis import analyze_quiet_waveforms
from asc_test.analysis.working_signal_analysis import _rising_points

MAX_POINTS = 500
FAILURE_VERDICTS = frozenset(("no-pulses", "abnormal"))


def _number(value, name, minimum, maximum):
    if (type(value) not in (int, float) or not math.isfinite(value)
            or not minimum <= value <= maximum):
        raise ValueError(f"{name} must be a finite number in {minimum:g}..{maximum:g}")
    return float(value)


def _integer(value, name, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be an integer in {minimum}..{maximum}")
    return value


def _plan(settings):
    if settings["spacing"] == "custom":
        return list(settings["values"])
    start, end = (Decimal(str(settings[key])) for key in ("start", "end"))
    direction = Decimal(1 if end >= start else -1)
    current = start
    values = [float(start)]
    step = Decimal(str(settings.get("step", 1)))
    factor = Decimal(1) + Decimal(str(settings.get("percent", 10))) / 100
    while current != end:
        following = (current + direction * step if settings["spacing"] == "linear"
                     else current * factor if direction > 0 else current / factor)
        if direction * (following - end) >= 0:
            following = end
        if float(following) == values[-1]:
            raise ValueError("Sweep step is too small to produce distinct generator values")
        values.append(float(following))
        if len(values) > MAX_POINTS:
            raise ValueError(f"Sweep exceeds {MAX_POINTS} points; increase the step or reduce the range")
        current = following
    return values


def validate_settings(value):
    """Validate the complete run definition before any instrument is changed."""
    if not isinstance(value, dict):
        raise ValueError("Missing generator sweep settings")
    axis = value.get("axis", "amplitude")
    spacing = value.get("spacing", "linear")
    if axis not in ("amplitude", "frequency"):
        raise ValueError("Sweep axis must be amplitude or frequency")
    if spacing not in ("linear", "percent", "custom"):
        raise ValueError("Sweep spacing must be linear, percent or custom")
    low, high = (.001, 20) if axis == "amplitude" else (1, 50_000_000)
    settings = {"axis": axis, "spacing": spacing}
    if spacing == "custom":
        values = value.get("values")
        if not isinstance(values, list) or not 1 <= len(values) <= MAX_POINTS:
            raise ValueError(f"Custom sweep needs 1..{MAX_POINTS} values")
        settings["values"] = [_number(item, "Custom sweep value", low, high) for item in values]
    else:
        for key in ("start", "end"):
            settings[key] = _number(value.get(key), key, low, high)
        if spacing == "linear":
            settings["step"] = _number(value.get("step"), "step", 1e-12, high)
        else:
            settings["percent"] = _number(value.get("percent"), "percent", 1e-9, 10_000)
    numeric_defaults = {
        "fixedFrequencyHz": (1000, 1, 50_000_000),
        "fixedAmplitudeVpp": (1, .001, 20),
        "settleSeconds": (.3, 0, 30),
        "maxWrongDirectionFraction": (.05, 0, 1),
        "maxShortPulseFraction": (.05, 0, 1),
        "minCountRatio": (.8, 0, 1),
        "eventHighVolts": (2.5, -1000, 1000),
        "eventLowVolts": (1, -1000, 1000),
        "minPulseWidthNs": (100, 1, 1_000_000),
    }
    for name, (default, minimum, maximum) in numeric_defaults.items():
        settings[name] = _number(value.get(name, default), name, minimum, maximum)
    integer_defaults = {
        "cycles": (4, 2, 100), "repeats": (2, 1, 5),
        "failureConfirmations": (2, 1, 5),
        "minEventsPerDirection": (1, 1, 1_000_000),
        "minPointsPerPulse": (8, 2, 100),
    }
    for name, (default, minimum, maximum) in integer_defaults.items():
        settings[name] = _integer(value.get(name, default), name, minimum, maximum)
    stop = value.get("stopOnFailure", True)
    if type(stop) is not bool:
        raise ValueError("stopOnFailure must be true or false")
    settings["stopOnFailure"] = stop
    if settings["eventLowVolts"] >= settings["eventHighVolts"]:
        raise ValueError("Pulse re-arm threshold must be below the rising threshold")
    _plan(settings)
    return settings


def build_plan(settings):
    """Return ordered setpoints, including the exact end value once."""
    return _plan(validate_settings(settings))


def _fundamental_fraction(values, period_samples, vpp):
    # Resolve the waveform within each period even in a very long RAW record.
    # A stride based only on record length can alias to one sample per period.
    stride = max(1, int(period_samples // 256))
    stop = min(len(values), math.ceil(period_samples * 8) + 1)
    indices = range(0, stop, stride)
    mean = math.fsum(values[index] for index in indices) / len(indices)
    omega = 2 * math.pi / period_samples
    cosine = math.fsum((values[index] - mean) * math.cos(index * omega) for index in indices)
    sine = math.fsum((values[index] - mean) * math.sin(index * omega) for index in indices)
    return 2 * math.hypot(cosine, sine) / len(indices) / vpp


def _directions(differential, points, period_samples, polarity, vpp):
    radius = max(2, int(period_samples * .01))
    wrong = ambiguous = 0
    for point in points:
        center = round(point)
        left = max(0, center - radius)
        right = min(len(differential) - 1, center + radius)
        change = differential[right] - differential[left]
        if abs(change) <= vpp * .001:
            ambiguous += 1
        elif change * polarity < 0:
            wrong += 1
    classified = len(points) - ambiguous
    return {"classifiedCount": classified, "wrongCount": wrong,
            "ambiguousCount": ambiguous,
            "wrongFraction": wrong / classified if classified else None}


def assess_point(traces, interval, frequency_hz, settings, reference_density=None, capture_metadata=None):
    """Classify one saved triangle-input record using the frozen run criteria."""
    settings = validate_settings(settings)
    frequency = _number(frequency_hz, "Actual frequency Hz", 1, 50_000_000)
    interval = _number(interval, "RAW sample interval", 1e-15, 10)
    analysis = analyze_quiet_waveforms(traces, interval,
        event_high_volts=settings["eventHighVolts"], event_low_volts=settings["eventLowVolts"],
        minimum_pulse_width_seconds=settings["minPulseWidthNs"] * 1e-9,
        minimum_points_per_pulse=settings["minPointsPerPulse"])
    if reference_density is not None:
        if not isinstance(reference_density, dict):
            raise ValueError("Reference event density must contain up and down")
        reference_density = {direction: _number(reference_density.get(direction),
            f"Reference {direction} events per cycle", 1e-15, 1e12) for direction in ("up", "down")}
    metadata = capture_metadata or {}
    duration = analysis["timing"]["observationDurationSeconds"]
    cycles = duration * frequency
    period_samples = 1 / (frequency * interval)
    differential = [float(p) - float(n) for p, n in zip(traces[1], traces[2])]
    vpp = analysis["signals"]["differential"]["rawVppVolts"]
    high, low = settings["eventHighVolts"], settings["eventLowVolts"]
    directions = {direction: _directions(differential, _rising_points(traces[channel], high, low),
                   period_samples, polarity, vpp)
                  for direction, channel, polarity in (("up", 3, 1), ("down", 4, -1))}
    density = {direction: analysis[direction]["qualifiedPulseCount"] / cycles
               for direction in ("up", "down")}
    ratios = ({direction: density[direction] / reference_density[direction]
               for direction in ("up", "down")} if reference_density is not None else None)
    unresolved = []
    if cycles + frequency * interval + 1e-9 < settings["cycles"]:
        unresolved.append("RAW record does not cover the requested number of input periods")
    if period_samples < 128:
        unresolved.append("Fewer than 128 real RAW samples per input period")
    if not analysis["resolution"]["sampleSpacingAdequate"]:
        unresolved.append("RAW sample spacing cannot resolve the declared minimum pulse width")
    mode = str(metadata.get("acquisitionType", "")).strip().upper()
    if mode not in ("NORM", "NORMAL") and (mode or metadata.get("scopeModeNormal") is not True):
        unresolved.append("Normal oscilloscope acquisition mode is not verified")
    if metadata.get("inputClipped") or any(channel in (1, 2, "1", "2")
                                               for channel in metadata.get("clippedChannels", [])):
        unresolved.append("P/N input clips the scope range; input and pulse-loss classification are unresolved")
    fundamental_fraction = _fundamental_fraction(differential, period_samples, vpp) if vpp > 0 else 0
    if vpp <= 0 or fundamental_fraction < .1:
        unresolved.append("A periodic P-minus-N input at the actual generator frequency is not resolved")
    failures = []
    for direction in ("up", "down"):
        pulse = analysis[direction]
        if not pulse["everArmedLow"]:
            failures.append(f"{direction.upper()} output never reaches the low re-arm level")
        if pulse["qualifiedPulseCount"] < settings["minEventsPerDirection"]:
            failures.append(f"{direction.upper()} qualified pulse count is below the configured minimum")
        fraction = pulse["shortPulseCount"] / pulse["completePulseCount"] if pulse["completePulseCount"] else 0
        if fraction > settings["maxShortPulseFraction"]:
            failures.append(f"{direction.upper()} short-pulse fraction exceeds the configured maximum")
        check = directions[direction]
        if pulse["eventCount"] and not check["classifiedCount"]:
            unresolved.append(f"Input slope around {direction.upper()} events is unresolved")
        if check["wrongFraction"] is not None and check["wrongFraction"] > settings["maxWrongDirectionFraction"]:
            failures.append(f"{direction.upper()} wrong-direction fraction exceeds the configured maximum")
        if (settings["axis"] == "frequency" and ratios is not None
                and ratios[direction] < settings["minCountRatio"]):
            failures.append(f"{direction.upper()} qualified events per input cycle dropped below the reference ratio")
    no_pulses = all(analysis[direction]["eventCount"] == 0
                    and analysis[direction]["maxVolts"] <= low for direction in ("up", "down"))
    verdict = "unresolved" if unresolved else "no-pulses" if no_pulses else "abnormal" if failures else "normal"
    baseline = reference_density or (dict(density) if verdict == "normal" else None)
    return {"verdict": verdict, "reasons": unresolved + failures,
            "upCount": analysis["up"]["eventCount"], "downCount": analysis["down"]["eventCount"],
            "qualifiedUpCount": analysis["up"]["qualifiedPulseCount"],
            "qualifiedDownCount": analysis["down"]["qualifiedPulseCount"],
            "differentialVpp": vpp, "commonModeVolts": analysis["signals"]["commonMode"]["meanVolts"],
            "cyclesObserved": cycles, "sampleRate": 1 / interval,
            "directionChecks": directions, "density": density, "countRatios": ratios,
            "referenceDensity": baseline, "inputFundamentalFractionOfVpp": fundamental_fraction,
            "analysis": analysis}


def summarize_results(points, settings):
    """Describe observed transitions without assuming a monotonic device limit."""
    settings = validate_settings(settings)
    rows = list(points)
    def compact(row):
        return {key: row.get(key) for key in ("index", "value", "verdict")} if row else None
    normal = [row for row in rows if row.get("verdict") == "normal"]
    failures = [row for row in rows if row.get("verdict") in FAILURE_VERDICTS]
    first_failure_position = next((index for index, row in enumerate(rows)
                                   if row.get("verdict") in FAILURE_VERDICTS), None)
    prior = rows[first_failure_position - 1] if first_failure_position else None
    bracket = ([prior["value"], failures[0]["value"]]
               if prior and prior.get("verdict") == "normal" else None)
    transitions = [{"from": compact(left), "to": compact(right)}
                   for left, right in zip(rows, rows[1:]) if left.get("verdict") != right.get("verdict")]
    return {"scannedPoints": len(rows), "plannedPoints": len(_plan(settings)),
            "normalPoints": len(normal), "failurePoints": len(failures),
            "unresolvedPoints": sum(row.get("verdict") == "unresolved" for row in rows),
            "lastNormal": compact(normal[-1]) if normal else None,
            "firstFailure": compact(failures[0]) if failures else None,
            "boundary": {"lastNormal": compact(prior) if prior and prior.get("verdict") == "normal" else None,
                         "firstFailure": compact(failures[0]) if failures else None, "bracket": bracket},
            "transitions": transitions,
            "hasRecovery": (first_failure_position is not None
                and any(row.get("verdict") == "normal" for row in rows[first_failure_position + 1:]))}
