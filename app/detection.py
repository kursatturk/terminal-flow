"""Person detection with YOLOv10n on ONNX Runtime (CPU).

Model contract, checked against onnx-community/yolov10n, onnx/model.onnx:
  input   images   float32 [1, 3, 640, 640], RGB, 0..1, letterboxed
  output  output0  float32 [1, 300, 6], rows of x1, y1, x2, y2, score, class
                   in letterboxed pixels

The model is pretrained on COCO. It was not trained on airport footage.
"""
import time
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort

INPUT_SIZE = 640
PAD_VALUE = 114
PERSON = 0            # COCO class index
DUPLICATE_IOU = 0.8   # YOLOv10 needs no NMS; this only removes near-identical boxes


@dataclass(frozen=True, slots=True)
class Letterbox:
    scale: float
    pad_x: int
    pad_y: int


def iou_matrix(a, b) -> np.ndarray:
    """Pairwise intersection over union of xyxy boxes, shape (len(a), len(b))."""
    a = np.asarray(a, dtype=float).reshape(-1, 4)
    b = np.asarray(b, dtype=float).reshape(-1, 4)
    size = np.clip(np.minimum(a[:, None, 2:], b[None, :, 2:]) - np.maximum(a[:, None, :2], b[None, :, :2]), 0, None)
    shared = size[..., 0] * size[..., 1]
    area = lambda boxes: (boxes[:, 2] - boxes[:, 0]) * (boxes[:, 3] - boxes[:, 1])
    union = area(a)[:, None] + area(b)[None] - shared
    return np.where(union > 0, shared / np.where(union > 0, union, 1), 0.0)


def preprocess(image: np.ndarray) -> tuple[np.ndarray, Letterbox]:
    """Fit a BGR image into the square model input without changing its aspect ratio."""
    height, width = image.shape[:2]
    scale = min(INPUT_SIZE / width, INPUT_SIZE / height)
    size = max(1, round(width * scale)), max(1, round(height * scale))
    pad_x, pad_y = (INPUT_SIZE - size[0]) // 2, (INPUT_SIZE - size[1]) // 2
    canvas = np.full((INPUT_SIZE, INPUT_SIZE, 3), PAD_VALUE, np.uint8)
    canvas[pad_y:pad_y + size[1], pad_x:pad_x + size[0]] = cv2.resize(image, size, interpolation=cv2.INTER_LINEAR)
    tensor = np.ascontiguousarray(canvas[:, :, ::-1].transpose(2, 0, 1)[None], dtype=np.float32) / 255
    return tensor, Letterbox(scale, pad_x, pad_y)


def postprocess(output: np.ndarray, box: Letterbox, width: int, height: int, confidence: float) -> np.ndarray:
    """People in source pixels as rows of x1, y1, x2, y2, score, best first."""
    rows = np.asarray(output, dtype=float).reshape(-1, 6)
    rows = rows[(rows[:, 4] >= confidence) & (np.round(rows[:, 5]) == PERSON)]
    boxes = (rows[:, :4] - (box.pad_x, box.pad_y, box.pad_x, box.pad_y)) / box.scale
    boxes = np.clip(boxes, 0, (width, height, width, height))
    people = np.column_stack((boxes, rows[:, 4]))
    people = people[(boxes[:, 2] - boxes[:, 0] >= 2) & (boxes[:, 3] - boxes[:, 1] >= 2)]
    people = people[np.argsort(-people[:, 4], kind="stable")]
    overlap = iou_matrix(people[:, :4], people[:, :4])
    kept: list[int] = []
    for i in range(len(people)):
        if not kept or overlap[i, kept].max() < DUPLICATE_IOU:
            kept.append(i)
    return people[kept]


class Detector:
    def __init__(self, model_path: Path, threads: int = 3):
        if not Path(model_path).is_file():
            raise FileNotFoundError("The detection model is missing. Run start.cmd or scripts\\fetch_assets.py.")
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.session = ort.InferenceSession(str(model_path), options, providers=["CPUExecutionProvider"])
        source, target = self.session.get_inputs()[0], self.session.get_outputs()[0]
        if list(source.shape) != [1, 3, INPUT_SIZE, INPUT_SIZE] or target.shape[-1] != 6:
            raise ValueError(f"Unexpected model contract: input {source.shape}, output {target.shape}")
        self.input_name = source.name

    def detect(self, image: np.ndarray, confidence: float) -> tuple[np.ndarray, float]:
        """Detections and the inference time in milliseconds, without pre- and post-processing."""
        tensor, box = preprocess(image)
        started = time.perf_counter()
        output = self.session.run(None, {self.input_name: tensor})[0]
        elapsed = (time.perf_counter() - started) * 1000
        height, width = image.shape[:2]
        return postprocess(output, box, width, height, confidence), elapsed
