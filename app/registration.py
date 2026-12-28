"""Alignment of slightly moving footage with the reference frame.

Fixed zones need a fixed view. Handheld or vibrating cameras move by a few
percent of the frame, which this module measures with ORB features and
corrects with a rotation and a shift. A camera that pans, zooms or travels
cannot be corrected this way, and such frames are reported.
"""
from dataclasses import dataclass

import cv2
import numpy as np

WORK_WIDTH = 640
MIN_INLIERS = 25
MAX_SHIFT = 0.15       # share of the frame
SCALE_LIMITS = (0.93, 1.07)
IDENTITY = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])


@dataclass(slots=True)
class MotionReport:
    measured: int = 0
    failed: int = 0
    max_shift: float = 0.0   # largest shift of the frame centre, share of the frame width


def rigid_fit(source: np.ndarray, target: np.ndarray) -> np.ndarray:
    """Least-squares rotation and translation from source to target points."""
    a, b = source.mean(axis=0), target.mean(axis=0)
    u, _, vt = np.linalg.svd((source - a).T @ (target - b))
    rotation = vt.T @ np.diag([1.0, np.sign(np.linalg.det(vt.T @ u.T))]) @ u.T
    return np.column_stack((rotation, b - rotation @ a))


class Registration:
    def __init__(self, reference: np.ndarray, people: np.ndarray):
        self.height, self.width = reference.shape[:2]
        self.scale = min(1.0, WORK_WIDTH / self.width)
        self._orb = cv2.ORB_create(1500)
        self._matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
        self._reference = self._features(reference, people)
        self.last = IDENTITY.copy()
        self.report = MotionReport()

    def _features(self, image: np.ndarray, people: np.ndarray):
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        if self.scale < 1:
            gray = cv2.resize(gray, None, fx=self.scale, fy=self.scale, interpolation=cv2.INTER_AREA)
        mask = np.full(gray.shape, 255, np.uint8)
        for x1, y1, x2, y2 in np.asarray(people)[:, :4] * self.scale:  # people move, so ignore them
            mask[int(y1):int(y2) + 1, int(x1):int(x2) + 1] = 0
        keypoints, descriptors = self._orb.detectAndCompute(gray, mask)
        return np.float32([k.pt for k in keypoints]).reshape(-1, 2), descriptors

    def measure(self, image: np.ndarray, people: np.ndarray) -> np.ndarray | None:
        """Transform from this frame to the reference frame in full-size pixels, or None."""
        self.report.measured += 1
        matrix = self._estimate(*self._features(image, people))
        if matrix is None:
            self.report.failed += 1
            return None
        centre = np.array([self.width / 2, self.height / 2])
        shift = matrix @ (*centre, 1.0) - centre
        share = float(np.hypot(*shift) / self.width)
        self.report.max_shift = max(self.report.max_shift, share)
        self.last = matrix
        return matrix

    def _estimate(self, points, descriptors) -> np.ndarray | None:
        reference, reference_descriptors = self._reference
        if descriptors is None or reference_descriptors is None or len(points) < 2 or len(reference) < 2:
            return None
        pairs = [p for p in self._matcher.knnMatch(descriptors, reference_descriptors, k=2) if len(p) == 2]
        good = [a for a, b in pairs if a.distance < 0.75 * b.distance]
        if len(good) < MIN_INLIERS:
            return None
        source = points[[m.queryIdx for m in good]]
        target = reference[[m.trainIdx for m in good]]
        similar, inliers = cv2.estimateAffinePartial2D(source, target, method=cv2.RANSAC, ransacReprojThreshold=2.0)
        if similar is None or inliers.sum() < MIN_INLIERS:
            return None
        zoom = float(np.hypot(similar[0, 0], similar[1, 0]))
        keep = inliers.ravel().astype(bool)
        matrix = rigid_fit(source[keep].astype(float), target[keep].astype(float))
        matrix[:, 2] /= self.scale
        centre = np.array([self.width / 2, self.height / 2])
        shift = np.abs(matrix @ (*centre, 1.0) - centre) / (self.width, self.height)
        if not SCALE_LIMITS[0] <= zoom <= SCALE_LIMITS[1] or shift.max() > MAX_SHIFT:
            return None
        return matrix


def move_boxes(boxes: np.ndarray, matrix: np.ndarray) -> np.ndarray:
    """Move xyxy boxes so that the ground point is exact. The box size is kept."""
    boxes = np.asarray(boxes, dtype=float).copy()
    if not len(boxes):
        return boxes
    ground = np.column_stack(((boxes[:, 0] + boxes[:, 2]) / 2, boxes[:, 3], np.ones(len(boxes))))
    shift = ground @ matrix.T - ground[:, :2]
    boxes[:, [0, 2]] += shift[:, :1]
    boxes[:, [1, 3]] += shift[:, 1:]
    return boxes
