"""Video probing, frame-by-frame decoding with real timestamps, and encoding."""
import shutil
import subprocess
import time
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from pathlib import Path

import cv2
import numpy as np

SUFFIXES = {".mp4", ".m4v", ".mov", ".avi", ".mkv", ".webm", ".ogv", ".mpg", ".mpeg"}
MAX_SIDE = 4096
MIN_SIDE = 64
SCAN_SECONDS = 8.0


class VideoError(ValueError):
    """The file cannot be used. The message is written for the person who chose it."""


@dataclass(frozen=True, slots=True)
class VideoInfo:
    width: int
    height: int
    fps: float
    duration: float | None   # seconds; None when it is not known before decoding

    def as_dict(self) -> dict:
        return asdict(self)


class FrameClock:
    """Turns stream positions into timestamps that always increase.

    Some files have no timestamps, repeat them or reset them. The last good
    time plus one frame period is used in those cases.
    """

    def __init__(self, fps: float):
        self.period = 1 / fps
        self.last: float | None = None

    def tick(self, position_ms: float) -> float:
        position = position_ms / 1000
        if self.last is None:
            self.last = position if np.isfinite(position) and position > 0 else 0.0
        elif np.isfinite(position) and position > self.last + 1e-6:
            self.last = position
        else:
            self.last += self.period
        return self.last


def open_capture(path: Path) -> cv2.VideoCapture:
    capture = cv2.VideoCapture(str(path), cv2.CAP_FFMPEG)
    if not capture.isOpened():
        capture.release()
        raise VideoError("This file could not be opened as a video. It may be damaged or use an unsupported codec. "
                         "MP4 with H.264 works reliably.")
    return capture


def frame_rate(capture: cv2.VideoCapture) -> float:
    fps = capture.get(cv2.CAP_PROP_FPS)
    return float(fps) if 1 <= fps <= 240 else 25.0


def probe(path: Path) -> tuple[VideoInfo, np.ndarray]:
    """Read the properties and the first frame of a video.

    Container metadata is not trusted alone: MPEG elementary streams can report
    less than one second for a one-minute clip. The declared length is accepted
    for formats that carry an index, otherwise frames are counted.
    """
    capture = open_capture(path)
    try:
        ok, first = capture.read()
        if not ok or first is None:
            raise VideoError("No picture could be decoded from this video. Its codec is probably not supported.")
        height, width = first.shape[:2]
        if max(width, height) > MAX_SIDE:
            raise VideoError(f"This video is {width} x {height}. The largest supported side is {MAX_SIDE} pixels.")
        if min(width, height) < MIN_SIDE:
            raise VideoError(f"This video is {width} x {height}, which is too small to detect people.")
        fps = frame_rate(capture)
        declared = capture.get(cv2.CAP_PROP_FRAME_COUNT)
        if declared > 1 and path.suffix.lower() not in {".mpg", ".mpeg"}:
            duration = float(declared / fps)
        else:
            count, deadline = 1, time.monotonic() + SCAN_SECONDS
            while capture.grab():
                count += 1
                if time.monotonic() > deadline:
                    count = 0
                    break
            duration = count / fps if count else None
    finally:
        capture.release()
    return VideoInfo(width, height, round(fps, 3), duration), first


def sampled_frames(path: Path, sample_fps: float, max_seconds: float) -> Iterator[tuple[float, np.ndarray]]:
    """Yield (timestamp, frame) at about `sample_fps`, holding one frame in memory.

    Timestamps start at zero and come from the stream. Skipped frames are
    decoded by the codec but not converted to images.
    """
    capture = open_capture(path)
    try:
        fps = frame_rate(capture)
        clock, origin, due = FrameClock(fps), None, 0.0
        step = 1 / min(sample_fps, fps)
        while capture.grab():
            stamp = clock.tick(capture.get(cv2.CAP_PROP_POS_MSEC))
            origin = stamp if origin is None else origin
            stamp -= origin
            if stamp > max_seconds:
                break
            if stamp + 0.25 / fps < due:
                continue
            ok, frame = capture.retrieve()
            if ok and frame is not None:
                due = max(due + step, stamp + step / 2)
                yield stamp, frame
    finally:
        capture.release()


def scaled_size(width: int, height: int, minimum: int = 0, maximum: int = 1280) -> tuple[int, int]:
    """Output size with even sides, which H.264 needs, and an unchanged aspect ratio."""
    scale = 1.0
    if width > maximum:
        scale = maximum / width
    elif width < minimum:
        scale = minimum / width
    return max(2, round(width * scale / 2) * 2), max(2, round(height * scale / 2) * 2)


class VideoWriter:
    """Browser-playable video: H.264 through ffmpeg, or VP8 through OpenCV without it."""

    def __init__(self, stem: Path, size: tuple[int, int], fps: float):
        self.size = size
        self._process = self._writer = None
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg:
            self.path = stem.with_suffix(".mp4")
            self._process = subprocess.Popen(
                [ffmpeg, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24",
                 "-s", f"{size[0]}x{size[1]}", "-r", f"{fps:.5f}", "-i", "-", "-an", "-c:v", "libx264",
                 "-preset", "veryfast", "-crf", "22", "-g", "20", "-threads", "2", "-pix_fmt", "yuv420p",
                 "-movflags", "+faststart", str(self.path)],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            self.path = stem.with_suffix(".webm")
            self._writer = cv2.VideoWriter(str(self.path), cv2.CAP_FFMPEG, cv2.VideoWriter_fourcc(*"VP80"), fps, size)

    def write(self, frame: np.ndarray) -> None:
        if self._process:
            try:
                self._process.stdin.write(frame.tobytes())
            except OSError as error:
                raise RuntimeError("The video encoder stopped. The disk may be full.") from error
        else:
            self._writer.write(frame)

    def close(self) -> Path:
        if self._process:
            try:
                self._process.stdin.close()
            except OSError:
                pass
            failed = self._process.wait(timeout=120) != 0
        else:
            self._writer.release()
            failed = False
        if failed or not self.path.is_file() or not self.path.stat().st_size:
            raise RuntimeError("The output video could not be written. The disk may be full.")
        return self.path

    def abort(self) -> None:
        if self._process:
            self._process.kill()
            self._process.wait()
            try:
                self._process.stdin.close()
            except OSError:
                pass
        else:
            self._writer.release()


def read_jpeg(path: Path) -> np.ndarray:
    # imread cannot open paths with non-ASCII characters on Windows.
    return cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)


def encode(image: np.ndarray, suffix: str = ".jpg", quality: int = 90) -> bytes:
    options = [cv2.IMWRITE_JPEG_QUALITY, quality] if suffix == ".jpg" else []
    ok, data = cv2.imencode(suffix, image, options)
    if not ok:
        raise RuntimeError("Image encoding failed.")
    return data.tobytes()
