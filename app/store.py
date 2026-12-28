"""Videos and analyses on disk, and the single background job.

data/videos/<id>/     uploaded source, first frame, video.json
data/analyses/<id>/   tracked observations, preview, zones.json, analysis.json

Only the newest items are kept, because disk space is limited.
"""
import hashlib
import json
import logging
import secrets
import shutil
import threading
import time
from dataclasses import asdict
from pathlib import Path

from .analytics import Analysis, analyse
from .congestion import CongestionRules
from .pipeline import Cancelled, PipelineSettings, load, run
from .render import render_annotated
from .video import VideoInfo, encode, probe
from .zones import Zone, export_config, import_config, parse_zones

KEEP_VIDEOS, KEEP_ANALYSES = 3, 6
MIN_FREE_BYTES = 500 * 1024 * 1024
log = logging.getLogger("terminalflow")


class Busy(Exception):
    pass


class NotFound(Exception):
    pass


def write_json(path: Path, data) -> None:
    partial = path.with_suffix(".tmp")
    partial.write_text(json.dumps(data, indent=1), encoding="utf-8")
    partial.replace(path)


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


class Job:
    """State of one processing run. Reads and writes go through the store's lock."""

    def __init__(self, analysis_id: str, video: dict):
        self.id, self.video = analysis_id, video
        self.state, self.error = "running", None
        self.progress, self.frames, self.tracks = 0.0, 0, 0
        self.started, self.finished = time.monotonic(), None
        self.cancel = threading.Event()

    def as_dict(self) -> dict:
        elapsed = (self.finished or time.monotonic()) - self.started
        left = elapsed / self.progress - elapsed if self.state == "running" and self.progress > 0.03 else None
        return {"id": self.id, "video_id": self.video["id"], "title": self.video["title"], "state": self.state,
                "error": self.error, "progress": round(self.progress, 4), "frames": self.frames,
                "tracks": self.tracks, "elapsed_s": round(elapsed, 1),
                "remaining_s": None if left is None else round(left)}


class Store:
    def __init__(self, data: Path, samples_dir: Path, zones_dir: Path, detector):
        self.videos, self.analyses = data / "videos", data / "analyses"
        self.samples_dir, self.zones_dir, self.detector = samples_dir, zones_dir, detector
        for folder in (self.videos, self.analyses):
            folder.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.render_lock = threading.Lock()
        self.job: Job | None = None
        self.thread: threading.Thread | None = None
        self._cache: tuple[str, dict, Analysis] | None = None
        for folder in self.analyses.iterdir():  # left over from a run that was interrupted
            if folder.is_dir() and not (folder / "analysis.json").is_file():
                shutil.rmtree(folder, ignore_errors=True)
        for folder in self.videos.iterdir():
            if folder.is_dir() and not (folder / "video.json").is_file():
                shutil.rmtree(folder, ignore_errors=True)

    # Videos

    def samples(self) -> list[dict]:
        catalogue = read_json(self.zones_dir / "samples.json")
        return [s | {"available": (self.samples_dir / s["file"]).is_file()} for s in catalogue]

    def open_sample(self, sample_id: str) -> dict:
        sample = next((s for s in self.samples() if s["id"] == sample_id), None)
        if sample is None or not sample["available"]:
            raise NotFound("This sample is not installed. Run: .venv\\Scripts\\python scripts\\fetch_assets.py")
        video_id = "sample-" + sample_id
        folder = self.videos / video_id
        if not (folder / "video.json").is_file():
            folder.mkdir(exist_ok=True)
            self._register(folder, self.samples_dir / sample["file"], sample["title"], sample)
        else:  # the project may have moved, or the catalogue changed, since the first use
            write_json(folder / "video.json", read_json(folder / "video.json") | {
                "title": sample["title"], "source": str(self.samples_dir / sample["file"]), "sample": self._credit(sample)})
        zones = import_config(read_json(self.zones_dir / sample["zones"]))
        return self.video(video_id) | {"zones": [z.as_dict() for z in zones], "settings": sample["settings"]}

    def new_upload(self, suffix: str) -> Path:
        if shutil.disk_usage(self.videos).free < MIN_FREE_BYTES:
            raise ValueError("Less than 500 MB of disk space is free. Free some space and try again.")
        folder = self.videos / secrets.token_hex(6)
        folder.mkdir()
        return folder / f"source{suffix}"

    def register_upload(self, path: Path, title: str) -> dict:
        self._register(path.parent, path, title, None)
        self._prune(self.videos, KEEP_VIDEOS, "video.json", lambda d: not d.name.startswith("sample-"))
        return self.video(path.parent.name)

    def _register(self, folder: Path, source: Path, title: str, sample: dict | None) -> None:
        info, first = probe(source)
        (folder / "frame.jpg").write_bytes(encode(first))
        write_json(folder / "video.json", {
            "id": folder.name, "title": title, "source": str(source), "info": info.as_dict(),
            "sample": sample and self._credit(sample)})

    @staticmethod
    def _credit(sample: dict) -> dict:
        return {k: sample[k] for k in ("id", "place", "kind", "about", "credit", "source")}

    def video(self, video_id: str) -> dict:
        folder = self._folder(self.videos, video_id, "video.json")
        return {k: v for k, v in read_json(folder / "video.json").items() if k != "source"}

    def video_frame(self, video_id: str) -> Path:
        return self._folder(self.videos, video_id, "video.json") / "frame.jpg"

    # Processing

    def start(self, video_id: str, zones: list[Zone], settings: PipelineSettings, rules: CongestionRules) -> dict:
        folder = self._folder(self.videos, video_id, "video.json")
        with self.lock:
            if self.job and self.job.state == "running":
                raise Busy("Another video is being processed. Wait for it to finish or cancel it.")
            if shutil.disk_usage(self.analyses).free < MIN_FREE_BYTES:
                raise ValueError("Less than 500 MB of disk space is free. Free some space and try again.")
            video = read_json(folder / "video.json")
            job = self.job = Job(secrets.token_hex(6), video)
            self.thread = threading.Thread(target=self._work, args=(job, zones, settings, rules), daemon=True)
            self.thread.start()
            return job.as_dict()

    def _work(self, job: Job, zones, settings, rules) -> None:
        out = self.analyses / job.id

        def progress(share: float, frames: int, tracks: int) -> None:
            job.progress, job.frames, job.tracks = share, frames, tracks

        state, error = "done", None
        try:
            out.mkdir()
            info = VideoInfo(**job.video["info"])
            run(Path(job.video["source"]), info, settings, self.detector, out, progress, job.cancel.is_set)
            self._write_zones(out, zones, rules, info.width, info.height)
            write_json(out / "analysis.json", {
                "id": job.id, "video_id": job.video["id"], "title": job.video["title"],
                "sample": job.video["sample"], "created": time.strftime("%Y-%m-%d %H:%M:%S")})
            job.progress = 1.0
            self._prune(self.analyses, KEEP_ANALYSES, "analysis.json")
        except Cancelled:
            state = "cancelled"
        except Exception as problem:  # the job must always reach a final state
            log.exception("Processing failed")
            state, error = "failed", str(problem) or type(problem).__name__
        if state != "done":
            shutil.rmtree(out, ignore_errors=True)
        with self.lock:
            job.finished, job.error, job.state = time.monotonic(), error, state

    def job_status(self) -> dict | None:
        with self.lock:
            return self.job.as_dict() if self.job else None

    def cancel(self) -> dict:
        with self.lock:
            if not self.job or self.job.state != "running":
                raise NotFound("Nothing is being processed.")
            self.job.cancel.set()
            return self.job.as_dict()

    def shutdown(self) -> None:
        if self.job:
            self.job.cancel.set()
        if self.thread:
            self.thread.join(timeout=15)

    # Analyses

    def list_analyses(self) -> list[dict]:
        found = [read_json(f) for f in self.analyses.glob("*/analysis.json")]
        return sorted(found, key=lambda a: (a["created"], a["id"]), reverse=True)

    def analysis_folder(self, analysis_id: str) -> Path:
        return self._folder(self.analyses, analysis_id, "analysis.json")

    def analysis_info(self, analysis_id: str) -> dict:
        return read_json(self.analysis_folder(analysis_id) / "analysis.json")

    def analysis(self, analysis_id: str) -> tuple[dict, Analysis]:
        """Run record and computed analytics. The latest one is kept in memory."""
        folder = self.analysis_folder(analysis_id)
        with self.lock:
            if self._cache is None or self._cache[0] != analysis_id:
                record, obs = load(folder)
                saved = read_json(folder / "zones.json")
                self._cache = (analysis_id, record,
                               analyse(obs, import_config(saved["config"]), CongestionRules(**saved["rules"])))
            return self._cache[1], self._cache[2]

    def update_zones(self, analysis_id: str, items, rules: CongestionRules) -> None:
        """Recompute the analytics for new zones or rules. No video processing is needed."""
        folder = self.analysis_folder(analysis_id)
        zones = parse_zones(items)
        with self.lock:
            record, current = self.analysis(analysis_id)
            updated = analyse(current.obs, zones, rules)
            self._write_zones(folder, zones, rules, record["width"], record["height"])
            self._cache = (analysis_id, record, updated)

    @staticmethod
    def _write_zones(folder: Path, zones: list[Zone], rules: CongestionRules, width: int, height: int) -> None:
        write_json(folder / "zones.json", {"config": export_config(zones, width, height), "rules": asdict(rules)})

    def annotated_video(self, analysis_id: str) -> Path:
        """Render the annotated export, or reuse it while the zones are unchanged."""
        folder = self.analysis_folder(analysis_id)
        with self.render_lock:
            record, analysis = self.analysis(analysis_id)
            key = hashlib.sha1((folder / "zones.json").read_bytes()).hexdigest()[:10]
            ready = next(folder.glob(f"annotated-{key}.*"), None)
            if ready:
                return ready
            for old in folder.glob("annotated-*"):
                old.unlink(missing_ok=True)
            return render_annotated(folder / record["preview"], record["preview_fps"], analysis,
                                    folder / f"annotated-{key}")

    def delete_analysis(self, analysis_id: str) -> None:
        folder = self.analysis_folder(analysis_id)
        with self.render_lock, self.lock:
            if self._cache and self._cache[0] == analysis_id:
                self._cache = None
            shutil.rmtree(folder)

    # Helpers

    @staticmethod
    def _folder(parent: Path, name: str, marker: str) -> Path:
        if not name.replace("-", "").isalnum() or not (parent / name / marker).is_file():
            raise NotFound("This item no longer exists. Only the newest videos and analyses are kept.")
        return parent / name

    @staticmethod
    def _prune(parent: Path, keep: int, marker: str, eligible=lambda d: True) -> None:
        folders = [d for d in parent.iterdir() if (d / marker).is_file() and eligible(d)]
        folders.sort(key=lambda d: (d / marker).stat().st_mtime, reverse=True)
        for old in folders[keep:]:
            shutil.rmtree(old, ignore_errors=True)
