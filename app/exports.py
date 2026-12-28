"""CSV and JSON exports. Times are seconds from the start of the video."""
import csv
import io

from . import __version__
from .analytics import Analysis, crossing_events, report
from .occupancy import END_REASONS, START_REASONS


def _cell(value):
    """Stop spreadsheet programs from running a zone name as a formula."""
    return "'" + value if isinstance(value, str) and value.startswith(tuple("=+-@\t\r")) else value


def _csv(header: list[str], rows) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(header)
    writer.writerows([_cell(v) for v in row] for row in rows)
    return buffer.getvalue()


def _names(a: Analysis) -> dict[str, str]:
    return {z.id: z.name for z in a.zones}


def occupancy_csv(a: Analysis) -> str:
    """One row per analysed frame and zone. `weight_s` is the time the frame represents."""
    weights = a.obs.frame_weights()
    return _csv(["time_s", "weight_s", "zone", "occupancy_tracks", "capacity_people", "alert_level_people"],
                ((f"{t:.3f}", f"{w:.3f}", z.name, int(a.series[z.id][k]), z.capacity,
                  a.statistics[z.id]["alert_level"])
                 for k, (t, w) in enumerate(zip(a.obs.times, weights)) for z in a.zones))


def events_csv(a: Analysis) -> str:
    names = _names(a)
    return _csv(["time_s", "zone", "event", "track_id", "during_detection_gap"],
                ((f"{e['time']:.3f}", names[e["zone"]], e["event"], e["track"], "yes" if e["in_gap"] else "no")
                 for e in crossing_events(a.visits)))


def dwell_csv(a: Analysis) -> str:
    """Completed visits only: both the entry and the exit were seen."""
    names = _names(a)
    return _csv(["zone", "track_id", "entry_s", "exit_s", "dwell_s"],
                ((names[v.zone], v.track, f"{v.start:.3f}", f"{v.end:.3f}", f"{v.duration:.3f}")
                 for v in a.visits if v.completed))


def visits_csv(a: Analysis) -> str:
    """Every visit, with the reason why its start or end is incomplete."""
    names = _names(a)
    return _csv(["zone", "track_id", "start_s", "end_s", "observed_s", "status", "start", "end"],
                ((names[v.zone], v.track, f"{v.start:.3f}", f"{v.end:.3f}", f"{v.duration:.3f}",
                  "completed" if v.completed else "censored", START_REASONS[v.start_reason], END_REASONS[v.end_reason])
                 for v in a.visits))


def transitions_csv(a: Analysis) -> str:
    names = _names(a)
    return _csv(["track_id", "from_zone", "to_zone", "left_s", "arrived_s", "between_s", "status", "note"],
                ((t.track, names[t.source], names[t.target], f"{t.left:.3f}", f"{t.arrived:.3f}",
                  f"{t.between_s:.3f}", "confirmed" if t.confirmed else "not confirmed", t.note)
                 for t in a.transitions))


def summary_json(a: Analysis, record: dict, title: str) -> dict:
    result = report(a)
    for zone in result["zones"]:
        del zone["occupancy"]
    return {
        "application": f"TerminalFlow {__version__}", "video": title,
        "units": {"time": "seconds from the start of the video", "occupancy": "temporary track IDs, not unique people",
                  "coordinates": "share of the frame width and height"},
        "notes": ["Alert levels are set by the user and are experimental.",
                  "Censored visits are excluded from completed dwell times.",
                  "The heatmap and all positions are in image space. No physical distances are measured."],
        "run": record,
        "results": {k: v for k, v in result.items() if k not in ("visits", "events", "reasons")},
    }


CSV_EXPORTS = {"occupancy": occupancy_csv, "events": events_csv, "dwell": dwell_csv, "visits": visits_csv,
               "transitions": transitions_csv}
