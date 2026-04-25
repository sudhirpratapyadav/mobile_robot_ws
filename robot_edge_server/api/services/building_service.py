"""
Read room data from annotation files.  Single source of truth — no DB.
"""
import json
import os
from pathlib import Path


def building_path() -> Path:
    env_path = os.environ.get("BUILDING_PATH")
    if env_path:
        return Path(env_path).resolve()
    return (Path(__file__).parent.parent.parent.parent / "data" / "building").resolve()


def get_all_rooms() -> list[dict]:
    """
    Return all rooms across all floors as a flat list:
      { id, label, floor, x, y, theta }
    Reads directly from annotations.json files — no DB involved.
    """
    building_dir = building_path()
    rooms = []
    for ann_file in sorted(building_dir.glob("floor_*/annotations.json")):
        try:
            data = json.loads(ann_file.read_text())
        except (json.JSONDecodeError, OSError):
            continue
        floor_id = data.get("floor", 0)
        for room in data.get("rooms", []):
            nav = room.get("navGoal", {})
            rooms.append({
                "id":    room["id"],
                "label": room.get("label", room["id"]),
                "floor": floor_id,
                "x":     float(nav.get("x", 0.0)),
                "y":     float(nav.get("y", 0.0)),
                "theta": float(nav.get("theta", 0.0)),
            })
    return rooms


def get_room(room_id: str) -> dict | None:
    """Look up a single room by id. Returns None if not found."""
    for room in get_all_rooms():
        if room["id"] == room_id:
            return room
    return None


def get_dock_location() -> dict | None:
    """
    Return the charging dock nav goal.
    Looks for a room with id 'dock' or 'charging_station' in annotations.
    Returns None if no dock is configured.
    """
    for candidate in ("dock", "charging_station", "charging_dock"):
        room = get_room(candidate)
        if room:
            return room
    return None
