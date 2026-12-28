"""Image-space occupancy heatmap built from tracked ground contact points.

Each detection adds the time its frame represents to the cell under its ground
point, so the map measures person-seconds and does not change meaning with the
sampling rate. Values are person-seconds per 1 % of the image area. Without a
camera calibration this is not a density in people per square metre.
"""
import cv2
import numpy as np
from scipy.ndimage import gaussian_filter

from .observations import Observations, ground_points

GRID_WIDTH = 192
COLORMAP = cv2.COLORMAP_INFERNO
INK = (61, 31, 14)  # BGR


def accumulate(obs: Observations, start: float | None = None, end: float | None = None,
               grid_width: int = GRID_WIDTH) -> np.ndarray:
    """Person-seconds in each grid cell for frames with start <= time <= end."""
    grid_height = max(1, round(grid_width * obs.height / obs.width))
    grid = np.zeros((grid_height, grid_width))
    if not len(obs.rows):
        return grid
    frames = obs.rows["frame"]
    times = obs.times[frames]
    keep = np.ones(len(frames), dtype=bool)
    if start is not None:
        keep &= times >= start
    if end is not None:
        keep &= times <= end
    points = ground_points(obs.rows[keep])
    columns = np.clip((points[:, 0] / obs.width * grid_width).astype(int), 0, grid_width - 1)
    lines = np.clip((points[:, 1] / obs.height * grid_height).astype(int), 0, grid_height - 1)
    np.add.at(grid, (lines, columns), obs.frame_weights()[frames[keep]])
    return grid


def smooth(grid: np.ndarray, sigma_share: float) -> np.ndarray:
    """Gaussian smoothing that keeps the total. Sigma is a share of the frame width."""
    return gaussian_filter(grid, sigma_share * grid.shape[1], mode="reflect") if sigma_share > 0 else grid


def density(grid: np.ndarray) -> np.ndarray:
    """Convert person-seconds per cell to person-seconds per 1 % of the image."""
    return grid * grid.size / 100


def legend_maximum(values: np.ndarray) -> float:
    """Top of the colour scale: the maximum rounded up to two significant digits."""
    top = float(values.max()) if values.size else 0.0
    if top <= 0:
        return 0.0
    step = 10 ** (np.floor(np.log10(top)) - 1)
    return float(f"{np.ceil(top / step - 1e-9) * step:.6g}")


def ramp(levels: np.ndarray) -> np.ndarray:
    """Colours for levels 0..1. The darkest end of the map is skipped to stay visible on video."""
    index = np.round(60 + np.clip(levels, 0, 1) * 185).astype(np.uint8)
    return cv2.applyColorMap(index.reshape(-1, 1), COLORMAP).reshape(*levels.shape, 3)


def alpha(levels: np.ndarray) -> np.ndarray:
    """Opacity for levels 0..1. Areas with almost no presence stay transparent."""
    return np.clip(levels / 0.12, 0, 1) ** 0.8


def overlay(values: np.ndarray, maximum: float, width: int, height: int) -> np.ndarray:
    """BGRA image of the heatmap alone."""
    levels = np.clip(values / maximum, 0, 1) if maximum > 0 else np.zeros_like(values)
    levels = np.clip(cv2.resize(levels.astype(np.float32), (width, height), interpolation=cv2.INTER_CUBIC), 0, 1)
    return np.dstack((ramp(levels), np.round(alpha(levels) * 255).astype(np.uint8)))


def composite(reference: np.ndarray, layer: np.ndarray, opacity: float) -> np.ndarray:
    a = layer[..., 3:].astype(np.float32) / 255 * opacity
    return np.round(reference * (1 - a) + layer[..., :3] * a).astype(np.uint8)


def export_image(reference: np.ndarray, values: np.ndarray, opacity: float, caption: str) -> np.ndarray:
    """Heatmap over the reference frame with its scale and time range printed below."""
    height, width = reference.shape[:2]
    maximum = legend_maximum(values)
    picture = composite(reference, overlay(values, maximum, width, height), opacity)
    s = width / 960
    canvas = np.full((height + round(92 * s), width, 3), 255, np.uint8)
    canvas[:height] = picture
    left, top, bar_w, bar_h = round(20 * s), height + round(40 * s), round(300 * s), round(12 * s)
    canvas[top:top + bar_h, left:left + bar_w] = ramp(np.linspace(0, 1, bar_w))[None]

    def put(text, x, y, size=0.46):
        cv2.putText(canvas, text, (round(x * s), height + round(y * s)), cv2.FONT_HERSHEY_SIMPLEX, size * s, INK,
                    max(1, round(s)), cv2.LINE_AA)

    put("Person-seconds per 1 % of the image area", 20, 28)
    put("0", 20, 72)
    put(f"{maximum:g}", 320 - 9 * len(f"{maximum:g}"), 72)
    put(caption, 380, 28)
    put("Image-space occupancy from detected ground points. Not people per square metre.", 380, 52, 0.4)
    put("TerminalFlow", 380, 74, 0.4)
    return canvas
