import json
import shutil
import time
from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.pipeline import Cancelled, PipelineSettings, load, run
from app.render import blur_people
from app.store import Store
from app.video import FrameClock, VideoError, probe, sampled_frames
from app.zones import export_config, parse_zones
from conftest import BlobDetector, rectangle, write_video

ZONES = [rectangle("Left", 0.2, 0.45, 0.1, 0.95), rectangle("Right", 0.55, 0.8, 0.1, 0.95)]


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path / "data", BlobDetector())) as c:
        yield c


def wait(client, seconds=30):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        job = client.get("/api/job").json()
        if job["state"] != "running":
            return job
        time.sleep(0.03)
    raise AssertionError("The job did not finish.")


def upload(client, path, name="walk.avi"):
    with path.open("rb") as f:
        return client.post("/api/videos", files={"file": (name, f)})


def analyse(client, path, **extra):
    video = upload(client, path).json()
    reply = client.post("/api/analyses", json={"video_id": video["id"], "zones": ZONES, **extra})
    assert reply.status_code == 202, reply.text
    return reply.json()["id"]


# Video and pipeline

def test_clock_repairs_missing_and_repeated_timestamps():
    clock = FrameClock(10)
    assert [round(clock.tick(ms), 3) for ms in (0, 100, 100, 0, 700, float("nan"))] == [0, 0.1, 0.2, 0.3, 0.7, 0.8]


def test_sampling_rate_and_time_limit(synthetic_video):
    times = [t for t, _ in sampled_frames(synthetic_video, 5, 100)]
    assert np.diff(times) == pytest.approx(0.2, abs=0.01) and len(times) == 20
    assert max(t for t, _ in sampled_frames(synthetic_video, 5, 1.0)) <= 1.0


def test_probe_rejects_files_that_are_not_videos(tmp_path):
    for name, content in (("empty.mp4", b""), ("text.mp4", b"not a video" * 50)):
        (tmp_path / name).write_bytes(content)
        with pytest.raises(VideoError):
            probe(tmp_path / name)


def test_pipeline_writes_loadable_results(synthetic_video, tmp_path):
    info, _ = probe(synthetic_video)
    record = run(synthetic_video, info, PipelineSettings(sample_fps=10), BlobDetector(), tmp_path)
    _, obs = load(tmp_path)
    assert record["tracks"] == 1 and len(obs.times) == 40
    capture = cv2.VideoCapture(str(tmp_path / record["preview"]))
    assert sum(1 for _ in iter(capture.grab, False)) == 40  # one preview frame per analysed frame
    capture.release()


def test_blur_mode_hides_the_person(synthetic_video, tmp_path):
    info, _ = probe(synthetic_video)
    detail = {}
    for blur in (False, True):
        out = tmp_path / str(blur)
        out.mkdir()
        record = run(synthetic_video, info, PipelineSettings(blur_people=blur), BlobDetector(), out)
        capture = cv2.VideoCapture(str(out / record["preview"]))
        detail[blur] = capture.read()[1][88:173, 18:51]  # the person and a thin border
        capture.release()
    edges = {k: cv2.Laplacian(v, cv2.CV_64F).var() for k, v in detail.items()}
    assert edges[True] < 0.5 * edges[False]


def test_cancelled_pipeline_closes_its_files(synthetic_video, tmp_path):
    info, _ = probe(synthetic_video)
    calls = iter([False] * 5 + [True] * 100)
    with pytest.raises(Cancelled):
        run(synthetic_video, info, PipelineSettings(), BlobDetector(), tmp_path, cancelled=lambda: next(calls))
    for item in tmp_path.iterdir():
        item.unlink()  # fails on Windows while a file is still open


def test_video_without_people(tmp_path):
    path = write_video(tmp_path / "empty.avi", 1.0, walkers=False)
    record = run(path, probe(path)[0], PipelineSettings(), BlobDetector(), tmp_path)
    assert record["tracks"] == 0 and "No people" in record["warnings"][0]


def test_blur_changes_only_the_box():
    image = np.random.default_rng(0).integers(0, 255, (200, 300, 3), np.uint8)
    blurred = image.copy()
    blur_people(blurred, np.array([[100, 50, 150, 170]]))
    assert blurred[60:160, 105:145].std() < 0.3 * image[60:160, 105:145].std()
    blurred[45:175, 95:155] = image[45:175, 95:155]
    assert (blurred == image).all()


# API

def test_full_analysis(client, synthetic_video):
    analysis = analyse(client, synthetic_video)
    assert wait(client)["state"] == "done"
    data = client.get(f"/api/analyses/{analysis}").json()
    left, right = data["results"]["zones"]
    assert (left["stats"]["entries"], left["stats"]["exits"], right["stats"]["entries"]) == (1, 1, 1)
    assert data["results"]["matrix"] == [[0, 1], [0, 0]]
    tracks = client.get(f"/api/analyses/{analysis}/tracks").json()
    assert len(tracks["tracks"]) == 1 and len(tracks["times"]) == data["results"]["time"]["frames"]


def test_zones_can_change_without_processing_again(client, synthetic_video):
    analysis = analyse(client, synthetic_video)
    wait(client)
    data = client.put(f"/api/analyses/{analysis}/zones", json={
        "zones": [rectangle("Whole", 0, 1, 0, 1, capacity=1)], "rules": {"min_duration_s": 1}}).json()
    zone, = data["results"]["zones"]
    assert zone["stats"]["entries"] == 0 and zone["stats"]["dwell"]["censored"] == 1
    assert len(data["results"]["congestion"]) == 1
    assert client.get("/api/job").json()["id"] == analysis
    bad = client.put(f"/api/analyses/{analysis}/zones", json={"zones": [], "rules": {"recovery": 0.9}})
    assert bad.status_code == 422


def test_every_export(client, synthetic_video):
    analysis = analyse(client, synthetic_video)
    wait(client)
    base = f"/api/analyses/{analysis}/exports/"
    for name in ("occupancy", "events", "dwell", "visits", "transitions"):
        reply = client.get(base + name + ".csv")
        assert reply.status_code == 200 and "_s" in reply.text.splitlines()[0]
        assert "attachment" in reply.headers["content-disposition"]
    assert client.get(base + "other.csv").status_code == 404
    assert client.get(base + "summary.json").json()["results"]["tracks"] == 1
    for url in (base + "heatmap.png", f"/api/analyses/{analysis}/heatmap.png?start=1&end=2"):
        reply = client.get(url)
        assert cv2.imdecode(np.frombuffer(reply.content, np.uint8), cv2.IMREAD_UNCHANGED) is not None
    assert client.get(f"/api/analyses/{analysis}/heatmap.png?start=3&end=2").status_code == 422
    video = client.get(base + "annotated")
    assert video.status_code == 200 and len(video.content) > 1000
    part = client.get(f"/api/analyses/{analysis}/preview", headers={"Range": "bytes=0-99"})
    assert part.status_code == 206 and len(part.content) == 100


def test_cancel_removes_the_files_and_allows_a_new_run(tmp_path, synthetic_video):
    with TestClient(create_app(tmp_path / "data", BlobDetector(delay=0.1))) as client:
        analysis = analyse(client, synthetic_video)
        second = client.post("/api/analyses", json={"video_id": client.get("/api/job").json()["video_id"]})
        assert second.status_code == 409
        assert client.post("/api/job/cancel").status_code == 200
        assert wait(client)["state"] == "cancelled"
        assert not (tmp_path / "data" / "analyses" / analysis).exists()
        assert client.get(f"/api/analyses/{analysis}").status_code == 404
        assert client.post("/api/job/cancel").status_code == 404
        analyse(client, synthetic_video)


def test_failure_is_reported(tmp_path, synthetic_video):
    class Broken:
        def detect(self, *_):
            raise RuntimeError("inference stopped")
    with TestClient(create_app(tmp_path / "data", Broken())) as client:
        analyse(client, synthetic_video)
        job = wait(client)
    assert (job["state"], job["error"]) == ("failed", "inference stopped")
    assert list((tmp_path / "data" / "analyses").iterdir()) == []


def test_bad_uploads_leave_nothing_behind(client, tmp_path):
    (tmp_path / "bad.mp4").write_bytes(b"x" * 100)
    (tmp_path / "zero.mp4").write_bytes(b"")
    assert upload(client, tmp_path / "bad.mp4", "bad.mp4").status_code == 422
    assert upload(client, tmp_path / "zero.mp4", "zero.mp4").status_code == 422
    assert upload(client, tmp_path / "bad.mp4", "bad.exe").status_code == 422
    assert list((tmp_path / "data" / "videos").iterdir()) == []


def test_unknown_items_and_invalid_settings(client, synthetic_video):
    assert client.get("/api/analyses/nothing").status_code == 404
    assert client.get("/api/analyses/..%2f..%2fapp").status_code == 404
    video = upload(client, synthetic_video).json()["id"]
    for body in ({"video_id": "nothing"}, {"video_id": video, "settings": {"confidence": 5}},
                 {"video_id": video, "zones": [{"name": "A", "points": [[0, 0]]}]}):
        assert client.post("/api/analyses", json=body).status_code in (404, 422)


def test_zone_file_round_trip(client):
    saved = client.post("/api/zones/export", json={"zones": ZONES, "width": 320, "height": 240, "title": "x.mp4"})
    restored = client.post("/api/zones/import", json=json.loads(saved.text)).json()
    assert [z["name"] for z in restored] == ["Left", "Right"]
    assert client.post("/api/zones/import", json={"zones": []}).status_code == 422


def test_other_websites_cannot_send_commands(client):
    assert client.post("/api/job/cancel", headers={"Origin": "http://evil.example"}).status_code == 403
    assert client.get("/api/job", headers={"Host": "evil.example"}).status_code == 400


def test_results_survive_a_restart(tmp_path, synthetic_video):
    with TestClient(create_app(tmp_path / "data", BlobDetector())) as client:
        analysis = analyse(client, synthetic_video)
        wait(client)
    (tmp_path / "data" / "analyses" / "interrupted").mkdir()
    with TestClient(create_app(tmp_path / "data", BlobDetector())) as client:
        assert [a["id"] for a in client.get("/api/analyses").json()] == [analysis]
        assert client.delete(f"/api/analyses/{analysis}").status_code == 204
        assert client.get("/api/analyses").json() == []
    assert not (tmp_path / "data" / "analyses" / "interrupted").exists()


def test_samples_still_open_after_the_project_folder_moved(tmp_path, synthetic_video):
    def project(folder, place):
        (folder / "samples").mkdir(parents=True)
        shutil.copy(synthetic_video, folder / "samples" / "clip.mp4")
        (folder / "zones").mkdir()
        (folder / "zones" / "z.json").write_text(json.dumps(export_config(parse_zones(ZONES), 320, 240)))
        sample = {"id": "s", "file": "clip.mp4", "zones": "z.json", "title": "Clip", "place": place, "kind": "Test",
                  "about": "", "credit": "Nobody", "source": "", "settings": {}}
        (folder / "zones" / "samples.json").write_text(json.dumps([sample]))
        return Store(tmp_path / "data", folder / "samples", folder / "zones", BlobDetector())

    project(tmp_path / "old", "Old place").open_sample("s")
    shutil.rmtree(tmp_path / "old")
    video = project(tmp_path / "new", "New place").open_sample("s")
    assert video["sample"]["place"] == "New place"
    stored = json.loads((tmp_path / "data" / "videos" / "sample-s" / "video.json").read_text(encoding="utf-8"))
    assert Path(stored["source"]) == tmp_path / "new" / "samples" / "clip.mp4"


def test_everything_works_without_ffmpeg(client, synthetic_video, monkeypatch):
    monkeypatch.setattr("app.video.shutil.which", lambda name: None)
    analysis = analyse(client, synthetic_video)
    assert wait(client)["state"] == "done"
    frames = client.get(f"/api/analyses/{analysis}").json()["run"]["performance"]["frames"]
    for url in ("preview", "exports/annotated"):
        response = client.get(f"/api/analyses/{analysis}/{url}")
        assert response.status_code == 200 and response.headers["content-type"] == "video/webm"
        path = client.app.state.store.videos.parent / "check.webm"
        path.write_bytes(response.content)
        capture = cv2.VideoCapture(str(path))
        count = 0
        while capture.read()[0]:
            count += 1
        capture.release()
        assert count == frames  # the player relies on one picture per analysed frame
