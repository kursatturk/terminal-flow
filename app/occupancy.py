"""Zone visits, entry and exit events, occupancy and dwell time.

A visit is one continuous stay of one track in one zone. Its start and end are
each either observed (the ground point was seen crossing the outline) or
censored (the person was already inside when first seen, or was still inside
when last seen). Only observed crossings count as entry and exit events.
"""
from dataclasses import dataclass

import numpy as np

from .geometry import inradius, open_at_frame_edges, signed_distance, to_pixels
from .observations import Observations, ground_points
from .zones import Zone

OBSERVED = "observed"
START_REASONS = {OBSERVED: "Crossed the outline", "video_start": "Already inside when the video began",
                 "appeared": "First detected inside the zone"}
END_REASONS = {OBSERVED: "Crossed the outline", "video_end": "Still inside when the video ended",
               "left_view": "Last seen at the edge of the picture", "lost": "Track lost inside the zone"}

EDGE_SHARE = 0.015        # a box this close to the frame edge touches it
END_TOLERANCE = 0.5       # seconds
MARGIN_INRADIUS = 0.25    # the margin never exceeds this share of the zone's inradius


@dataclass(frozen=True, slots=True)
class VisitRules:
    confirm_s: float = 0.4         # a side change must last this long
    margin_share: float = 0.04     # hysteresis margin as a share of the person's box height
    max_gap_s: float = 1.0         # a crossing inside a longer detection gap is uncertain


@dataclass(slots=True)
class Visit:
    zone: str
    track: int
    start: float
    end: float
    start_reason: str
    end_reason: str
    entry_in_gap: bool = False
    exit_in_gap: bool = False

    @property
    def duration(self) -> float:
        return self.end - self.start

    @property
    def completed(self) -> bool:
        return self.start_reason == OBSERVED and self.end_reason == OBSERVED


def side_changes(times, distance, margin, confirm_s: float):
    """Debounce the inside/outside signal of one track against one zone.

    `distance` is the signed distance to the outline. A change of side is
    accepted once the new side has held for `confirm_s` seconds and the average
    distance from the outline during that time exceeds the margin, so a single
    noisy sample is not enough. The accepted time is the moment the outline
    was crossed, interpolated between the two samples around it, so it does
    not depend on the confirmation delay.

    Returns (initially inside, [(time, now inside, gap around the crossing)]).
    """
    inside = distance >= 0
    state = None
    changes = []
    run_start, run_time, run_gap, total = 0, float(times[0]), 0.0, 0.0
    for k in range(len(times)):
        if k and inside[k] != inside[k - 1]:
            before, after = abs(distance[k - 1]), abs(distance[k])
            share = before / (before + after) if before + after > 0 else 0.5
            run_start, total = k, 0.0
            run_gap = float(times[k] - times[k - 1])
            run_time = float(times[k - 1] + share * run_gap)
        total += abs(distance[k])
        cleared = total / (k - run_start + 1) >= margin[k]
        if inside[k] != state and cleared and times[k] - run_time >= confirm_s:
            if state is None:
                # Whatever came before was jitter around the outline.
                first = bool(inside[k])
            else:
                changes.append((run_time, bool(inside[k]), run_gap))
            state = bool(inside[k])
    if state is None:
        # Too short or too close to the outline to confirm: use the average side.
        first = bool(np.mean(distance) >= 0)
    return first, changes


def track_visits(zone: Zone, track: int, times, distance, margin, rules: VisitRules,
                 start_reason: str, end_reason: str) -> list[Visit]:
    first, changes = side_changes(times, distance, margin, rules.confirm_s)
    visits = []
    current = Visit(zone.id, track, float(times[0]), 0.0, start_reason, end_reason) if first else None
    for when, entering, gap in changes:
        if entering:
            current = Visit(zone.id, track, when, 0.0, OBSERVED, end_reason, entry_in_gap=gap > rules.max_gap_s)
        else:
            current.end, current.end_reason = when, OBSERVED
            current.exit_in_gap = gap > rules.max_gap_s
            visits.append(current)
            current = None
    if current is not None:
        current.end = float(times[-1])
        visits.append(current)
    return visits


def find_visits(obs: Observations, zones: list[Zone], rules: VisitRules = VisitRules()) -> list[Visit]:
    """All visits of all tracks, ordered by start time."""
    if not len(obs.times) or not zones:
        return []
    polygons = [to_pixels(z.points, obs.width, obs.height) for z in zones]
    outlines = [to_pixels(open_at_frame_edges(z.points), obs.width, obs.height) for z in zones]
    limits = [MARGIN_INRADIUS * inradius(p, obs.width, obs.height) for p in polygons]
    edge_x, edge_y = EDGE_SHARE * obs.width, EDGE_SHARE * obs.height
    video_start, video_end = float(obs.times[0]), float(obs.times[-1])
    visits: list[Visit] = []
    for track, rows in obs.tracks().items():
        times = obs.times[rows["frame"]]
        points = ground_points(rows)
        heights = (rows["y2"] - rows["y1"]).astype(float)
        last = rows[-1]
        start_reason = "video_start" if times[0] - video_start <= END_TOLERANCE else "appeared"
        if video_end - times[-1] <= END_TOLERANCE:
            end_reason = "video_end"
        elif (last["x1"] <= edge_x or last["x2"] >= obs.width - edge_x
              or last["y1"] <= edge_y or last["y2"] >= obs.height - edge_y):
            end_reason = "left_view"
        else:
            end_reason = "lost"
        for zone, outline, limit in zip(zones, outlines, limits):
            margin = np.minimum(rules.margin_share * heights, limit)
            visits += track_visits(zone, track, times, signed_distance(points, outline), margin, rules,
                                   start_reason, end_reason)
    return sorted(visits, key=lambda v: (v.start, v.track, v.zone))


def occupancy_series(times: np.ndarray, visits: list[Visit]) -> np.ndarray:
    """Number of people inside at each frame time. A person counts once even if visits overlap."""
    counts = np.zeros(len(times), dtype=int)
    by_track: dict[int, list[Visit]] = {}
    for visit in visits:
        by_track.setdefault(visit.track, []).append(visit)
    for group in by_track.values():
        present = np.zeros(len(times), dtype=bool)
        for v in group:
            after_end = times < v.end if v.end_reason == OBSERVED else times <= v.end
            present |= (times >= v.start) & after_end
        counts += present
    return counts


def kaplan_meier_median(visits: list[Visit]) -> float | None:
    """Median dwell time that also uses visits whose end was not seen.

    Visits with an observed entry are followed until the exit or until they are
    censored. Leaving censored visits out would favour short stays. Returns
    None when the survival curve never reaches one half.
    """
    followed = [(v.duration, v.end_reason == OBSERVED) for v in visits if v.start_reason == OBSERVED]
    survival = 1.0
    for duration in sorted({d for d, ended in followed if ended}):
        at_risk = sum(d >= duration for d, _ in followed)
        ended = sum(d == duration and e for d, e in followed)
        survival *= 1 - ended / at_risk
        if survival <= 0.5 + 1e-12:
            return duration
    return None


def dwell_statistics(visits: list[Visit]) -> dict:
    completed = np.array([v.duration for v in visits if v.completed])
    has = len(completed) > 0
    return {
        "visits": len(visits),
        "completed": int(len(completed)),
        "censored": len(visits) - int(len(completed)),
        "censored_start": sum(v.start_reason != OBSERVED for v in visits),
        "censored_end": sum(v.end_reason != OBSERVED for v in visits),
        "end_reasons": {r: sum(v.end_reason == r for v in visits) for r in END_REASONS},
        "mean_s": float(completed.mean()) if has else None,
        "median_s": float(np.median(completed)) if has else None,
        "p90_s": float(np.percentile(completed, 90)) if has else None,
        "censoring_adjusted_median_s": kaplan_meier_median(visits),
        "longest_observed_s": max((v.duration for v in visits), default=None),
    }


def zone_statistics(obs: Observations, visits: list[Visit], alert_level: int) -> tuple[np.ndarray, dict]:
    """Occupancy series and summary for the visits of one zone."""
    weights = obs.frame_weights()
    series = occupancy_series(obs.times, visits)
    observed = float(weights.sum())
    above = float(weights[series >= alert_level].sum())
    peak = int(series.max()) if len(series) else 0
    return series, {
        "current": int(series[-1]) if len(series) else 0,
        "average": float((series * weights).sum() / observed) if observed else 0.0,
        "peak": peak,
        "peak_time": float(obs.times[int(series.argmax())]) if peak else None,
        "entries": sum(v.start_reason == OBSERVED for v in visits),
        "exits": sum(v.end_reason == OBSERVED for v in visits),
        "tracks": len({v.track for v in visits}),
        "person_seconds": float((series * weights).sum()),
        "above_threshold_s": above,
        "above_threshold_share": above / observed if observed else 0.0,
        "dwell": dwell_statistics(visits),
    }
