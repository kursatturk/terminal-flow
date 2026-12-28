"""Zone definitions, validation and the JSON configuration format."""
import re
from dataclasses import dataclass

from .geometry import GeometryError, validate_polygon

FORMAT = "terminalflow-zones"
FORMAT_VERSION = 1
MAX_ZONES = 8
MAX_CAPACITY = 10_000


class ZoneError(ValueError):
    """The zone configuration cannot be used. The message is shown to the user."""


@dataclass(frozen=True, slots=True)
class Zone:
    id: str
    name: str
    points: tuple[tuple[float, float], ...]  # normalised to the video frame
    capacity: int
    color: int  # palette slot, fixed for the life of the zone

    def as_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "capacity": self.capacity, "color": self.color,
                "points": [[round(x, 5), round(y, 5)] for x, y in self.points]}


def parse_zones(items) -> list[Zone]:
    """Validate a list of zone dictionaries from the interface or a file."""
    if not isinstance(items, list):
        raise ZoneError("Zones must be a list.")
    if len(items) > MAX_ZONES:
        raise ZoneError(f"At most {MAX_ZONES} zones are supported.")
    zones: list[Zone] = []
    names, ids, used = set(), set(), set()
    for number, item in enumerate(items, 1):
        if not isinstance(item, dict):
            raise ZoneError(f"Zone {number} is not an object.")
        name = " ".join(str(item.get("name") or "").split())
        if not name:
            raise ZoneError(f"Zone {number} needs a name.")
        if len(name) > 40:
            raise ZoneError(f"The name of zone {number} is longer than 40 characters.")
        if name.casefold() in names:
            raise ZoneError(f'Two zones are called "{name}". Give each zone its own name.')
        capacity = item.get("capacity", 10)
        if isinstance(capacity, bool) or not isinstance(capacity, (int, float)) \
                or not 1 <= capacity <= MAX_CAPACITY or int(capacity) != capacity:
            raise ZoneError(f'The capacity of "{name}" must be a whole number from 1 to {MAX_CAPACITY}.')
        points = item.get("points")
        if not isinstance(points, (list, tuple)):
            raise ZoneError(f'"{name}" has no vertices.')
        try:
            polygon = validate_polygon(points)
        except GeometryError as error:
            raise ZoneError(f'"{name}": {error}') from None
        zone_id = str(item.get("id") or "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", zone_id) or zone_id in ids:
            zone_id = next(f"z{i}" for i in range(1, 100) if f"z{i}" not in ids)
        color = item.get("color")
        if not isinstance(color, int) or isinstance(color, bool) or not 0 <= color < MAX_ZONES or color in used:
            color = next(i for i in range(MAX_ZONES) if i not in used)
        names.add(name.casefold())
        ids.add(zone_id)
        used.add(color)
        zones.append(Zone(zone_id, name, tuple(polygon), int(capacity), color))
    return zones


def export_config(zones: list[Zone], width: int, height: int) -> dict:
    return {"format": FORMAT, "version": FORMAT_VERSION, "coordinates": "normalised",
            "video": {"width": width, "height": height}, "zones": [z.as_dict() for z in zones]}


def import_config(data) -> list[Zone]:
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ZoneError("This is not a TerminalFlow zone file.")
    if data.get("version") != FORMAT_VERSION:
        raise ZoneError(f"This zone file uses version {data.get('version')}. Version {FORMAT_VERSION} is supported.")
    return parse_zones(data.get("zones"))
