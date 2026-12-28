"""The processing stage: decode, detect, register, track and store.

Runs once per video. It reads one frame at a time and writes tracked
observations and a small preview video to disk. Spatial analytics are computed
from those files later, without the video or the detector.
"""
import json
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

import cv2
import numpy as np

from .observations import Observations, RowWriter, read_rows
from .registration import IDENTITY, Registration, move_boxes
from .render import blur_people
from .tracking import Tracker, TrackerSettings
from .video import VideoInfo, VideoWriter, encode, sampled_frames, scaled_size

DRIFT_CHECK_S = 2.0       # how often a camera declared as fixed is checked
DRIFT_WARNING = 0.02      # share of the frame width
BACKGROUND_FRAMES = 11


class Cancelled(Exception):
    pass


@dataclass(frozen=True, slots=True)
class PipelineSettings:
    confidence: float = 0.30
    sample_fps: float = 8.0
    max_seconds: float = 600.0
    max_lost_s: float = 1.5
    correct_motion: bool = False
    blur_people: bool = False


class BackgroundPlate:
    """Temporal median of frames spread over the video, which removes most moving people."""

    def __init__(self, count: int = BACKGROUND_FRAMES):
        self.count, self.stride, self.seen, self.frames = count, 1, 0, []

    def wants_next(self) -> bool:
        self.seen += 1
        return (self.seen - 1) % self.stride == 0

    def add(self, frame: np.ndarray) -> None:
        self.frames.append(frame)
        if len(self.frames) >= 2 * self.count:
            self.frames, self.stride = self.frames[::2], self.stride * 2

    def image(self) -> np.ndarray:
        """For each pixel, the colour whose brightness is the median over time."""
        stack = np.stack(self.frames)
        brightness = stack.sum(axis=3, dtype=np.uint16)
        middle = np.argsort(brightness, axis=0, kind="stable")[len(stack) // 2]
        return np.take_along_axis(stack, middle[None, :, :, None], axis=0)[0]


def run(video: Path, info: VideoInfo, settings: PipelineSettings, detector, out: Path,
        progress: Callable[[float, int, int], None] = lambda *_: None,
        cancelled: Callable[[], bool] = lambda: False) -> dict:
    """Process a video into `out` and return the run record, also saved as run.json."""
    tracker = Tracker(TrackerSettings(confidence=settings.confidence, max_lost_s=settings.max_lost_s,
                                      low_confidence=min(0.10, settings.confidence)))
    size = scaled_size(info.width, info.height)
    to_preview = np.diag([size[0] / info.width, size[1] / info.height, 1.0])
    expected = min(info.duration or settings.max_seconds, settings.max_seconds)
    playback_fps = min(settings.sample_fps, info.fps)
    rows = RowWriter(out / "tracks.bin")
    writer = VideoWriter(out / "preview", size, playback_fps)
    background, times, inference = BackgroundPlate(), [], []
    spent = dict.fromkeys(("decode", "inference", "motion", "tracking", "preview"), 0.0)
    registration, transform, next_check, detections_total = None, IDENTITY, 0.0, 0
    started = time.perf_counter()

    def lap(stage: str, since: float) -> float:
        now = time.perf_counter()
        spent[stage] += now - since
        return now

    try:
        frames = sampled_frames(video, settings.sample_fps, settings.max_seconds)
        mark = time.perf_counter()
        for index, (stamp, frame) in enumerate(frames):
            if cancelled():
                raise Cancelled
            if frame.shape[:2] != (info.height, info.width):
                frame = cv2.resize(frame, (info.width, info.height))
            mark = lap("decode", mark)
            people, elapsed = detector.detect(frame, tracker.settings.low_confidence)
            inference.append(elapsed)
            mark = lap("inference", mark)

            if registration is None:
                registration, next_check = Registration(frame, people), DRIFT_CHECK_S
            elif settings.correct_motion or stamp >= next_check:
                measured = registration.measure(frame, people)
                next_check = stamp + DRIFT_CHECK_S
                if settings.correct_motion:
                    transform = registration.last if measured is None else measured
            mark = lap("motion", mark)

            located = people.copy()
            located[:, :4] = move_boxes(people[:, :4], transform)
            detections_total += int((people[:, 4] >= settings.confidence).sum())
            for item in tracker.update(index, stamp, located):
                rows.write(*item)
            times.append(stamp)
            mark = lap("tracking", mark)

            if settings.blur_people:
                hidden = [t.motion.box for t in tracker.active if t.last_seen < stamp]
                inverse = cv2.invertAffineTransform(transform)
                blur_people(frame, people[:, :4])
                blur_people(frame, move_boxes(np.array(hidden).reshape(-1, 4), inverse))
            picture = small = cv2.resize(frame, size, interpolation=cv2.INTER_AREA)
            if settings.correct_motion:
                matrix = (to_preview @ np.vstack((transform, (0, 0, 1))) @ np.linalg.inv(to_preview))[:2]
                picture = cv2.warpAffine(small, matrix, size)
            writer.write(picture)
            if background.wants_next():
                # Outside the current view the plate shows the first frame instead of black.
                background.add(cv2.warpAffine(small, matrix, size, dst=background.frames[0].copy(),
                                              borderMode=cv2.BORDER_TRANSPARENT)
                               if settings.correct_motion and background.frames else picture)
            mark = lap("preview", mark)
            progress(min(0.99, stamp / expected if expected else 0.0), index + 1, tracker.confirmed_count)
        if not times:
            raise RuntimeError("No frames could be decoded from this video.")
        preview = writer.close()
        writer = None
        rows.close()
        (out / "background.jpg").write_bytes(encode(background.image()))
        np.save(out / "times.npy", np.array(times))
    finally:
        rows.close()
        if writer:
            writer.abort()

    wall = time.perf_counter() - started
    motion = registration.report
    record = {
        "width": info.width, "height": info.height, "source_fps": info.fps,
        "preview": preview.name, "preview_fps": playback_fps, "preview_size": list(size),
        "settings": asdict(settings), "detections": detections_total, "tracks": tracker.confirmed_count,
        "camera": {"checked_frames": motion.measured, "failed_frames": motion.failed,
                   "max_shift_share": round(motion.max_shift, 4), "corrected": settings.correct_motion},
        "performance": {
            "frames": len(times), "video_s": round(times[-1], 3), "wall_s": round(wall, 2),
            "frames_per_s": round(len(times) / wall, 2), "realtime_factor": round(times[-1] / wall, 2),
            "inference_ms_median": round(float(np.median(inference)), 1),
            "inference_ms_p95": round(float(np.percentile(inference, 95)), 1),
            "stage_ms": {k: round(v / len(times) * 1000, 1) for k, v in spent.items()},
        },
        "warnings": warnings(settings, motion, tracker.confirmed_count),
    }
    (out / "run.json").write_text(json.dumps(record, indent=1), encoding="utf-8")
    return record


def warnings(settings: PipelineSettings, motion, tracks: int) -> list[str]:
    found = []
    unmatched = motion.failed / motion.measured if motion.measured else 0.0
    if unmatched > 0.25:
        found.append(f"The view could not be matched to the first frame in {unmatched:.0%} of the checked frames. "
                     "The camera moves too much, or the video has cuts. Zone results are not reliable.")
    elif not settings.correct_motion and motion.max_shift > DRIFT_WARNING:
        found.append(f"The camera moved by up to {motion.max_shift:.1%} of the frame width. "
                     "Turn on camera drift correction and run the analysis again.")
    if not tracks:
        found.append("No people were tracked. Try a lower detection confidence, or footage where people appear larger.")
    return found


def load(directory: Path) -> tuple[dict, Observations]:
    record = json.loads((directory / "run.json").read_text(encoding="utf-8"))
    return record, Observations(record["width"], record["height"], np.load(directory / "times.npy"),
                                read_rows(directory / "tracks.bin"))
