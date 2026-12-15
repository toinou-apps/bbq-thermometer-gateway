"""Rise rate and "ready at" estimate for a probe. Pure functions.

The rate is the slope of a least-squares line through the readings of the last
window: the average rise, but not thrown off by one noisy reading the way
"now minus 20 minutes ago" would be.
"""

from __future__ import annotations

from collections.abc import Sequence

# Below this the temperature is treated as flat: an estimate would be days away.
MIN_RISE_PER_MINUTE = 0.05
# The IBT-4XS reports 301.0 for "above its 0-300 °C range": not a temperature.
ABOVE_RANGE_C = 300.5


def series(history: Sequence[tuple[float, tuple[float | None, ...]]], index: int,
           since: float) -> list[tuple[float, float]]:
    """(ts, value) for one probe since `since`, newest run only.

    An unplugged reading ends the run: after a probe is moved or re-inserted
    its earlier readings say nothing about the meat it is in now.
    """
    points: list[tuple[float, float]] = []
    for ts, probes in reversed(history):
        if ts < since:
            break
        value = probes[index]
        if value is None:
            break
        if value > ABOVE_RANGE_C:
            continue
        points.append((ts, value))
    points.reverse()
    return points


def rate_per_minute(points: Sequence[tuple[float, float]], min_span_seconds: float) -> float | None:
    """Least-squares slope in °C per minute, or None with too little data."""
    if len(points) < 3 or points[-1][0] - points[0][0] < min_span_seconds:
        return None
    n = len(points)
    t0 = points[0][0]
    mean_t = sum(ts - t0 for ts, _ in points) / n
    mean_v = sum(v for _, v in points) / n
    var_t = sum((ts - t0 - mean_t) ** 2 for ts, _ in points)
    if var_t == 0:
        return None
    cov = sum((ts - t0 - mean_t) * (v - mean_v) for ts, v in points)
    return cov / var_t * 60.0


def eta_seconds(current: float, target: float, rate: float | None) -> float | None:
    """Seconds until `target` at `rate` °C/min, or None if not rising."""
    if rate is None or rate < MIN_RISE_PER_MINUTE or current >= target:
        return None
    return (target - current) / rate * 60.0


def peak(points: Sequence[tuple[float, float]]) -> float | None:
    return max((v for _, v in points), default=None)
