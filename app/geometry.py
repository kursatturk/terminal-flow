"""Polygon geometry in image space.

Zones are stored with coordinates normalised to the video frame (0..1 on both
axes). Distances are measured in pixels, because a normalised unit has a
different length on each axis unless the video is square.
"""
import math

import cv2
import numpy as np

MAX_VERTICES = 40
MIN_AREA = 0.0005  # share of the frame


class GeometryError(ValueError):
    """The polygon cannot be used. The message is written for the person drawing it."""


def polygon_area(points) -> float:
    """Unsigned area by the shoelace formula."""
    p = np.asarray(points, dtype=float)
    x, y = p[:, 0], p[:, 1]
    return float(abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))) / 2)


def _orientation(a, b, c) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _on_segment(a, b, p) -> bool:
    return (min(a[0], b[0]) - 1e-12 <= p[0] <= max(a[0], b[0]) + 1e-12
            and min(a[1], b[1]) - 1e-12 <= p[1] <= max(a[1], b[1]) + 1e-12)


def segments_intersect(a, b, c, d) -> bool:
    """Whether segments ab and cd share any point, including touching ends."""
    o1, o2 = _orientation(a, b, c), _orientation(a, b, d)
    o3, o4 = _orientation(c, d, a), _orientation(c, d, b)
    eps = 1e-12
    if ((o1 > eps and o2 < -eps) or (o1 < -eps and o2 > eps)) and \
       ((o3 > eps and o4 < -eps) or (o3 < -eps and o4 > eps)):
        return True
    return ((abs(o1) <= eps and _on_segment(a, b, c)) or (abs(o2) <= eps and _on_segment(a, b, d))
            or (abs(o3) <= eps and _on_segment(c, d, a)) or (abs(o4) <= eps and _on_segment(c, d, b)))


def validate_polygon(points) -> list[tuple[float, float]]:
    """Return a clean normalised polygon or raise GeometryError."""
    clean: list[tuple[float, float]] = []
    for point in points:
        try:
            x, y = float(point[0]), float(point[1])
        except (TypeError, ValueError, IndexError, KeyError):
            raise GeometryError("Every vertex needs two numbers, x and y.") from None
        if not (math.isfinite(x) and math.isfinite(y)):
            raise GeometryError("Vertex coordinates must be finite numbers.")
        if not (-1e-6 <= x <= 1 + 1e-6 and -1e-6 <= y <= 1 + 1e-6):
            raise GeometryError("Vertices must lie inside the video frame (0 to 1 on both axes).")
        vertex = (min(max(x, 0.0), 1.0), min(max(y, 0.0), 1.0))
        if not clean or math.dist(vertex, clean[-1]) > 1e-6:
            clean.append(vertex)
    if len(clean) > 1 and math.dist(clean[0], clean[-1]) <= 1e-6:
        clean.pop()
    if len(clean) < 3:
        raise GeometryError("A zone needs at least three different vertices.")
    if len(clean) > MAX_VERTICES:
        raise GeometryError(f"A zone can have at most {MAX_VERTICES} vertices.")
    n = len(clean)
    for i in range(n):
        for j in range(i + 1, n):
            if j == i + 1 or (i == 0 and j == n - 1):
                # Neighbouring edges always share a vertex. They only overlap
                # when the outline folds straight back on itself.
                shared, p, q = ((clean[j], clean[i], clean[(j + 1) % n]) if j == i + 1
                                else (clean[0], clean[1], clean[j]))
                u = (p[0] - shared[0], p[1] - shared[1])
                v = (q[0] - shared[0], q[1] - shared[1])
                if abs(u[0] * v[1] - u[1] * v[0]) < 1e-12 and u[0] * v[0] + u[1] * v[1] > 0:
                    raise GeometryError("The zone outline folds back on itself. Move the vertices apart.")
            elif segments_intersect(clean[i], clean[(i + 1) % n], clean[j], clean[(j + 1) % n]):
                raise GeometryError("The zone outline crosses itself. Move the vertices so that edges do not cross.")
    if polygon_area(clean) < MIN_AREA:
        raise GeometryError("The zone is too small to measure. Draw a larger area.")
    return clean


def to_pixels(points, width: int, height: int) -> np.ndarray:
    return np.asarray(points, dtype=float) * (width, height)


def open_at_frame_edges(points) -> np.ndarray:
    """Extend a normalised polygon outwards wherever a side lies on the frame edge.

    The frame edge is where the camera stops seeing, not a line that people
    cross. Without this, a person cut off by the bottom of the picture would
    stand exactly on the outline, and drift correction could put them outside.
    Sides within the picture keep their position.
    """
    p = np.asarray(points, dtype=float)
    n = len(p)

    def outward(a, b):
        for axis in (0, 1):
            for edge, direction in ((0.0, -1.0), (1.0, 1.0)):
                if abs(a[axis] - edge) < 1e-3 and abs(b[axis] - edge) < 1e-3:
                    step = np.zeros(2)
                    step[axis] = direction
                    return step
        return None

    steps = [outward(p[i], p[(i + 1) % n]) for i in range(n)]
    result = []
    for i in range(n):
        before, after = steps[i - 1], steps[i]
        if before is None and after is None:
            result.append(p[i])
        elif before is None:
            result += [p[i], p[i] + after]
        elif after is None:
            result += [p[i] + before, p[i]]
        else:  # a corner of the frame, or a vertex in the middle of its edge
            result.append(p[i] + (before if (before == after).all() else before + after))
    return np.array(result)


def signed_distance(points, polygon) -> np.ndarray:
    """Distance from each point to the polygon outline: positive inside, negative outside.

    Both arguments use the same pixel coordinates. A point on the outline has
    distance zero and counts as inside.
    """
    p = np.asarray(points, dtype=float).reshape(-1, 2)
    a = np.asarray(polygon, dtype=float)
    b = np.roll(a, -1, axis=0)
    edge = b - a
    rel = p[:, None, :] - a[None, :, :]
    length2 = np.maximum((edge ** 2).sum(axis=1), 1e-18)
    along = np.clip((rel * edge[None]).sum(axis=2) / length2, 0.0, 1.0)
    distance = np.sqrt(((rel - along[..., None] * edge[None]) ** 2).sum(axis=2)).min(axis=1)
    # Even-odd ray casting along +x.
    py = p[:, 1:2]
    straddles = (a[None, :, 1] > py) != (b[None, :, 1] > py)
    dy = np.where(edge[:, 1] == 0, 1.0, edge[:, 1])
    x_at = a[None, :, 0] + (py - a[None, :, 1]) * (edge[:, 0] / dy)[None]
    inside = (straddles & (p[:, 0:1] < x_at)).sum(axis=1) % 2 == 1
    return np.where(inside | (distance < 1e-9), distance, -distance)


def inradius(polygon, width: int, height: int) -> float:
    """Approximate radius, in pixels, of the largest circle that fits in the polygon."""
    scale = min(1.0, 512 / max(width, height))
    mask = np.zeros((int(height * scale) + 3, int(width * scale) + 3), np.uint8)
    cv2.fillPoly(mask, [np.round(np.asarray(polygon) * scale).astype(np.int32) + 1], 255)
    return float(cv2.distanceTransform(mask, cv2.DIST_L2, 5).max() / scale)
