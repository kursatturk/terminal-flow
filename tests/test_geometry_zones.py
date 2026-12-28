import numpy as np
import pytest

from app.geometry import (GeometryError, inradius, open_at_frame_edges, polygon_area, signed_distance,
                          validate_polygon)
from app.zones import ZoneError, export_config, import_config, parse_zones
from conftest import rectangle

SQUARE = [[0, 0], [100, 0], [100, 100], [0, 100]]
L_SHAPE = [[0, 0], [100, 0], [100, 40], [40, 40], [40, 100], [0, 100]]


def test_signed_distance_inside_outside_and_on_the_outline():
    d = signed_distance([[50, 50], [10, 50], [150, 50], [100, 50], [0, 0], [103, 104]], SQUARE)
    assert d == pytest.approx([50, 10, -50, 0, 0, -5])


def test_point_in_concave_polygon():
    d = signed_distance([[20, 80], [80, 20], [80, 80], [45, 45]], L_SHAPE)
    assert (d > 0).tolist() == [True, True, False, False]


def test_point_level_with_a_vertex_is_classified_once():
    diamond = [[50, 0], [100, 50], [50, 100], [0, 50]]
    assert (signed_distance([[-10, 50], [50, 50], [110, 50], [-5, 0]], diamond) >= 0).tolist() == \
        [False, True, False, False]


def test_winding_direction_does_not_matter():
    points = np.random.default_rng(1).uniform(-20, 120, (200, 2))
    assert signed_distance(points, L_SHAPE) == pytest.approx(signed_distance(points, L_SHAPE[::-1]))


def test_sides_on_the_frame_edge_are_open():
    # Slanted sides must keep their slope inside the picture.
    zone = open_at_frame_edges([(0.3, 0.5), (0.7, 0.5), (0.8, 1.0), (0.2, 1.0)])
    d = signed_distance([(0.5, 1.0), (0.5, 1.05), (0.15, 0.99), (0.5, 0.45), (0.25, 0.75)], zone)
    assert d[0] > 0.2 and d[1] > 0.2          # at and below the bottom of the picture
    assert d[2] < 0 and d[3] < 0              # beside and above the zone
    assert d[4] == pytest.approx(0, abs=1e-9)  # still on the slanted side


def test_zone_in_a_frame_corner_is_open_on_both_sides():
    zone = open_at_frame_edges([(0.6, 0.6), (1, 0.6), (1, 0.8), (1, 1), (0.6, 1)])
    assert (signed_distance([(1, 1), (1.05, 1.05), (1.02, 0.7), (0.7, 1.02)], zone) > 0.05).all()
    assert (signed_distance([(1, 0.5), (0.5, 1)], zone) < 0).all()


def test_zone_away_from_the_frame_edge_is_unchanged():
    points = [(0.1, 0.1), (0.9, 0.1), (0.5, 0.9)]
    assert open_at_frame_edges(points).tolist() == [list(p) for p in points]


def test_area_and_inradius():
    assert polygon_area(L_SHAPE) == 6400
    assert inradius(np.array(SQUARE) * 3.0, 400, 400) == pytest.approx(150, rel=0.03)


@pytest.mark.parametrize("points, message", [
    ([[0, 0], [1, 1]], "three"),
    ([[0, 0], [1, 1], [1, 0], [0, 1]], "crosses"),
    ([[0, 0], [0.5, 0], [0.2, 0]], "folds|small"),
    ([[0, 0], [0.01, 0], [0, 0.01]], "small"),
    ([[0, 0], [1.4, 0], [1, 1]], "inside the video"),
    ([[0, 0], [float("nan"), 0], [1, 1]], "finite"),
    ([[0, 0], ["x", 0], [1, 1]], "two numbers"),
    ([[0.1, 0.1]] * 5, "three"),
])
def test_invalid_polygons(points, message):
    with pytest.raises(GeometryError, match=message):
        validate_polygon(points)


def test_repeated_and_closing_vertices_are_removed():
    assert len(validate_polygon([[0, 0], [0, 0], [1, 0], [1, 1], [0, 0]])) == 3


def test_zone_configuration_round_trip():
    zones = parse_zones([rectangle("Hall", 0.1, 0.5, capacity=7), rectangle("Gate", 0.4, 0.9)])
    restored = import_config(export_config(zones, 1920, 1080))
    assert restored == zones
    assert len({z.color for z in restored}) == 2 and len({z.id for z in restored}) == 2


@pytest.mark.parametrize("items, message", [
    ([rectangle("", 0, 1)], "name"),
    ([rectangle("A", 0, 1), rectangle("a", 0, 1)], "Two zones"),
    ([rectangle("A", 0, 1, capacity=0)], "capacity"),
    ([rectangle("A", 0, 1, capacity=2.5)], "capacity"),
    ([rectangle("A", 0, 1, capacity=float("inf"))], "capacity"),
    ([{"name": "A"}], "vertices"),
    ([rectangle(f"Z{i}", 0, 1) for i in range(9)], "At most"),
    ("nonsense", "list"),
])
def test_invalid_zones(items, message):
    with pytest.raises(ZoneError, match=message):
        parse_zones(items)


@pytest.mark.parametrize("data", [None, {}, {"format": "other"}, {"format": "terminalflow-zones", "version": 9}])
def test_foreign_files_are_rejected(data):
    with pytest.raises(ZoneError):
        import_config(data)
