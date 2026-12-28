import numpy as np
import pytest

from app.analytics import analyse
from app.congestion import CongestionRules
from app.occupancy import Visit, find_visits, kaplan_meier_median, side_changes
from app.zones import parse_zones
from conftest import HEIGHT, make_obs, rectangle, walk

T = np.arange(0, 10.01, 0.1)


def visits_of(obs, zones, zone="a"):
    return [v for v in find_visits(obs, zones) if v.zone == zone]


def test_crossing_times_are_interpolated(ab):
    # 100 px/s: enters A (200 px) at t=2 and leaves it (400 px) at t=4.
    visit, = visits_of(make_obs(T, {1: walk(T, lambda t: 100 * t)}), ab)
    assert (visit.start, visit.end) == pytest.approx((2, 4), abs=0.01)
    assert visit.completed and visit.duration == pytest.approx(2, abs=0.01)


@pytest.mark.parametrize("step", [0.1, 0.25, 0.5])
def test_dwell_does_not_depend_on_the_sampling_rate(ab, step):
    times = np.arange(0, 10.01, step)
    visit, = visits_of(make_obs(times, {1: walk(times, lambda t: 100 * t + 3)}), ab)
    assert visit.duration == pytest.approx(2, abs=0.02)


@pytest.mark.parametrize("y", [HEIGHT, HEIGHT + 20])
def test_people_cut_off_by_the_picture_edge_are_counted(y):
    # Feet below the picture: the box ends at its edge, or just past it after drift correction.
    zones = parse_zones([rectangle("A", 0.2, 0.4, y1=0.6, y2=1.0, id="a")])
    visit, = visits_of(make_obs(T, {1: walk(T, lambda t: 100 * t, y=y)}), zones)
    assert (visit.start, visit.end) == pytest.approx((2, 4), abs=0.01)
    assert visit.completed


def test_irregular_timestamps(ab):
    times = np.cumsum(np.random.default_rng(5).uniform(0.03, 0.4, 60))
    visit, = visits_of(make_obs(times, {1: walk(times, lambda t: 100 * t)}), ab)
    assert (visit.start, visit.end) == pytest.approx((2, 4), abs=0.01)


def test_jitter_on_the_outline_makes_no_events(ab):
    noise = np.random.default_rng(2).normal(0, 3, len(T))
    obs = make_obs(T, {1: {k: (200 + noise[k], 300) for k in range(len(T))}})
    result = analyse(obs, ab).statistics["a"]
    assert (result["entries"], result["exits"]) == (0, 0)


def test_one_entry_and_exit_with_noisy_positions(ab):
    noise = np.random.default_rng(4).normal(0, 4, len(T))
    obs = make_obs(T, {1: {k: (60 * t + noise[k], 300) for k, t in enumerate(T)}})
    result = analyse(obs, ab).statistics["a"]
    assert (result["entries"], result["exits"]) == (1, 1)


def test_brief_step_outside_does_not_split_a_visit():
    distance = np.array([20.0] * 10 + [-20.0] * 2 + [20.0] * 10)
    times = np.arange(len(distance)) * 0.1
    assert side_changes(times, distance, np.full(len(distance), 4.0), 0.4) == (True, [])


def test_already_inside_and_still_inside_are_censored(ab):
    obs = make_obs(T, {1: walk(T, lambda t: 300)})
    visit, = visits_of(obs, ab)
    assert (visit.start_reason, visit.end_reason) == ("video_start", "video_end")
    stats = analyse(obs, ab).statistics["a"]
    assert (stats["entries"], stats["exits"], stats["dwell"]["completed"], stats["dwell"]["censored"]) == (0, 0, 0, 1)
    assert stats["dwell"]["median_s"] is None
    assert stats["average"] == pytest.approx(1)


def test_lost_track_is_not_an_exit(ab):
    obs = make_obs(T, {1: walk(T, lambda t: min(100 * t, 300), frames=range(60))})
    visit, = visits_of(obs, ab)
    assert visit.end_reason == "lost" and visit.end == pytest.approx(5.9)
    stats = analyse(obs, ab).statistics["a"]
    assert (stats["entries"], stats["exits"], stats["current"]) == (1, 0, 0)


def test_track_that_ends_at_the_picture_edge_is_reported_separately():
    zones = parse_zones([rectangle("Edge", 0.8, 1.0, id="a")])
    obs = make_obs(T, {1: walk(T, lambda t: 500 + 100 * t, frames=range(49))})
    visit, = visits_of(obs, zones)
    assert visit.start_reason == "observed" and visit.end_reason == "left_view"


def test_first_seen_inside_later_is_not_an_entry(ab):
    visit, = visits_of(make_obs(T, {1: walk(T, lambda t: 300, frames=range(30, 60))}), ab)
    assert visit.start_reason == "appeared"


def test_crossing_inside_a_detection_gap_is_marked(ab):
    frames = [k for k in range(len(T)) if not 12 <= k <= 28]
    visit, = visits_of(make_obs(T, {1: walk(T, lambda t: 100 * t, frames=frames)}), ab)
    assert visit.entry_in_gap and not visit.exit_in_gap


def test_short_gap_keeps_the_person_in_the_count(ab):
    frames = [k for k in range(len(T)) if not 40 <= k <= 46]
    result = analyse(make_obs(T, {1: walk(T, lambda t: 300, frames=frames)}), ab)
    assert result.series["a"].min() == 1


def test_overlapping_zones_both_count_but_the_total_does_not():
    zones = parse_zones([rectangle("Inner", 0.25, 0.35, id="a"), rectangle("Outer", 0.2, 0.5, id="b")])
    result = analyse(make_obs(T, {1: walk(T, lambda t: 300)}), zones)
    assert result.series["a"][50] == result.series["b"][50] == 1
    assert result.combined[50] == 1


def test_average_is_weighted_by_time(ab):
    # One person inside for the first 2 s, sampled ten times more densely than the rest.
    times = np.concatenate((np.arange(0, 2, 0.1), np.arange(2, 10.01, 1.0)))
    obs = make_obs(times, {1: walk(times, lambda t: 300, frames=range(20))})
    stats = analyse(obs, ab).statistics["a"]
    assert stats["person_seconds"] == pytest.approx(2, abs=0.15)
    assert stats["average"] < 0.25  # the plain mean over frames would be 0.69


def test_unobserved_time_gets_no_weight(ab):
    times = np.concatenate((np.arange(0, 2, 0.1), np.arange(60, 62, 0.1)))
    assert make_obs(times, {}).frame_weights().sum() == pytest.approx(4, abs=1.0)


def test_peak_and_time_above_threshold(ab):
    paths = {i: walk(T, lambda t: 300, frames=range(20 * i, 80)) for i in range(3)}
    stats = analyse(make_obs(T, paths), ab, CongestionRules(threshold=1.0)).statistics["a"]
    assert stats["peak"] == 3 and stats["alert_level"] == 2
    assert stats["above_threshold_s"] == pytest.approx(6, abs=0.1)  # two people from 2 s to 8 s


def test_percentiles_of_completed_dwell(ab):
    speeds = [100, 50, 200, 40, 80]
    times = np.arange(0, 25.01, 0.1)
    paths = {i: walk(times, lambda t, v=v: min(v * t, 950)) for i, v in enumerate(speeds)}
    dwell = analyse(make_obs(times, paths), ab).statistics["a"]["dwell"]
    expected = [200 / v for v in speeds]
    assert dwell["completed"] == 5
    assert dwell["median_s"] == pytest.approx(np.median(expected), abs=0.03)
    assert dwell["p90_s"] == pytest.approx(np.percentile(expected, 90), abs=0.03)


def test_censoring_adjusted_median():
    def visit(duration, ended):
        return Visit("a", 1, 0.0, duration, "observed", "observed" if ended else "lost")
    # Survival: 5/6 after 6 s, 5/8 after 10 s, 5/16 after 15 s (one of two at risk).
    data = [visit(6, True), visit(7, False), visit(8, False), visit(10, True), visit(12, False), visit(15, True)]
    assert kaplan_meier_median(data[:1]) == 6
    assert kaplan_meier_median(data) == 15
    assert kaplan_meier_median([visit(5, False)]) is None


def test_no_people_and_no_frames(ab):
    empty = analyse(make_obs(T, {}), ab)
    assert empty.statistics["a"]["peak"] == 0 and empty.visits == []
    assert analyse(make_obs([], {}), ab).statistics["a"]["average"] == 0
    assert analyse(make_obs(T, {1: walk(T, lambda t: 300)}), []).visits == []


def test_timestamps_must_increase():
    with pytest.raises(ValueError):
        make_obs([0, 1, 1], {})
