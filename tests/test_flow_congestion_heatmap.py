import csv
import io
import json

import numpy as np
import pytest

from app import exports, heatmap
from app.analytics import analyse, report
from app.congestion import CongestionRules, find_events
from app.zones import parse_zones
from conftest import make_obs, rectangle, walk

T = np.arange(0, 12.01, 0.1)


# Transitions

def test_known_transitions(ab):
    paths = {1: walk(T, lambda t: 100 * t), 2: walk(T, lambda t: 1000 - 100 * t),
             3: walk(T, lambda t: 100 * t, y=400)}
    result = analyse(make_obs(T, paths), ab)
    assert result.matrix == [[0, 2], [1, 0]]
    data = report(result)
    assert data["pairs"] == [{"a": "a", "b": "b", "a_to_b": 2, "b_to_a": 1, "net": 1, "dominant_share": 0.667}]
    assert data["ranked"][0] == {"from": "a", "to": "b", "count": 2}
    first = next(t for t in result.transitions if t.track == 1)
    assert (first.left, first.arrived) == pytest.approx((4, 6), abs=0.02)


def test_return_to_the_same_zone_is_not_a_transition(ab):
    path = walk(T, lambda t: 300 + 200 * np.sin(t))  # leaves A on the right at 500 px, never reaches B
    assert analyse(make_obs(T, {1: path}), ab).transitions == []


def test_gap_during_the_move_is_not_confirmed(ab):
    frames = [k for k in range(len(T)) if not 43 <= k <= 57]
    result = analyse(make_obs(T, {1: walk(T, lambda t: 100 * t, frames=frames)}), ab)
    assert result.matrix == [[0, 0], [0, 0]]
    move, = result.transitions
    assert not move.confirmed and "not seen" in move.note


def test_slow_move_is_not_confirmed(ab):
    times = np.arange(0, 60, 0.2)
    result = analyse(make_obs(times, {1: walk(times, lambda t: 300 + 10 * t)}), ab)
    move, = result.transitions
    assert move.between_s == pytest.approx(20, abs=0.1) and not move.confirmed


def test_two_track_numbers_never_form_a_journey(ab):
    paths = {1: walk(T, lambda t: 100 * t, frames=range(50)), 2: walk(T, lambda t: 100 * t, frames=range(52, 121))}
    assert analyse(make_obs(T, paths), ab).transitions == []


def test_overlap_uses_the_first_listed_zone():
    zones = parse_zones([rectangle("Inner", 0.4, 0.5, id="i"), rectangle("Outer", 0.2, 0.7, id="o")])
    result = analyse(make_obs(T, {1: walk(T, lambda t: 100 * t)}), zones)
    assert [(t.source, t.target) for t in result.transitions] == [("o", "i"), ("i", "o")]
    assert result.transitions[0].between_s == 0


def test_paths_through_three_zones():
    zones = parse_zones([rectangle(n, x, x + 0.2, id=n.lower()) for n, x in (("A", 0.1), ("B", 0.4), ("C", 0.7))])
    data = report(analyse(make_obs(T, {1: walk(T, lambda t: 90 * t)}), zones))
    assert data["paths"] == [{"zones": ["a", "b", "c"], "count": 1}]


def test_rates_add_up_to_the_events(ab):
    data = report(analyse(make_obs(T, {i: walk(T, lambda t, i=i: 100 * t - 20 * i) for i in range(5)}), ab))
    for zone in data["zones"]:
        assert sum(zone["rates"]["entries"]) == zone["stats"]["entries"] == 5
        assert zone["rates"]["entries_per_min"] == pytest.approx(5 / 12 * 60, rel=0.01)


# Congestion

def run_rule(counts, **rules):
    times = np.arange(len(counts), dtype=float)
    return find_events("a", times, np.array(counts), 10, CongestionRules(**rules))


def test_alert_starts_at_the_beginning_of_the_sustained_period():
    event, = run_rule([0, 8, 9, 12, 8, 6, 5, 9], threshold=0.8, recovery=0.5, min_duration_s=2)
    assert (event.start, event.end, event.peak, event.recovered) == (1, 6, 12, True)


def test_short_peak_is_ignored():
    assert run_rule([0, 9, 9, 0, 9, 9, 0], min_duration_s=2) == []


def test_count_between_the_levels_does_not_split_an_alert():
    assert len(run_rule([8, 8, 8, 7, 6, 8, 8, 7, 8, 5], min_duration_s=2)) == 1


def test_alert_open_at_the_end_is_marked():
    event, = run_rule([0, 9, 9, 9, 9], min_duration_s=2)
    assert not event.recovered and event.end == 4


def test_levels():
    assert CongestionRules(0.8, 0.5).levels(4) == (4, 2)
    assert CongestionRules(0.8, 0.5).levels(5) == (4, 2)
    assert CongestionRules(0.8, 0.5).levels(1) == (1, 0)
    assert CongestionRules(0.6, 0.3).levels(10) == (6, 3)
    for bad in ({"threshold": 0}, {"recovery": 0.9}, {"min_duration_s": -1}, {"threshold": float("nan")}):
        with pytest.raises(ValueError):
            CongestionRules(**bad)


# Heatmap

def test_heatmap_total_is_person_seconds():
    obs = make_obs(T, {1: walk(T, lambda t: 300), 2: walk(T, lambda t: 700, frames=range(50))})
    grid = heatmap.accumulate(obs)
    assert grid.sum() == pytest.approx(12.1 + 5.0, abs=0.01)
    assert heatmap.smooth(grid, 0.02).sum() == pytest.approx(grid.sum())
    line, column = np.unravel_index(grid.argmax(), grid.shape)
    assert (column / grid.shape[1], line / grid.shape[0]) == pytest.approx((0.3, 0.6), abs=0.01)


@pytest.mark.parametrize("step", [0.1, 0.2, 0.5])
def test_heatmap_does_not_depend_on_the_sampling_rate(step):
    times = np.arange(0, 10, step)
    values = heatmap.density(heatmap.smooth(heatmap.accumulate(make_obs(times, {1: walk(times, lambda t: 300)})), 0.02))
    reference = np.arange(0, 10, 0.05)
    exact = heatmap.density(heatmap.smooth(
        heatmap.accumulate(make_obs(reference, {1: walk(reference, lambda t: 300)})), 0.02))
    assert values.max() == pytest.approx(exact.max(), rel=0.01)


def test_heatmap_time_range():
    obs = make_obs(T, {1: walk(T, lambda t: 300 if t < 6 else 700)})
    grid = heatmap.accumulate(obs, 6.0, 9.0)
    assert grid.sum() == pytest.approx(3.1, abs=0.01)
    assert grid[:, :grid.shape[1] // 2].sum() == 0


def test_empty_heatmap_is_transparent():
    values = heatmap.accumulate(make_obs(T, {}))
    assert heatmap.legend_maximum(values) == 0
    assert heatmap.overlay(values, 0, 100, 50)[..., 3].max() == 0


# Exports

def rows(text):
    return list(csv.DictReader(io.StringIO(text)))


def test_exports_match_the_results(ab):
    paths = {1: walk(T, lambda t: 100 * t), 2: walk(T, lambda t: 300)}
    result = analyse(make_obs(T, paths), ab)
    occupancy = rows(exports.occupancy_csv(result))
    assert len(occupancy) == 2 * len(T)
    assert max(int(r["occupancy_tracks"]) for r in occupancy if r["zone"] == "A") == 2
    weighted = sum(float(r["weight_s"]) * int(r["occupancy_tracks"]) for r in occupancy if r["zone"] == "A")
    assert weighted == pytest.approx(result.statistics["a"]["person_seconds"], abs=0.1)
    assert [(r["event"], r["zone"]) for r in rows(exports.events_csv(result))] == \
        [("entry", "A"), ("exit", "A"), ("entry", "B"), ("exit", "B")]
    assert [r["zone"] for r in rows(exports.dwell_csv(result))] == ["A", "B"]
    assert [r["status"] for r in rows(exports.visits_csv(result))].count("censored") == 1
    move, = rows(exports.transitions_csv(result))
    assert (move["from_zone"], move["to_zone"], move["status"], move["note"]) == ("A", "B", "confirmed", "")
    summary = json.loads(json.dumps(exports.summary_json(result, {}, "x")))
    assert summary["results"]["matrix"] == [[0, 1], [0, 0]]


def test_zone_names_cannot_become_formulas():
    zones = parse_zones([rectangle("=1+1", 0.2, 0.4)])
    text = exports.events_csv(analyse(make_obs(T, {1: walk(T, lambda t: 100 * t)}), zones))
    assert "'=1+1" in text
