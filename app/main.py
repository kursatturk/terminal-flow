"""HTTP interface. Listens on this computer only."""
import asyncio
import json
import mimetypes
import os
import re
import webbrowser
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Timer
from typing import Annotated
from urllib.parse import quote

import cv2
import uvicorn
from fastapi import Body, FastAPI, File, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import __version__, exports, heatmap
from .analytics import report
from .congestion import CongestionRules
from .detection import Detector
from .pipeline import PipelineSettings
from .store import Busy, NotFound, Store
from .video import SUFFIXES, VideoError, encode, read_jpeg
from .zones import export_config, import_config, parse_zones

# Python takes file types from the Windows registry, where other programs may
# have changed them. A wrong type stops browsers from loading scripts or video.
for suffix, kind in {".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".ttf": "font/ttf",
                     ".mp4": "video/mp4", ".webm": "video/webm"}.items():
    mimetypes.add_type(kind, suffix)

ROOT = Path(__file__).resolve().parent.parent
HOST, PORT = "127.0.0.1", 8002
MAX_UPLOAD = 500 * 1024 * 1024


class Settings(BaseModel):
    confidence: float = Field(PipelineSettings().confidence, ge=0.1, le=0.9)
    sample_fps: float = Field(PipelineSettings().sample_fps, ge=1, le=15)
    max_seconds: float = Field(PipelineSettings().max_seconds, ge=1, le=1800)
    max_lost_s: float = Field(PipelineSettings().max_lost_s, ge=0.2, le=5)
    correct_motion: bool = False
    blur_people: bool = False


class Rules(BaseModel):
    threshold: float = 0.8
    recovery: float = 0.5
    min_duration_s: float = 3.0

    def parse(self) -> CongestionRules:
        return CongestionRules(self.threshold, self.recovery, self.min_duration_s)


class StartRequest(BaseModel):
    video_id: str
    zones: list[dict] = []
    settings: Settings = Settings()
    rules: Rules = Rules()


class ZonesRequest(BaseModel):
    zones: list[dict]
    rules: Rules = Rules()


def file_name(title: str, suffix: str) -> dict:
    stem = re.sub(r"[^\w.-]+", "_", Path(title).stem).strip("_")[:60] or "video"
    return {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(f'terminalflow_{stem}_{suffix}')}"}


def create_app(data: Path = ROOT / "data", detector=None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        asyncio.get_running_loop().set_exception_handler(quiet_disconnects)
        app.state.store = Store(data, ROOT / "samples", ROOT / "zones",
                                detector or Detector(ROOT / "models" / "yolov10n.onnx"))
        yield
        app.state.store.shutdown()

    app = FastAPI(title="TerminalFlow", version=__version__, lifespan=lifespan)
    # Requests that reach this port through another host name come from a web page, not from the user.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])

    @app.middleware("http")
    async def same_origin(request: Request, call_next):
        origin = request.headers.get("origin")
        if request.method not in ("GET", "HEAD") and origin and \
                origin.split("://")[-1] != request.headers.get("host"):
            return JSONResponse({"detail": "Requests from other websites are not accepted."}, 403)
        response = await call_next(request)
        response.headers.setdefault("Cache-Control", "no-cache")
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.exception_handler(NotFound)
    async def not_found(_, error):
        return JSONResponse({"detail": str(error)}, 404)

    @app.exception_handler(Busy)
    async def busy(_, error):
        return JSONResponse({"detail": str(error)}, 409)

    @app.exception_handler(ValueError)  # includes ZoneError and VideoError
    async def invalid(_, error):
        return JSONResponse({"detail": str(error)}, 422)

    def store(request: Request) -> Store:
        return request.app.state.store

    @app.get("/api/samples")
    def samples(request: Request):
        return [{k: s[k] for k in ("id", "title", "place", "kind", "about", "available")}
                for s in store(request).samples()]

    @app.post("/api/samples/{sample_id}/open")
    def open_sample(request: Request, sample_id: str):
        return store(request).open_sample(sample_id)

    @app.post("/api/videos", status_code=201)
    def upload(request: Request, file: Annotated[UploadFile, File()]):
        name = Path(file.filename or "video").name
        suffix = Path(name).suffix.lower()
        if suffix not in SUFFIXES:
            raise VideoError(f"This file type is not supported. Use one of: {', '.join(sorted(SUFFIXES))}.")
        path = store(request).new_upload(suffix)
        try:
            size = 0
            with path.open("wb") as out:
                while chunk := file.file.read(1 << 20):
                    size += len(chunk)
                    if size > MAX_UPLOAD:
                        raise VideoError("The file is larger than 500 MB. Use a shorter or smaller video.")
                    out.write(chunk)
            if not size:
                raise VideoError("The file is empty.")
            return store(request).register_upload(path, name)
        except Exception:
            for item in path.parent.iterdir():
                item.unlink(missing_ok=True)
            path.parent.rmdir()
            raise

    @app.get("/api/videos/{video_id}")
    def video(request: Request, video_id: str):
        return store(request).video(video_id)

    @app.get("/api/videos/{video_id}/frame")
    def video_frame(request: Request, video_id: str):
        return FileResponse(store(request).video_frame(video_id), media_type="image/jpeg")

    @app.post("/api/zones/import")
    def zones_import(config: Annotated[object, Body()]):
        return [z.as_dict() for z in import_config(config)]

    @app.post("/api/zones/export")
    def zones_export(body: Annotated[dict, Body()]):
        config = export_config(parse_zones(body.get("zones")), int(body.get("width", 0)), int(body.get("height", 0)))
        return Response(json.dumps(config, indent=1), media_type="application/json",
                        headers=file_name(str(body.get("title", "video")), "zones.json"))

    @app.post("/api/analyses", status_code=202)
    def start(request: Request, body: StartRequest):
        return store(request).start(body.video_id, parse_zones(body.zones),
                                    PipelineSettings(**body.settings.model_dump()), body.rules.parse())

    @app.get("/api/job")
    def job(request: Request):
        return store(request).job_status()

    @app.post("/api/job/cancel")
    def cancel(request: Request):
        return store(request).cancel()

    @app.get("/api/analyses")
    def analyses(request: Request):
        return store(request).list_analyses()

    def full(request: Request, analysis_id: str) -> dict:
        record, analysis = store(request).analysis(analysis_id)
        return store(request).analysis_info(analysis_id) | {"run": record, "results": report(analysis)}

    @app.get("/api/analyses/{analysis_id}")
    def results(request: Request, analysis_id: str):
        return full(request, analysis_id)

    @app.put("/api/analyses/{analysis_id}/zones")
    def update_zones(request: Request, analysis_id: str, body: ZonesRequest):
        store(request).update_zones(analysis_id, body.zones, body.rules.parse())
        return full(request, analysis_id)

    @app.delete("/api/analyses/{analysis_id}", status_code=204)
    def delete(request: Request, analysis_id: str):
        store(request).delete_analysis(analysis_id)

    @app.get("/api/analyses/{analysis_id}/tracks")
    def tracks(request: Request, analysis_id: str):
        """Boxes per track for the playback overlay, in thousandths of the frame."""
        _, analysis = store(request).analysis(analysis_id)
        obs = analysis.obs
        scale = (1000 / obs.width, 1000 / obs.height) * 2
        return {"times": [round(t, 3) for t in obs.times.tolist()],
                "tracks": [{"id": i, "rows": [[int(r["frame"]), *(round(float(r[c]) * s) for c, s in
                                                                   zip(("x1", "y1", "x2", "y2"), scale))]
                                              for r in rows]} for i, rows in obs.tracks().items()]}

    @app.get("/api/analyses/{analysis_id}/preview")
    def preview(request: Request, analysis_id: str):
        record, _ = store(request).analysis(analysis_id)
        return FileResponse(store(request).analysis_folder(analysis_id) / record["preview"])

    @app.get("/api/analyses/{analysis_id}/reference")
    def reference(request: Request, analysis_id: str):
        return FileResponse(store(request).analysis_folder(analysis_id) / "background.jpg")

    def heat(request, analysis_id, start, end, smoothing):
        _, analysis = store(request).analysis(analysis_id)
        if start is not None and end is not None and end < start:
            raise ValueError("The end of the time range is before its start.")
        grid = heatmap.accumulate(analysis.obs, start, end)
        return analysis, float(grid.sum()), heatmap.density(heatmap.smooth(grid, smoothing))

    Seconds = Annotated[float | None, Query(ge=0)]
    Smoothing = Annotated[float, Query(ge=0, le=0.06)]

    @app.get("/api/analyses/{analysis_id}/heatmap.png")
    def heatmap_layer(request: Request, analysis_id: str, start: Seconds = None, end: Seconds = None,
                      smoothing: Smoothing = 0.015):
        """Transparent heatmap layer. The scale and total are in the response headers."""
        analysis, total, values = heat(request, analysis_id, start, end, smoothing)
        width = 960
        layer = heatmap.overlay(values, heatmap.legend_maximum(values), width,
                                round(width * analysis.obs.height / analysis.obs.width))
        return Response(encode(layer, ".png"), media_type="image/png",
                        headers={"X-Scale-Maximum": f"{heatmap.legend_maximum(values):g}",
                                 "X-Person-Seconds": f"{total:.1f}"})

    @app.get("/api/analyses/{analysis_id}/exports/heatmap.png")
    def heatmap_export(request: Request, analysis_id: str, start: Seconds = None, end: Seconds = None,
                       smoothing: Smoothing = 0.015, opacity: Annotated[float, Query(ge=0, le=1)] = 0.75):
        analysis, _, values = heat(request, analysis_id, start, end, smoothing)
        picture = read_jpeg(store(request).analysis_folder(analysis_id) / "background.jpg")
        if picture.shape[1] < 960:
            picture = cv2.resize(picture, None, fx=960 / picture.shape[1], fy=960 / picture.shape[1],
                                 interpolation=cv2.INTER_CUBIC)
        times = analysis.obs.times
        first, last = float(times[0]), float(times[-1])
        caption = f"Time range {max(first, start or 0):.1f} s to {min(last, last if end is None else end):.1f} s"
        return Response(encode(heatmap.export_image(picture, values, opacity, caption), ".png"), media_type="image/png",
                        headers=file_name(store(request).analysis_info(analysis_id)["title"], "heatmap.png"))

    @app.get("/api/analyses/{analysis_id}/exports/summary.json")
    def summary(request: Request, analysis_id: str):
        record, analysis = store(request).analysis(analysis_id)
        title = store(request).analysis_info(analysis_id)["title"]
        return Response(json.dumps(exports.summary_json(analysis, record, title), indent=1),
                        media_type="application/json", headers=file_name(title, "summary.json"))

    @app.get("/api/analyses/{analysis_id}/exports/annotated")
    def annotated(request: Request, analysis_id: str):
        path = store(request).annotated_video(analysis_id)
        title = store(request).analysis_info(analysis_id)["title"]
        return FileResponse(path, headers=file_name(title, "annotated" + path.suffix))

    @app.get("/api/analyses/{analysis_id}/exports/{name}.csv")
    def csv_export(request: Request, analysis_id: str, name: str):
        if name not in exports.CSV_EXPORTS:
            raise NotFound("There is no such export.")
        _, analysis = store(request).analysis(analysis_id)
        title = store(request).analysis_info(analysis_id)["title"]
        # The byte order mark lets Excel read zone names with accents.
        return Response("\ufeff" + exports.CSV_EXPORTS[name](analysis), media_type="text/csv; charset=utf-8",
                        headers=file_name(title, name + ".csv"))

    app.mount("/", StaticFiles(directory=ROOT / "frontend", html=True), name="frontend")
    return app


app = create_app()


def quiet_disconnects(loop, context) -> None:
    """Browsers drop video requests while seeking. On Windows asyncio logs each one as an error."""
    if not isinstance(context.get("exception"), ConnectionResetError):
        loop.default_exception_handler(context)


def main() -> None:
    port = int(os.environ.get("TERMINALFLOW_PORT", PORT))
    print(f"TerminalFlow is starting on http://{HOST}:{port}  (press Ctrl+C to stop)")
    if os.environ.get("TERMINALFLOW_OPEN") == "1":
        Timer(2.0, webbrowser.open, [f"http://{HOST}:{port}"]).start()
    uvicorn.run(app, host=HOST, port=port, log_level="warning")


if __name__ == "__main__":
    main()
