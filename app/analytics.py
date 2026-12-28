"""Combine observations and zones into the results shown by the interface.

This stage does not touch the video or the detector, so zones and alert rules
can be changed after processing and the results recomputed at once.
"""
from collections import Counter
from dataclasses import dataclass, field

import numpy as np

from .congestion import CongestionEvent, CongestionRules, find_events
from .observations import Observations
from .occupancy import END_REASONS, OBSERVED, START_REASONS, Visit, VisitRules, find_visits, \
    occupancy_series, zone_statistics
from .transitions import Transition, bin_width, crossing_rates, directional_pairs, find_transitions, \
    observed_paths, transition_matrix
from .zones import Zone


@dataclass(slots=True)
class Analysis:
    obs: Observations
    zones: list[Zone]
    rules: CongestionRules
    visits: list[Visit]
    series: dict[str, np.ndarray]
    combined: np.ndarray
    statistics: dict[str, dict]
    transitions: list[Transition]
    congestion: list[CongestionEvent]
    matrix: list[list[int]] = field(default_factory=list)


def analyse(obs: Observations, zones: list[Zone], rules: CongestionRules = CongestionRules(),
            visit_rules: VisitRules = VisitRules()) -> Analysis:
    visits = find_visits(obs, zones, visit_rules)
    series, statistics, events = {}, {}, []
    for zone in zones:
        own = [v for v in visits if v.zone == zone.id]
        alert, clear = rules.levels(zone.capacity)
        series[zone.id], stats = zone_statistics(obs, own, alert)
        zone_events = find_events(zone.id, obs.times, series[zone.id], zone.capacity, rules)
        statistics[zone.id] = stats | {"alert_level": alert, "recovery_level": clear,
                                       "alerts": len(zone_events)}
        events += zone_events
    track_times = {track: obs.times[rows["frame"]] for track, rows in obs.tracks().items()}
    transitions = find_transitions(visits, zones, track_times, visit_rules.max_gap_s)
    return Analysis(obs, zones, rules, visits, series, occupancy_series(obs.times, visits), statistics,
                    transitions, sorted(events, key=lambda e: (e.start, e.zone)),
                    transition_matrix(transitions, zones))


def steps(times: np.ndarray, series: np.ndarray) -> list[list]:
    """Occupancy as [time, count] pairs, one for each change."""
    if not len(series):
        return []
    keep = np.append(True, np.diff(series) != 0)
    return [[round(t, 3), c] for t, c in zip(times[keep].tolist(), series[keep].tolist())]


def crossing_events(visits: list[Visit]) -> list[dict]:
    """Observed entries and exits in time order. Censored starts and ends are not events."""
    events = []
    for v in visits:
        if v.start_reason == OBSERVED:
            events.append({"time": v.start, "zone": v.zone, "track": v.track, "event": "entry",
                           "in_gap": v.entry_in_gap})
        if v.end_reason == OBSERVED:
            events.append({"time": v.end, "zone": v.zone, "track": v.track, "event": "exit",
                           "in_gap": v.exit_in_gap})
    return sorted(events, key=lambda e: (e["time"], e["track"], e["event"]))


def _rounded(value):
    if isinstance(value, float):
        return round(value, 3)
    if isinstance(value, dict):
        return {k: _rounded(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_rounded(v) for v in value]
    return value


def report(a: Analysis) -> dict:
    """JSON-ready results. Times are seconds from the start of the video."""
    times = a.obs.times
    start, end = (float(times[0]), float(times[-1])) if len(times) else (0.0, 0.0)
    width = bin_width(end - start)
    weights = a.obs.frame_weights()
    ranked = Counter((t.source, t.target) for t in a.transitions if t.confirmed).most_common()
    return _rounded({
        "time": {"start": start, "end": end, "observed_s": float(weights.sum()), "frames": len(times),
                 "unobserved_gaps": int((np.diff(times) > a.obs.max_step).sum())},
        "tracks": len(np.unique(a.obs.rows["track"])),
        "zones": [z.as_dict() | {"stats": a.statistics[z.id], "occupancy": steps(times, a.series[z.id]),
                                 "rates": crossing_rates(a.visits, z.id, start, end, width)}
                  for z in a.zones],
        "combined": {"occupancy": steps(times, a.combined),
                     "peak": int(a.combined.max()) if len(a.combined) else 0,
                     "average": float((a.combined * weights).sum() / weights.sum()) if weights.sum() else 0.0},
        "rate_bin_s": width,
        "visits": [{"zone": v.zone, "track": v.track, "start": v.start, "end": v.end, "duration": v.duration,
                    "completed": v.completed, "start_reason": v.start_reason, "end_reason": v.end_reason}
                   for v in a.visits],
        "events": crossing_events(a.visits),
        "transitions": [{"track": t.track, "from": t.source, "to": t.target, "left": t.left,
                         "arrived": t.arrived, "between_s": t.between_s, "confirmed": t.confirmed, "note": t.note}
                        for t in a.transitions],
        "matrix": a.matrix,
        "ranked": [{"from": s, "to": d, "count": n} for (s, d), n in ranked],
        "pairs": directional_pairs(a.matrix, a.zones),
        "paths": observed_paths(a.transitions),
        "congestion": [{"zone": e.zone, "start": e.start, "end": e.end, "duration": e.duration, "peak": e.peak,
                        "recovered": e.recovered} for e in a.congestion],
        "rules": {"threshold": a.rules.threshold, "recovery": a.rules.recovery,
                  "min_duration_s": a.rules.min_duration_s},
        "reasons": {"start": START_REASONS, "end": END_REASONS},
    })
