import numpy as np
import pytest

from app.detection import Letterbox, iou_matrix, postprocess, preprocess
from app.registration import Registration, move_boxes
from app.tracking import Tracker, TrackerSettings

STEP = 0.1


def box(x, y=100, w=40, h=100, score=0.9):
    return [x, y, x + w, y + h, score]


def follow(frames, settings=TrackerSettings(), step=STEP):
    """Feed one list of detections per frame. Returns {track: [frames]} and the tracker."""
    tracker, seen = Tracker(settings), {}
    for k, people in enumerate(frames):
        for frame, track, *_ in tracker.update(k, k * step, np.array(people, float).reshape(-1, 5)):
            seen.setdefault(track, []).append(frame)
    return seen, tracker


# Detection

@pytest.mark.parametrize("width, height", [(1920, 1080), (384, 288), (480, 960), (641, 333)])
def test_letterbox_coordinates_are_restored(width, height):
    tensor, fit = preprocess(np.zeros((height, width, 3), np.uint8))
    assert tensor.shape == (1, 3, 640, 640) and tensor.dtype == np.float32
    original = np.array([0.1 * width, 0.2 * height, 0.5 * width, 0.9 * height])
    x1, y1, x2, y2 = original * fit.scale + (fit.pad_x, fit.pad_y) * 2
    person = postprocess(np.array([[[x1, y1, x2, y2, 0.8, 0]]]), fit, width, height, 0.5)
    assert person[0, :4] == pytest.approx(original, abs=0.01)


def test_preprocess_channel_order_scaling_and_padding():
    image = np.zeros((100, 200, 3), np.uint8)
    image[:] = (255, 0, 51)  # BGR
    tensor, fit = preprocess(image)
    assert (fit.scale, fit.pad_x, fit.pad_y) == (3.2, 0, 160)
    assert tensor[0, :, 320, 320] == pytest.approx([0.2, 0, 1])
    assert tensor[0, :, 10, 320] == pytest.approx([114 / 255] * 3)


def test_postprocess_filters_class_score_and_duplicates():
    rows = [[10, 10, 50, 90, 0.9, 0], [11, 10, 50, 90, 0.6, 0], [200, 10, 240, 90, 0.2, 0],
            [300, 10, 340, 90, 0.9, 24], [600, 600, 700, 700, 0.8, 0]]
    people = postprocess(np.array([rows]), Letterbox(1.0, 0, 0), 640, 640, 0.3)
    assert people[:, 4].tolist() == [0.9, 0.8]
    assert people[1, :4].tolist() == [600, 600, 640, 640]  # clipped to the frame


def test_iou():
    assert iou_matrix([[0, 0, 10, 10]], [[0, 0, 10, 10], [5, 0, 15, 10], [20, 20, 30, 30]])[0] == \
        pytest.approx([1, 1 / 3, 0])
    assert iou_matrix(np.zeros((0, 4)), [[0, 0, 1, 1]]).shape == (0, 1)


# Tracking

def test_one_person_keeps_one_number():
    seen, _ = follow([[box(10 + 8 * k)] for k in range(30)])
    assert seen == {1: list(range(30))}  # frames before confirmation are included


def test_two_people_passing_each_other():
    seen, _ = follow([[box(10 + 10 * k), box(410 - 10 * k, y=130)] for k in range(40)])
    assert sorted(map(len, seen.values())) == [40, 40]


def test_flicker_never_becomes_a_track():
    seen, tracker = follow([[box(100)] if k % 2 else [] for k in range(20)])
    assert seen == {} and tracker.confirmed_count == 0


def test_short_occlusion_is_bridged():
    seen, _ = follow([[] if 10 <= k < 20 else [box(10 + 8 * k)] for k in range(40)])
    assert list(seen) == [1]


def test_long_absence_ends_the_track():
    seen, _ = follow([[] if 10 <= k < 40 else [box(100)] for k in range(60)])
    assert list(seen) == [1, 2]


def test_weak_detections_continue_but_never_start_tracks():
    seen, _ = follow([[box(10 + 5 * k, score=0.9 if k < 5 else 0.15)] for k in range(20)])
    assert len(seen[1]) == 20
    assert follow([[box(100, score=0.15)] for _ in range(20)])[0] == {}


def test_motion_uses_real_time():
    # 80 px/s. The gap between frames 9 and 10 lasts 1 s, so the person is 80 px further on.
    times = np.concatenate((np.arange(10) * 0.1, 1.9 + np.arange(10) * 0.1))
    tracker, tracks = Tracker(), set()
    for k, t in enumerate(times):
        tracks |= {row[1] for row in tracker.update(k, t, np.array([box(80 * t)]))}
    assert tracks == {1}


def test_expired_tracks_are_released_and_time_must_increase():
    _, tracker = follow([[box(100)]] * 5 + [[]] * 30)
    assert tracker.active == [] and tracker.tentative == []
    with pytest.raises(ValueError):
        tracker.update(99, 0.0, np.zeros((0, 5)))


# Camera drift

def textured(seed=0, size=(480, 640)):
    import cv2
    small = np.random.default_rng(seed).integers(0, 255, (60, 80, 3), np.uint8)
    return cv2.resize(small, size[::-1], interpolation=cv2.INTER_NEAREST)


def test_registration_recovers_a_known_shift_and_rotation():
    import cv2
    reference = textured()
    matrix = cv2.getRotationMatrix2D((320, 240), 1.0, 1.0)
    matrix[:, 2] += (18, -9)
    moved = cv2.warpAffine(reference, matrix, (640, 480), borderMode=cv2.BORDER_REFLECT)
    back = Registration(reference, np.zeros((0, 5))).measure(moved, np.zeros((0, 5)))
    points = np.array([[100, 100, 1], [500, 400, 1], [320, 240, 1]], float)
    there = np.column_stack((points @ matrix.T, np.ones(3)))
    assert there @ back.T == pytest.approx(points[:, :2], abs=1.0)


def test_registration_rejects_another_scene_and_a_zoom():
    import cv2
    registration = Registration(textured(), np.zeros((0, 5)))
    assert registration.measure(textured(seed=9), np.zeros((0, 5))) is None
    zoomed = cv2.resize(textured()[60:420, 80:560], (640, 480))
    assert registration.measure(zoomed, np.zeros((0, 5))) is None
    assert registration.report.failed == 2


def test_moving_boxes_keeps_size_and_moves_the_ground_point():
    moved = move_boxes(np.array([[10, 10, 30, 60.0]]), np.array([[1, 0, 5], [0, 1, -3.0]]))
    assert moved.tolist() == [[15, 7, 35, 57]]
