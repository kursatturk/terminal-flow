"""Compact storage for tracked observations.

One analysis writes one row per confirmed track per analysed frame. Rows are
appended to disk while the video is processed, so memory use does not grow
with the length of the video.
"""
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ROW = np.dtype([("frame", "<i4"), ("track", "<i4"), ("x1", "<f4"), ("y1", "<f4"),
                ("x2", "<f4"), ("y2", "<f4"), ("score", "<f4")])


@dataclass(slots=True)
class Observations:
    """Everything the spatial analytics need. Boxes are in reference-frame pixels."""
    width: int
    height: int
    times: np.ndarray   # timestamp of each analysed frame, seconds
    rows: np.ndarray    # structured array of ROW, any order

    def __post_init__(self):
        self.times = np.asarray(self.times, dtype=float)
        if len(self.times) > 1 and (np.diff(self.times) <= 0).any():
            raise ValueError("Frame timestamps must increase.")

    @property
    def nominal_step(self) -> float:
        """Typical time between analysed frames."""
        return float(np.median(np.diff(self.times))) if len(self.times) > 1 else 0.0

    @property
    def max_step(self) -> float:
        """Longest interval that one frame may represent. Longer gaps are unobserved."""
        return max(1.0, 3 * self.nominal_step)

    def frame_weights(self) -> np.ndarray:
        """Seconds represented by each frame.

        A frame stands for the time until the next one. The last frame stands
        for one typical step. Time beyond `max_step` counts as unobserved and
        gets no weight, so a gap in the recording is not filled with a guess.
        """
        if not len(self.times):
            return np.zeros(0)
        steps = np.append(np.diff(self.times), self.nominal_step)
        return np.minimum(steps, self.max_step)

    def tracks(self) -> dict[int, np.ndarray]:
        """Rows of each track in time order."""
        if not len(self.rows):
            return {}
        rows = self.rows[np.lexsort((self.rows["frame"], self.rows["track"]))]
        ids, starts = np.unique(rows["track"], return_index=True)
        return {int(i): part for i, part in zip(ids, np.split(rows, starts[1:]))}


def ground_points(rows: np.ndarray) -> np.ndarray:
    """Bottom centre of each box, the approximate point where the person stands."""
    return np.column_stack(((rows["x1"] + rows["x2"]) / 2, rows["y2"])).astype(float)


class RowWriter:
    """Append-only binary file of ROW records."""

    def __init__(self, path: Path):
        self._file = open(path, "wb")
        self.count = 0

    def write(self, frame: int, track: int, box, score: float) -> None:
        self._file.write(np.array([(frame, track, *box, score)], dtype=ROW).tobytes())
        self.count += 1

    def close(self) -> None:
        self._file.close()


def read_rows(path: Path) -> np.ndarray:
    return np.fromfile(path, dtype=ROW)
