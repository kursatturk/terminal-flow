"""Drawing on video frames: person blurring and the annotated export."""
from collections.abc import Callable
from pathlib import Path

import cv2
import numpy as np

from .analytics import Analysis
from .geometry import to_pixels
from .video import VideoWriter, open_capture, scaled_size

# Same order as the zone colours in frontend/style.css, as RGB.
ZONE_COLORS = ["#1f6fd6", "#00a58a", "#6a4ce2", "#d6589a", "#4b8b1f", "#b36be0", "#0b7fa8", "#9c5a12"]
WHITE, NAVY = (255, 255, 255), (61, 31, 14)
TRAIL_S = 2.0


def bgr(color: str) -> tuple[int, int, int]:
    return int(color[5:7], 16), int(color[3:5], 16), int(color[1:3], 16)


def blur_people(image: np.ndarray, boxes: np.ndarray) -> None:
    """Remove detail inside each box, in place. The whole person is covered, not only the face."""
    height, width = image.shape[:2]
    for x1, y1, x2, y2 in np.asarray(boxes, dtype=float).reshape(-1, 4):
        margin = 0.06 * (x2 - x1)
        left, right = max(0, int(x1 - margin)), min(width, int(x2 + margin) + 1)
        top, bottom = max(0, int(y1 - margin)), min(height, int(y2 + margin) + 1)
        if right - left < 2 or bottom - top < 2:
            continue
        patch = image[top:bottom, left:right]
        cells = 5, max(3, min(14, round(5 * (bottom - top) / (right - left))))
        small = cv2.resize(patch, cells, interpolation=cv2.INTER_AREA)
        image[top:bottom, left:right] = cv2.resize(small, (right - left, bottom - top), interpolation=cv2.INTER_LINEAR)


def label(image, text: str, x: int, y: int, color, scale: float) -> None:
    """Text on a solid plate whose top-left corner is at x, y, kept inside the image."""
    size, thickness = 0.42 * scale, max(1, round(scale))
    (w, h), base = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, size, thickness)
    pad = round(4 * scale)
    x = int(min(max(0, x), max(0, image.shape[1] - w - 2 * pad)))
    y = int(min(max(0, y), max(0, image.shape[0] - h - base - 2 * pad)))
    cv2.rectangle(image, (x, y), (x + w + 2 * pad, y + h + base + pad), color, -1)
    cv2.putText(image, text, (x + pad, y + h + pad), cv2.FONT_HERSHEY_SIMPLEX, size, WHITE, thickness, cv2.LINE_AA)


def ascii_text(text: str) -> str:
    """OpenCV's built-in font only has ASCII characters."""
    return text.encode("ascii", "replace").decode()


def render_annotated(preview: Path, preview_fps: float, analysis: Analysis, stem: Path,
                     cancelled: Callable[[], bool] = lambda: False) -> Path:
    """Draw zones, live counts, boxes and short trails on the stored preview video."""
    obs = analysis.obs
    capture = open_capture(preview)
    writer = None
    try:
        by_frame: dict[int, list] = {}
        for row in np.sort(obs.rows, order=["frame", "track"]):
            by_frame.setdefault(int(row["frame"]), []).append(row)
        size = scaled_size(obs.width, obs.height, minimum=960)
        ratio, scale = size[0] / obs.width, size[0] / 960
        polygons = [np.round(to_pixels(z.points, *size)).astype(np.int32) for z in analysis.zones]
        colors = [bgr(ZONE_COLORS[z.color]) for z in analysis.zones]
        trails: dict[int, list] = {}
        writer = VideoWriter(stem, size, preview_fps)
        for k, now in enumerate(obs.times.tolist()):
            ok, frame = capture.read()
            if not ok or cancelled():
                break
            image = cv2.resize(frame, size, interpolation=cv2.INTER_LINEAR)
            tint = image.copy()
            for polygon, color in zip(polygons, colors):
                cv2.fillPoly(tint, [polygon], color)
            image = cv2.addWeighted(tint, 0.14, image, 0.86, 0)
            for polygon, color in zip(polygons, colors):
                cv2.polylines(image, [polygon], True, color, max(1, round(2 * scale)), cv2.LINE_AA)
            for row in by_frame.get(k, []):
                x1, y1, x2, y2 = (float(row[c]) * ratio for c in ("x1", "y1", "x2", "y2"))
                track = int(row["track"])
                trail = trails.setdefault(track, [])
                trail.append((now, (round((x1 + x2) / 2), round(y2))))
                cv2.rectangle(image, (round(x1), round(y1)), (round(x2), round(y2)), WHITE, max(1, round(scale)),
                              cv2.LINE_AA)
                label(image, str(track), round(x1), round(y1 - 18 * scale), NAVY, 0.9 * scale)
            for track in list(trails):
                trails[track] = [p for p in trails[track] if now - p[0] <= TRAIL_S]
                if not trails[track]:
                    del trails[track]
                    continue
                path = np.array([p for _, p in trails[track]], np.int32)
                end = tuple(int(v) for v in path[-1])
                cv2.polylines(image, [path], False, NAVY, max(3, round(4 * scale)), cv2.LINE_AA)
                cv2.polylines(image, [path], False, WHITE, max(1, round(2 * scale)), cv2.LINE_AA)
                cv2.circle(image, end, round(5 * scale), NAVY, -1, cv2.LINE_AA)
                cv2.circle(image, end, round(3 * scale), WHITE, -1, cv2.LINE_AA)
            for zone, polygon, color in zip(analysis.zones, polygons, colors):
                top = polygon[polygon[:, 1].argmin()]
                label(image, ascii_text(f"{zone.name}: {int(analysis.series[zone.id][k])}"), int(top[0]),
                      int(top[1] + 3 * scale), color, scale)
            label(image, f"{int(now // 60)}:{now % 60:04.1f}", size[0], size[1], NAVY, scale)
            writer.write(image)
        path, writer = writer.close(), None
        return path
    finally:
        capture.release()
        if writer:
            writer.abort()
