"""Synthetic trajectories and videos with known expected results. None of this is real footage."""
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.observations import ROW, Observations  # noqa: E402
from app.zones import parse_zones  # noqa: E402

WIDTH, HEIGHT = 1000, 500
BOX_W, BOX_H = 40, 100


def make_obs(times, paths: dict, width=WIDTH, height=HEIGHT) -> Observations:
    """`paths` maps a track number to {frame: (x, y) of the ground point}."""
    rows = [(k, track, x - BOX_W / 2, y - BOX_H, x + BOX_W / 2, y, 0.9)
            for track, points in paths.items() for k, (x, y) in points.items()]
    return Observations(width, height, np.asarray(times, float), np.array(rows, dtype=ROW))


def walk(times, x_at, y=300, frames=None) -> dict:
    """Ground points along a horizontal line. `x_at` maps time to x in pixels."""
    return {k: (x_at(t), y) for k, t in enumerate(times) if frames is None or k in frames}


def rectangle(name, x1, x2, y1=0.2, y2=0.9, capacity=2, **extra) -> dict:
    return {"name": name, "capacity": capacity, "points": [[x1, y1], [x2, y1], [x2, y2], [x1, y2]], **extra}


@pytest.fixture
def ab():
    """Two zones side by side with a gap: A from x=200 to 400, B from x=600 to 800."""
    return parse_zones([rectangle("A", 0.2, 0.4, id="a"), rectangle("B", 0.6, 0.8, id="b")])


class BlobDetector:
    """Stands in for the neural network: reports red rectangles as people."""

    def __init__(self, delay=0.0):
        self.delay = delay

    def detect(self, image, confidence):
        import time
        time.sleep(self.delay)
        mask = ((image[:, :, 2] > 150) & (image[:, :, 1] < 90) & (image[:, :, 0] < 90)).astype(np.uint8)
        count, _, stats, _ = cv2.connectedComponentsWithStats(mask)
        boxes = [(x, y, x + w, y + h, 0.9) for x, y, w, h, area in stats[1:count] if area > 60]
        return np.array(boxes, float).reshape(-1, 5), 1.0


def write_video(path: Path, seconds=4.0, fps=10, size=(320, 240), walkers=True) -> Path:
    """A red block crosses a textured background from left to right."""
    rng = np.random.default_rng(3)
    background = cv2.resize(rng.integers(90, 220, (24, 32, 1), np.uint8).repeat(3, 2), size,
                            interpolation=cv2.INTER_NEAREST)
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), fps, size)
    total = int(seconds * fps)
    for k in range(total):
        frame = background.copy()
        if walkers:
            x = int(20 + (size[0] - 70) * k / total)
            cv2.rectangle(frame, (x, 90), (x + 28, 170), (30, 30, 230), -1)
        writer.write(frame)
    writer.release()
    return path


@pytest.fixture(scope="session")
def synthetic_video(tmp_path_factory) -> Path:
    return write_video(tmp_path_factory.mktemp("video") / "walk.avi")
