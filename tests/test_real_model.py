"""Smoke tests with the real network on real footage. Skipped when the assets are missing."""
import hashlib

import cv2
import numpy as np
import pytest

from app.detection import Detector
from app.pipeline import PipelineSettings, load, run
from app.video import probe
from conftest import ROOT

MODEL = ROOT / "models" / "yolov10n.onnx"
AIRPORT = ROOT / "samples" / "cdg_terminal_2f.webm"
CORRIDOR = ROOT / "samples" / "caviar_corridor_a.mpg"
pytestmark = [pytest.mark.real, pytest.mark.skipif(not (MODEL.is_file() and AIRPORT.is_file() and CORRIDOR.is_file()),
                                                   reason="run scripts/fetch_assets.py first")]


@pytest.fixture(scope="module")
def detector():
    return Detector(MODEL)


def test_model_file_is_the_verified_one():
    assert hashlib.sha256(MODEL.read_bytes()).hexdigest() == \
        "a77dd863933f184a19e84361c64b788228a7c7dacc2c78939239a96ad3efca3b"


def test_nothing_is_found_in_an_empty_picture(detector):
    people, elapsed = detector.detect(np.full((480, 640, 3), 128, np.uint8), 0.3)
    assert len(people) == 0 and elapsed > 0


def test_wrong_duration_in_the_container_is_corrected():
    info, _ = probe(CORRIDOR)
    assert info.duration == pytest.approx(63.6)
    assert (info.width, info.height) == (384, 288)


@pytest.mark.parametrize("video, people, corrected", [(AIRPORT, 5, True), (CORRIDOR, 1, False)])
def test_first_seconds_of_real_footage(detector, tmp_path, video, people, corrected):
    info, _ = probe(video)
    record = run(video, info, PipelineSettings(max_seconds=2.5, sample_fps=6, correct_motion=corrected), detector,
                 tmp_path)
    _, obs = load(tmp_path)
    assert record["tracks"] >= people and record["camera"]["failed_frames"] == 0
    assert obs.rows["x2"].max() <= info.width * 1.1 and obs.times[-1] == pytest.approx(2.5, abs=0.2)
    assert cv2.imread(str(tmp_path / "background.jpg")).shape[1] == record["preview_size"][0]
