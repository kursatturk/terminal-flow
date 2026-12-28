"""Anonymous multi-object tracking inside one video.

The association follows the idea of ByteTrack (Zhang et al., 2022): match
confident detections first, then use weak detections only to continue tracks
that already exist. Motion is predicted by a constant-velocity Kalman filter
that uses the real time between frames. Lost tracks are matched with enlarged
boxes, as in C-BIoU (Yang et al., 2023). No appearance features are used, so a
track number says nothing about who a person is.
"""
from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import linear_sum_assignment

from .detection import iou_matrix

ACCELERATION = np.array([1.5, 1.0, 0.4, 0.4])     # box heights per s^2, for cx, cy, w, h
MEASUREMENT = np.array([0.04, 0.05, 0.06, 0.06])  # box heights


@dataclass(frozen=True, slots=True)
class TrackerSettings:
    confidence: float = 0.30       # confident detections, first association
    low_confidence: float = 0.10   # weak detections, second association
    confirm_hits: int = 3          # consecutive detections before a track counts
    max_lost_s: float = 1.5        # how long a hidden person is remembered
    min_iou: float = 0.20
    min_iou_weak: float = 0.40
    lost_buffer: float = 0.25      # enlargement of boxes when matching lost tracks


class BoxFilter:
    """Kalman filter for centre and size, with independent axes and constant velocity."""

    def __init__(self, box):
        z = self._measure(box)
        h = max(z[3], 1.0)
        self.mean = np.column_stack((z, np.zeros(4)))      # value and rate per axis
        self.cov = np.zeros((4, 2, 2))
        self.cov[:, 0, 0] = (2 * MEASUREMENT * h) ** 2
        self.cov[:, 1, 1] = (np.array([1.2, 0.6, 0.2, 0.2]) * h) ** 2

    @staticmethod
    def _measure(box) -> np.ndarray:
        x1, y1, x2, y2 = (float(v) for v in box[:4])
        return np.array([(x1 + x2) / 2, (y1 + y2) / 2, x2 - x1, y2 - y1])

    def predict(self, dt: float) -> None:
        h = max(self.mean[3, 0], 1.0)
        f = np.array([[1.0, dt], [0.0, 1.0]])
        q = np.array([[dt ** 4 / 4, dt ** 3 / 2], [dt ** 3 / 2, dt ** 2]])
        self.mean = self.mean @ f.T
        self.cov = f @ self.cov @ f.T + ((ACCELERATION * h) ** 2)[:, None, None] * q
        self.mean[2:, 0] = np.maximum(self.mean[2:, 0], 1.0)

    def update(self, box) -> None:
        z = self._measure(box)
        r = (MEASUREMENT * max(z[3], 1.0)) ** 2
        gain = self.cov[:, :, 0] / (self.cov[:, 0, 0] + r)[:, None]
        self.mean = self.mean + gain * (z - self.mean[:, 0])[:, None]
        self.cov = self.cov - gain[:, :, None] * self.cov[:, None, 0, :]

    @property
    def box(self) -> np.ndarray:
        cx, cy, w, h = self.mean[:, 0]
        return np.array([cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2])


@dataclass(slots=True)
class Track:
    motion: BoxFilter
    last_seen: float
    id: int | None = None                       # assigned on confirmation
    pending: list = field(default_factory=list)  # observations made before confirmation
    hits: int = 1


def enlarge(boxes: np.ndarray, share: float) -> np.ndarray:
    boxes = np.asarray(boxes, dtype=float).reshape(-1, 4)
    margin = (boxes[:, 2:] - boxes[:, :2]) * share
    return np.hstack((boxes[:, :2] - margin, boxes[:, 2:] + margin))


def assign(score: np.ndarray, minimum: float) -> list[tuple[int, int]]:
    """Best one-to-one matching with every accepted pair at or above `minimum`."""
    if not score.size:
        return []
    usable = np.where(score >= minimum, score, 0.0)
    lines, columns = linear_sum_assignment(-usable)
    return [(int(i), int(j)) for i, j in zip(lines, columns) if score[i, j] >= minimum]


class Tracker:
    """Call `update` once per analysed frame with increasing timestamps."""

    def __init__(self, settings: TrackerSettings = TrackerSettings()):
        self.settings = settings
        self.active: list[Track] = []     # confirmed tracks, visible or briefly lost
        self.tentative: list[Track] = []
        self.confirmed_count = 0
        self._time: float | None = None

    def update(self, frame: int, time: float, detections: np.ndarray) -> list[tuple[int, int, np.ndarray, float]]:
        """Return (frame, track id, box, score) for confirmed tracks.

        When a track is confirmed, the earlier observations that led to it are
        returned as well, with their own frame numbers.
        """
        s = self.settings
        if self._time is not None and time <= self._time:
            raise ValueError("Timestamps must increase.")
        step = 0.0 if self._time is None else time - self._time
        self._time = time
        self.active = [t for t in self.active if time - t.last_seen <= s.max_lost_s]
        for track in self.active + self.tentative:
            track.motion.predict(step)

        detections = np.asarray(detections, dtype=float).reshape(-1, 5)
        strong = detections[detections[:, 4] >= s.confidence]
        weak = detections[(detections[:, 4] >= s.low_confidence) & (detections[:, 4] < s.confidence)]
        output: list[tuple[int, int, np.ndarray, float]] = []

        # 1. Confident detections against every confirmed track.
        visible = np.array([time - t.last_seen <= step + 1e-9 for t in self.active], dtype=bool)
        predicted = np.array([t.motion.box for t in self.active]).reshape(-1, 4)
        score = iou_matrix(predicted, strong[:, :4])
        if (~visible).any() and len(strong):
            score[~visible] = iou_matrix(enlarge(predicted[~visible], s.lost_buffer),
                                         enlarge(strong[:, :4], s.lost_buffer))
        matched_tracks, matched_strong = set(), set()
        for i, j in assign(score, s.min_iou):
            self._observe(self.active[i], frame, time, strong[j], output)
            matched_tracks.add(i)
            matched_strong.add(j)

        # 2. Weak detections may only continue tracks seen in the previous frame.
        rest = [i for i in range(len(self.active)) if i not in matched_tracks and visible[i]]
        for i, j in assign(iou_matrix(predicted[rest], weak[:, :4]), s.min_iou_weak):
            self._observe(self.active[rest[i]], frame, time, weak[j], output)

        # 3. Remaining confident detections against unconfirmed tracks.
        left = [j for j in range(len(strong)) if j not in matched_strong]
        boxes = np.array([t.motion.box for t in self.tentative]).reshape(-1, 4)
        surviving, used = [], set()
        for i, j in assign(iou_matrix(boxes, strong[left][:, :4]), s.min_iou):
            track = self.tentative[i]
            used.add(left[j])
            track.hits += 1
            self._observe(track, frame, time, strong[left[j]], output)
            if track.hits >= s.confirm_hits:
                self._confirm(track, output)
            else:
                surviving.append(track)
        self.tentative = surviving  # an unconfirmed track that misses once is dropped

        # 4. Whatever is left may start a track, unless it duplicates one that was just seen.
        current = [t.motion.box for t in self.active if t.last_seen == time]
        for j in left:
            if j in used or (current and iou_matrix([strong[j, :4]], current).max() > 0.7):
                continue
            track = Track(BoxFilter(strong[j]), time, pending=[(frame, strong[j, :4].copy(), float(strong[j, 4]))])
            if s.confirm_hits <= 1:
                self._confirm(track, output)
            else:
                self.tentative.append(track)
        return output

    def _observe(self, track: Track, frame: int, time: float, detection: np.ndarray, output: list) -> None:
        track.motion.update(detection)
        track.last_seen = time
        box, score = detection[:4].copy(), float(detection[4])
        if track.id is None:
            track.pending.append((frame, box, score))
        else:
            output.append((frame, track.id, box, score))

    def _confirm(self, track: Track, output: list) -> None:
        self.confirmed_count += 1
        track.id = self.confirmed_count
        output += [(f, track.id, box, score) for f, box, score in track.pending]
        track.pending = []
        self.active.append(track)
