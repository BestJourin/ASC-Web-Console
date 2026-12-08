"""Plan and verify real two-period T06 samples without interpolation."""

import math


SAMPLING_POLICY = "two-cycles-target-points-v1"
SAMPLING_MAX_ATTEMPTS = 4
SCOPE_FOUR_CHANNEL_MAX_RATE = 2_000_000_000


def sampling_plan(frequency, points):
    if not math.isfinite(frequency) or frequency <= 0:
        raise ValueError("T06 sampling frequency must be positive and finite")
    if type(points) is not int or points < 2:
        raise ValueError("T06 sampling target must contain at least two real points")
    return {"policy": SAMPLING_POLICY, "cycles": 2,
            "targetPointsPerChannel": points, "frequencyHz": frequency,
            "durationSeconds": 2 / frequency,
            "targetSampleRateSaPerSecond": points * frequency / 2,
            "targetSampleIntervalSeconds": 2 / (frequency * points),
            "achievableSampleRateTarget": min(points * frequency / 2, SCOPE_FOUR_CHANNEL_MAX_RATE),
            "hardwareLimited": points * frequency / 2 > SCOPE_FOUR_CHANNEL_MAX_RATE,
            "maxSampleRateSaPerSecond": SCOPE_FOUR_CHANNEL_MAX_RATE,
            "maximumFrequencyHz": 2 * SCOPE_FOUR_CHANNEL_MAX_RATE / points,
            "interpolation": False}


class SamplingTargetMismatch(ValueError):
    def __init__(self, plan, channel):
        self.plan = plan
        self.raw_channel = dict(channel)
        self.actual_rate = 1 / channel["xIncrement"]
        self.raw_duration = channel["points"] * channel["xIncrement"]
        self.real_points = plan["durationSeconds"] / channel["xIncrement"]
        super().__init__(
            f"T06 sampling target not met: {plan['targetPointsPerChannel']} real points in two periods "
            f"at {plan['frequencyHz']:g} Hz requires {plan['targetSampleRateSaPerSecond']:g} Sa/s; "
            f"scope RAW reports {self.actual_rate:g} Sa/s and about {self.real_points:g} points "
            f"in two periods ({channel['points']} points in RAW memory). "
            "Reduce the frequency or target point count if the scope cannot supply this rate; "
            "samples will not be interpolated or padded.")

    def metadata(self):
        return {**self.plan, "pointTargetMet": False, "actualSampleRateSaPerSecond": self.actual_rate,
                "actualPointsInTwoCycles": self.real_points,
                "rawDurationSeconds": self.raw_duration, "rawChannel": self.raw_channel,
                "message": str(self)}


def require_sampling_target(plan, channel):
    rate = 1 / channel["xIncrement"]
    if not math.isclose(rate, plan["achievableSampleRateTarget"], rel_tol=1e-6):
        raise SamplingTargetMismatch(plan, channel)


def adjusted_timebase(current, mismatch, attempted):
    """Use measured RAW coverage to select the next fine timebase, in bounded steps."""
    desired = current * mismatch.plan["durationSeconds"] / mismatch.raw_duration
    if not math.isfinite(desired) or desired <= 0 or any(
            math.isclose(desired, tried, rel_tol=1e-6) for tried in attempted):
        return None
    return desired
