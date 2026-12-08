"""Measure input differential fall amplitude to output pulse midpoint."""
import json
import math
import statistics as stats
from pathlib import Path

from asc_test.analysis.pulse_analysis import read_csv


def _cross(t0, v0, t1, v1, level):
    return t0 + (level - v0) * (t1 - t0) / (v1 - v0)


def _stable_windows(values, first, last, width, max_range):
    """Yield robust levels only where a sustained window stays nearly flat."""
    for start in range(first, last - width + 1, max(1, width // 4)):
        window = values[start:start + width]
        level = stats.median(window)
        central = sorted(window)[len(window) // 10:len(window) - len(window) // 10]
        if central[-1] - central[0] <= max_range:
            yield start, level


def analyze_latency(directory, base_name, metadata=None):
    directory = Path(directory)
    if metadata is None:
        metadata = json.loads((directory / f"{base_name}.json").read_text(encoding="utf-8"))
    if metadata.get("complete") is not True or metadata.get("testType") != "latency":
        raise ValueError("Not a complete latency capture")
    if metadata.get("enabledChannels") != [1, 2, 3, 4]:
        raise ValueError("Latency run must contain all four scope channels")
    setup = metadata.get("latencySettings")
    if not isinstance(setup, dict):
        raise ValueError("Latency settings are missing")
    freq, vpp, mv = (setup.get(key) for key in ("frequencyHz", "amplitudeVpp", "thresholdMillivolts"))
    if any(type(x) not in (int, float) or not math.isfinite(x) for x in (freq, vpp, mv)) or freq <= 0 or vpp <= 0:
        raise ValueError("Invalid latency frequency, amplitude, or threshold")
    generator = metadata.get("generator", {})
    selected = next((item for item in generator.get("channels", [])
                     if item.get("channel") == generator.get("selectedChannel")), None)
    if generator.get("status") != "ok" or not selected:
        raise ValueError("Selected generator readback is missing")
    actual_freq, actual_vpp = selected.get("frequencyHz"), selected.get("amplitudeVpp")
    if any(type(x) not in (int, float) or not math.isfinite(x) or x <= 0 for x in (actual_freq, actual_vpp)):
        raise ValueError("Invalid selected generator readback")
    context = {"latencySettings": setup, "generatorChannel": selected,
               "inputDifferential": "CH1-CH2", "outputDifferential": "CH3-CH4"}
    def insufficient(reason):
        return {"status": "insufficient", "reason": reason, **context}
    if abs(actual_freq / freq - 1) > .01 or abs(actual_vpp / vpp - 1) > .01:
        return insufficient("Generator readback differs from entered frequency or Vpp by more than 1%")
    recorded_rate = metadata.get("sampleRate")
    if type(recorded_rate) in (int, float) and math.isfinite(recorded_rate) and recorded_rate > 0:
        context["recordedSampleRate"] = recorded_rate
        if recorded_rate < 40 * freq:
            return insufficient("Sample rate too low: need at least 20 samples per half-period")
    traces = [read_csv(directory / f"{base_name}_CH{ch}.csv", metadata.get("memoryDepth"))
              for ch in (1, 2, 3, 4)]
    n = len(traces[0])
    if any(len(trace) != n for trace in traces):
        return insufficient("Four channel lengths differ")
    times = [row[0] for row in traces[0]]
    dt = stats.median(times[i] - times[i - 1] for i in range(1, min(n, 1001)))
    context["sampleIntervalSeconds"] = dt
    if any(abs(traces[ch][i][0] - times[i]) > .05 * dt
           for ch in (1, 2, 3) for i in (0, n // 2, n - 1)):
        return insufficient("Four channel time axes are not aligned")
    period = 1 / freq
    if dt > period / 40:
        return insufficient("Sample rate too low: need at least 20 samples per half-period")
    context["captureDurationSeconds"] = times[-1] - times[0]
    # A 10,000-point record at 2 GSa/s spans 9,999 intervals, so a nominal
    # five-period 1 MHz record is 0.5 ns shorter than exactly five periods.
    # Judge sufficiency by actual qualified edges below, not this boundary.
    inp = [traces[0][i][1] - traces[1][i][1] for i in range(n)]
    out = [traces[2][i][1] - traces[3][i][1] for i in range(n)]
    sample = sorted(inp[::max(1, n // 20000)])
    low, high = sample[int(.05 * (len(sample) - 1))], sample[int(.95 * (len(sample) - 1))]
    swing, drop = high - low, mv / 1000
    context.update(inputLowVolts=low, inputHighVolts=high, inputSwingVolts=swing)
    if drop <= 0:
        return insufficient("Falling amplitude threshold must be positive")
    if swing <= max(.05, .1 * vpp) or swing < drop:
        return insufficient("Input differential falling swing does not reach the set amplitude threshold")
    half = round(period / (2 * dt))
    starts = []
    midpoint = (high + low) / 2
    stable_width = max(5, min(round(min(20e-9, .1 * period) / dt), max(5, half // 10)))
    for i in range(1, n):
        if inp[i - 1] > midpoint >= inp[i]:
            # Use a sustained quiet high plateau before the edge. An output
            # pulse can couple a short spike into CH1-CH2; neither a raw
            # maximum nor a three-point plateau is a valid input reference.
            margin = max(5, half // 5)
            before_first, before_last = max(0, i - 3 * margin), max(0, i - margin)
            after_first, after_last = min(n, i + margin), min(n, i + 3 * margin)
            before, after = inp[before_first:before_last], inp[after_first:after_last]
            if len(before) < stable_width or len(after) < stable_width:
                continue
            input_flatness = max(.04, .1 * swing)
            high_candidates = list(_stable_windows(
                inp, before_first, before_last, stable_width, input_flatness))
            low_candidates = list(_stable_windows(
                inp, after_first, after_last, stable_width, input_flatness))
            if not high_candidates or not low_candidates:
                continue
            # Take the highest sustained high window, never max(sample).
            high_level = max(value for _, value in high_candidates)
            low_level = min(value for _, value in low_candidates)
            if high_level - low_level < drop or high_level - low_level < .5 * swing:
                continue
            level = high_level - drop
            if not low_level < level < high_level:
                continue
            first = max(1, i - margin)
            last = min(n - 3, i + margin)
            for j in range(first, last + 1):
                if inp[j - 1] > level >= inp[j] and all(value <= level for value in inp[j:j + 3]):
                    t = _cross(times[j - 1], inp[j - 1], times[j], inp[j], level)
                    if not starts or t - starts[-1][0] >= .7 * period:
                        starts.append((t, j, high_level, low_level, level))
                    break
    context["inputFallingCrossings"] = len(starts)
    if len(starts) < 4:
        return insufficient("Fewer than four valid falling input threshold crossings")
    events = []
    for start, index, input_high, input_low, input_level in starts:
        stop = min(n, index + max(3, int(.45 * period / dt)))
        # The preceding opposite-polarity output pulse can occupy much of a
        # half-cycle. Estimate the quiet baseline just before this edge.
        pre = out[max(0, index - max(10, half // 10)):index]
        if len(pre) < 5 or stop - index < 6:
            continue
        baseline = stats.median(pre)
        noise = 1.4826 * stats.median(abs(v - baseline) for v in pre)
        plateaus = []
        plateau_flatness = max(.08, .025 * (max(out[index:stop]) - min(out[index:stop])))
        for j, stable in _stable_windows(
                out, index + 2, stop, stable_width, plateau_flatness):
            window = out[j:j + stable_width]
            delta = abs(stable - baseline)
            if delta >= max(.02, 6 * noise):
                plateaus.append((delta, j, stable))
        if not plateaus:
            continue
        _, peak, stable = max(plateaus)
        midpoint, rising = (baseline + stable) / 2, stable > baseline
        for j in range(index, peak + 1):
            if j < 1:
                continue
            a, b = out[j - 1], out[j]
            crossed = a < midpoint <= b if rising else a > midpoint >= b
            if not crossed:
                continue
            following = out[j:min(stop, j + 3)]
            if len(following) < 3 or not all(v >= midpoint if rising else v <= midpoint for v in following):
                continue
            end = _cross(times[j - 1], a, times[j], b, midpoint)
            if start <= end < start + .45 * period:
                events.append({"inputTimeSeconds": start, "inputHighLevelVolts": input_high,
                               "inputLowLevelVolts": input_low, "inputTriggerLevelVolts": input_level,
                               "outputTimeSeconds": end,
                               "delaySeconds": end - start, "outputBaselineVolts": baseline,
                               "outputStableVolts": stable, "outputHalfLevelVolts": midpoint,
                               "outputPolarity": "positive" if rising else "negative"})
            break
    context["matchedPulses"] = len(events)
    if len(events) < 4:
        return insufficient("Fewer than four reliable output pulses after input crossings")
    delays = [item["delaySeconds"] for item in events]
    center = stats.median(delays)
    mad = stats.median(abs(value - center) for value in delays)
    kept = [item for item in events if abs(item["delaySeconds"] - center) <= max(3 * dt, 5 * mad)]
    if len(kept) < 4:
        return insufficient("Too few consistent input/output pulse pairs")
    delays = [item["delaySeconds"] for item in kept]
    median = stats.median(delays)
    return {"status": "measured", **context, "matchedPulses": len(kept),
            "medianSeconds": median, "meanSeconds": stats.mean(delays),
            "minimumSeconds": min(delays), "maximumSeconds": max(delays),
            "medianAbsoluteDeviationSeconds": stats.median(abs(value - median) for value in delays),
            "events": kept[:200], "eventsTruncated": len(kept) > 200,
            "method": "CH1-CH2 falling by the set amplitude from its highest sufficiently flat sustained pre-edge window (isolated spikes rejected) to CH3-CH4 reaching 50% of a sustained stable pulse plateau relative to baseline; linear interpolation",
            "note": "Probe and cable skew is not compensated; no pass/fail limit is applied."}
