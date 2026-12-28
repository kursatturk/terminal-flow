"""Rule-based occupancy alerts with separate start and recovery levels.

The levels are chosen by the user. They describe a rule, not the real capacity
of a place, and they say nothing about waiting times.
"""
import math
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True, slots=True)
class CongestionRules:
    threshold: float = 0.8     # share of the zone capacity that starts an alert
    recovery: float = 0.5      # share of the zone capacity that ends it
    min_duration_s: float = 3.0

    def __post_init__(self):
        if not 0 < self.threshold <= 2:
            raise ValueError("The alert threshold must be above 0 % and at most 200 % of capacity.")
        if not 0 <= self.recovery < self.threshold:
            raise ValueError("The recovery level must be below the alert threshold.")
        if not 0 <= self.min_duration_s <= 3600:
            raise ValueError("The minimum duration must be between 0 and 3600 seconds.")

    def levels(self, capacity: int) -> tuple[int, int]:
        """People needed to start an alert, and the count at which it has recovered."""
        alert = max(1, math.ceil(capacity * self.threshold - 1e-9))
        return alert, min(math.floor(capacity * self.recovery + 1e-9), alert - 1)


@dataclass(frozen=True, slots=True)
class CongestionEvent:
    zone: str
    start: float
    end: float
    peak: int
    recovered: bool   # False when the video ended first

    @property
    def duration(self) -> float:
        return self.end - self.start


def find_events(zone: str, times: np.ndarray, series: np.ndarray, capacity: int,
                rules: CongestionRules) -> list[CongestionEvent]:
    """Alerts for one zone.

    An alert needs the count to stay at or above the alert level for the
    minimum duration. It then starts at the first moment of that period. It
    ends when the count falls to the recovery level, so a count that moves
    between the two levels does not split one alert into several.
    """
    alert, clear = rules.levels(capacity)
    events, start, active, peak = [], None, False, 0
    for t, count in zip(times.tolist(), series.tolist()):
        if active:
            if count <= clear:
                events.append(CongestionEvent(zone, start, t, peak, True))
                start, active = None, False
                continue
        elif count >= alert:
            if start is None:
                start, peak = t, 0
            active = t - start >= rules.min_duration_s
        else:
            start = None
        if start is not None:
            peak = max(peak, count)
    if active:
        events.append(CongestionEvent(zone, start, float(times[-1]), peak, False))
    return events
