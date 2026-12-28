"""Measure detection, tracking and zone analytics against the CAVIAR ground truth.

    python scripts/fetch_assets.py --labels
    python scripts/evaluate.py a          corridor A, used while choosing settings
    python scripts/evaluate.py b          corridor B, second check

The ground truth holds hand-labelled boxes for every video frame. The same zone
analytics run on the labelled boxes and on the tracker output, so differences
come from detection and tracking alone. Detections are cached in data/eval.
"""
import argparse
import json
import sys
import time
import xml.etree.ElementTree as ElementTree
from pathlib import Path

import numpy as np
from scipy.optimize import linear_sum_assignment

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.analytics import analyse                                     # noqa: E402
from app.detection import Detector, iou_matrix                        # noqa: E402
from app.observations import ROW, Observations                        # noqa: E402
from app.tracking import Tracker, TrackerSettings                     # noqa: E402
from app.video import open_capture, probe                             # noqa: E402
from app.zones import import_config                                   # noqa: E402

FPS = 25


def load_truth(path: Path) -> dict[int, np.ndarray]:
    """Labelled boxes per frame as rows of id, x1, y1, x2, y2."""
    truth = {}
    for _, frame in ElementTree.iterparse(path):
        if frame.tag != "frame":
            continue
        people = []
        for item in frame.iterfind("objectlist/object"):
            box = {k: float(v) for k, v in item.find("box").attrib.items()}
            people.append((float(item.get("id")), box["xc"] - box["w"] / 2, box["yc"] - box["h"] / 2,
                           box["xc"] + box["w"] / 2, box["yc"] + box["h"] / 2))
        truth[int(frame.get("number"))] = np.array(people).reshape(-1, 5)
        frame.clear()
    return truth


def detect(clip: str, stride: int) -> list[np.ndarray]:
    """Detections for every `stride`-th frame, from the cache when possible."""
    cache = ROOT / "data" / "eval" / f"corridor_{clip}_{stride}.npz"
    if cache.is_file():
        stored = np.load(cache)
        return [stored[str(i)] for i in range(len(stored.files))]
    detector, found = Detector(ROOT / "models" / "yolov10n.onnx"), []
    capture, index = open_capture(ROOT / "samples" / f"caviar_corridor_{clip}.mpg"), 0
    while capture.grab():
        if index % stride == 0:
            found.append(detector.detect(capture.retrieve()[1], 0.05)[0])
        index += 1
    capture.release()
    cache.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(cache, **{str(i): d for i, d in enumerate(found)})
    return found


def observations(per_frame: list[np.ndarray], stride: int, width: int, height: int) -> Observations:
    rows = [(k, int(p[0]), *p[1:5], 1.0) for k, people in enumerate(per_frame) for p in people]
    return Observations(width, height, np.arange(len(per_frame)) * stride / FPS, np.array(rows, dtype=ROW))


def match(truth: np.ndarray, boxes: np.ndarray, threshold: float) -> list[tuple[int, int]]:
    overlap = iou_matrix(truth[:, 1:5], boxes)
    if not overlap.size:
        return []
    lines, columns = linear_sum_assignment(-np.where(overlap >= threshold, overlap, 0))
    return [(i, j) for i, j in zip(lines, columns) if overlap[i, j] >= threshold]


def tracking_scores(truth: list[np.ndarray], tracked: list[np.ndarray], threshold: float) -> dict:
    """CLEAR MOT counts and IDF1 at one IoU threshold."""
    total = sum(map(len, truth))
    produced = sum(map(len, tracked))
    matched, switches, last = 0, 0, {}
    together: dict[tuple[int, int], int] = {}
    for people, output in zip(truth, tracked):
        for i, j in match(people, output[:, 1:5], threshold):
            person, track = int(people[i, 0]), int(output[j, 0])
            matched += 1
            switches += last.get(person, track) != track
            last[person] = track
            together[person, track] = together.get((person, track), 0) + 1
    persons, tracks = sorted({p for p, _ in together}), sorted({t for _, t in together})
    table = np.zeros((len(persons), len(tracks)))
    for (p, t), n in together.items():
        table[persons.index(p), tracks.index(t)] = n
    lines, columns = linear_sum_assignment(-table)
    return {"precision": matched / max(produced, 1), "recall": matched / max(total, 1),
            "MOTA": 1 - ((total - matched) + (produced - matched) + switches) / max(total, 1),
            "IDF1": 2 * table[lines, columns].sum() / max(total + produced, 1), "id_switches": int(switches)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("clip", choices=("a", "b"))
    parser.add_argument("--stride", type=int, default=3, help="analyse every n-th frame (default 3, 8.3 fps)")
    parser.add_argument("--skip", type=int, default=1, help="use every n-th cached frame, to test lower rates")
    parser.add_argument("--confidence", type=float, default=TrackerSettings().confidence)
    parser.add_argument("--lost", type=float, default=TrackerSettings().max_lost_s)
    parser.add_argument("--json", type=Path, help="write the results to this file")
    args = parser.parse_args()

    started = time.perf_counter()
    info, _ = probe(ROOT / "samples" / f"caviar_corridor_{args.clip}.mpg")
    found = detect(args.clip, args.stride)[::args.skip]
    stride = args.stride * args.skip
    labels = load_truth(ROOT / "samples" / f"caviar_corridor_{args.clip}.xml")
    truth = [labels[k * stride] for k in range(len(found))]
    zones = import_config(json.loads((ROOT / "zones" / "caviar_corridor.json").read_text(encoding="utf-8")))

    tracker = Tracker(TrackerSettings(confidence=args.confidence, max_lost_s=args.lost))
    tracked: list[list] = [[] for _ in found]
    for k, detections in enumerate(found):
        for frame, track, box, _ in tracker.update(k, k * stride / FPS, detections):
            tracked[frame].append((track, *box))
    tracked = [np.array(t).reshape(-1, 5) for t in tracked]

    expected = analyse(observations(truth, stride, info.width, info.height), zones)
    measured = analyse(observations(tracked, stride, info.width, info.height), zones)
    result = {"clip": args.clip, "frames": len(found), "sample_fps": round(FPS / stride, 2),
              "confidence": args.confidence, "labelled_people": len({int(p[0]) for t in truth for p in t}),
              "tracks": tracker.confirmed_count,
              "tracking": {f"iou_{t}": tracking_scores(truth, tracked, t) for t in (0.5, 0.3)}, "zones": {}}
    for zone in zones:
        a, b = expected.statistics[zone.id], measured.statistics[zone.id]
        error = measured.series[zone.id] - expected.series[zone.id]
        result["zones"][zone.name] = {
            "average_labelled": a["average"], "average_measured": b["average"],
            "mean_abs_error": float(np.abs(error).mean()), "exact_share": float((error == 0).mean()),
            "peak": [a["peak"], b["peak"]], "entries": [a["entries"], b["entries"]], "exits": [a["exits"], b["exits"]],
            "completed_visits": [a["dwell"]["completed"], b["dwell"]["completed"]],
            "median_dwell_s": [a["dwell"]["median_s"], b["dwell"]["median_s"]]}
    result["transitions"] = [int(np.sum(expected.matrix)), int(np.sum(measured.matrix))]
    result["matrix_labelled"], result["matrix_measured"] = expected.matrix, measured.matrix

    print(f"Corridor {args.clip.upper()}: {result['frames']} frames at {result['sample_fps']} fps, "
          f"{result['labelled_people']} labelled people, {result['tracks']} tracks")
    for name, s in result["tracking"].items():
        print(f"  {name}: " + "  ".join(f"{k} {v:.3f}" if isinstance(v, float) else f"{k} {v}" for k, v in s.items()))
    print("  zone (labelled / measured)")
    for name, z in result["zones"].items():
        dwell = " / ".join("-" if v is None else f"{v:.1f}" for v in z["median_dwell_s"])
        print(f"  {name:16} avg {z['average_labelled']:.2f}/{z['average_measured']:.2f}  MAE {z['mean_abs_error']:.2f}"
              f"  exact {z['exact_share']:.0%}  peak {z['peak'][0]}/{z['peak'][1]}  in {z['entries'][0]}/{z['entries'][1]}"
              f"  out {z['exits'][0]}/{z['exits'][1]}  median dwell {dwell} s")
    print(f"  transitions {result['transitions'][0]}/{result['transitions'][1]}"
          f"  matrix {result['matrix_labelled']} / {result['matrix_measured']}")
    print(f"  finished in {time.perf_counter() - started:.0f} s")
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(result, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
