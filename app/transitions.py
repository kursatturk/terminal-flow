"""Observed movement between zones.

Zones may overlap, so a track can be in several at once. For flow analysis each
moment belongs to one zone only: the one listed first in the configuration.
A transition is counted when one track moves from one zone to another, both
crossings were seen, and the time between them is short enough.
"""
from collections import Counter
from dataclasses import dataclass

import numpy as np

from .occupancy import OBSERVED, Visit
from .zones import Zone

MAX_LINK_S = 10.0


@dataclass(frozen=True, slots=True)
class Transition:
    track: int
    source: str
    target: str
    left: float      # time the source zone was left
    arrived: float   # time the target zone was entered
    confirmed: bool
    note: str = ""

    @property
    def between_s(self) -> float:
        return self.arrived - self.left


def flow_stays(visits: list[Visit], zones: list[Zone]) -> list[tuple[str, float, float]]:
    """Reduce the visits of one track to a sequence with one zone at a time."""
    priority = {z.id: i for i, z in enumerate(zones)}
    marks = sorted({v.start for v in visits} | {v.end for v in visits})
    stays: list[list] = []
    for begin, end in zip(marks, marks[1:]):
        active = [v for v in visits if v.start <= begin and v.end >= end]
        if not active:
            continue
        zone = min(active, key=lambda v: priority[v.zone]).zone
        if stays and stays[-1][0] == zone and stays[-1][2] == begin:
            stays[-1][2] = end
        else:
            stays.append([zone, begin, end])
    return [tuple(s) for s in stays]


def find_transitions(visits: list[Visit], zones: list[Zone], track_times: dict[int, np.ndarray],
                     max_gap_s: float = 1.0, max_link_s: float = MAX_LINK_S) -> list[Transition]:
    """Transitions of all tracks. Uncertain links are returned as not confirmed."""
    by_track: dict[int, list[Visit]] = {}
    for visit in visits:
        by_track.setdefault(visit.track, []).append(visit)
    result = []
    for track, group in by_track.items():
        stays = flow_stays(group, zones)
        gap_marks = {v.start for v in group if v.entry_in_gap} | {v.end for v in group if v.exit_in_gap}
        times = track_times[track]
        for (source, _, left), (target, arrived, _) in zip(stays, stays[1:]):
            if source == target:
                continue  # left and came back, not a transition
            # Every sample from the one before leaving to the one after arriving.
            low = max(0, int(np.searchsorted(times, left, "right")) - 1)
            high = min(len(times) - 1, int(np.searchsorted(times, arrived, "left")))
            longest = float(np.diff(times[low:high + 1]).max()) if high > low else 0.0
            if arrived - left > max_link_s:
                note = "Too long between the zones"
            elif left in gap_marks or arrived in gap_marks or longest > max_gap_s:
                note = "Track not seen during the move"
            else:
                note = ""
            result.append(Transition(track, source, target, left, arrived, not note, note))
    return sorted(result, key=lambda t: (t.arrived, t.track))


def transition_matrix(transitions: list[Transition], zones: list[Zone]) -> list[list[int]]:
    """Confirmed counts. Rows are the zone left, columns the zone entered."""
    index = {z.id: i for i, z in enumerate(zones)}
    matrix = [[0] * len(zones) for _ in zones]
    for t in transitions:
        if t.confirmed:
            matrix[index[t.source]][index[t.target]] += 1
    return matrix


def directional_pairs(matrix: list[list[int]], zones: list[Zone]) -> list[dict]:
    """Movement both ways between each pair of zones that exchanged anyone."""
    pairs = []
    for i, a in enumerate(zones):
        for j in range(i + 1, len(zones)):
            forward, backward = matrix[i][j], matrix[j][i]
            if forward + backward:
                pairs.append({"a": a.id, "b": zones[j].id, "a_to_b": forward, "b_to_a": backward,
                              "net": forward - backward,
                              "dominant_share": max(forward, backward) / (forward + backward)})
    return sorted(pairs, key=lambda p: -(p["a_to_b"] + p["b_to_a"]))


def observed_paths(transitions: list[Transition], limit: int = 10) -> list[dict]:
    """Most frequent zone sequences. An unconfirmed link ends a sequence."""
    chains: list[list[str]] = []
    open_chain: dict[int, list[str]] = {}
    for t in transitions:
        if not t.confirmed:
            open_chain.pop(t.track, None)
            continue
        chain = open_chain.get(t.track)
        if chain is None or chain[-1] != t.source:
            chain = [t.source]
            chains.append(chain)
            open_chain[t.track] = chain
        chain.append(t.target)
    return [{"zones": list(path), "count": n} for path, n in Counter(map(tuple, chains)).most_common(limit)]


def bin_width(duration: float, target: int = 24) -> float:
    for width in (1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600):
        if duration / width <= target:
            return float(width)
    return 3600.0


def crossing_rates(visits: list[Visit], zone: str, start: float, end: float, width: float) -> dict:
    """Entries and exits per time bin. The last bin may be shorter than the others."""
    count = max(1, int(np.ceil((end - start) / width - 1e-9)))
    edges = start + width * np.arange(count + 1)
    edges[-1] = max(edges[-1], end + 1e-6)
    entries = [v.start for v in visits if v.zone == zone and v.start_reason == OBSERVED]
    exits = [v.end for v in visits if v.zone == zone and v.end_reason == OBSERVED]
    minutes = max(end - start, 1e-9) / 60
    return {"entries": np.histogram(entries, edges)[0].tolist(), "exits": np.histogram(exits, edges)[0].tolist(),
            "entries_per_min": len(entries) / minutes if end > start else 0.0,
            "exits_per_min": len(exits) / minutes if end > start else 0.0}
