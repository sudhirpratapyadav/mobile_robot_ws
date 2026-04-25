"""
Cached robot state — single source of truth for the API layer.

Updated exclusively by bus_consumer.py as events arrive from the Event Bus.
Read by ws.py when new clients connect (so they get current state immediately).

No ROS imports. No FastAPI imports.
"""
from datetime import datetime, timezone
import math
import time


# ── Path simplification ──────────────────────────────────────────────────────

def _rdp_simplify(points: list[dict], epsilon: float) -> list[dict]:
    """Ramer-Douglas-Peucker path simplification. epsilon in ROS metres."""
    if len(points) < 3:
        return points
    x1, y1 = points[0]['x'], points[0]['y']
    x2, y2 = points[-1]['x'], points[-1]['y']
    dx, dy = x2 - x1, y2 - y1
    line_len_sq = dx * dx + dy * dy
    max_dist, max_idx = 0.0, 0
    for i in range(1, len(points) - 1):
        px, py = points[i]['x'], points[i]['y']
        if line_len_sq == 0:
            dist = math.hypot(px - x1, py - y1)
        else:
            t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / line_len_sq))
            dist = math.hypot(px - x1 - t * dx, py - y1 - t * dy)
        if dist > max_dist:
            max_dist, max_idx = dist, i
    if max_dist > epsilon:
        left  = _rdp_simplify(points[:max_idx + 1], epsilon)
        right = _rdp_simplify(points[max_idx:], epsilon)
        return left[:-1] + right
    return [points[0], points[-1]]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ── Robot state ──────────────────────────────────────────────────────────────

robot_state: dict = {
    "status": "idle",
    "pose": None,
    "battery": {
        "percentage": 0.0,
        "voltage": 0.0,
        "charging": False,
        "estimatedMinutesRemaining": 0,
    },
    "estopActive": False,
    "compartmentLocked": True,
    "updatedAt": _now(),
}

# ── Navigation status ────────────────────────────────────────────────────────

nav_status: dict = {
    "active":            False,
    "distanceRemaining": None,
    "distanceTotal":     None,   # initial distance of current SM nav phase
    "progressPct":       None,   # SM-phase progress 0–100, server-computed
    "etaSec":            None,
    "elapsedSec":        None,
    "recoveries":        0,
    "btState":           "Idle",
}

# ── Current planned path ─────────────────────────────────────────────────────

current_path: list[dict] = []

# ── SM-driven nav tracking ───────────────────────────────────────────────────
# Progress and ETA are anchored to when the Mission SM entered a navigation
# phase — NOT to individual Nav2 goals.  Recovery, replanning, and new Nav2
# goals within the same SM phase are invisible to these calculations.
#
# Reset when the SM transitions INTO a nav phase (new segment) or to idle.

_NAV_PHASES = {"navigating_to_pickup", "navigating", "returning"}

_nav_phase_start_mono: float | None = None   # monotonic timestamp of SM phase entry
_nav_phase_initial_dist: float | None = None  # first distanceRemaining > 0 after phase entry


# ── Updaters (called by bus_consumer) ────────────────────────────────────────

def apply_event(event_type: str, data: dict):
    """Mutate cached state in-place based on incoming event type."""
    global robot_state, nav_status, current_path
    global _nav_phase_start_mono, _nav_phase_initial_dist

    if event_type == "pose":
        robot_state = {**robot_state, "pose": data, "updatedAt": _now()}

    elif event_type == "battery":
        robot_state = {**robot_state, "battery": data, "updatedAt": _now()}

    elif event_type == "estop":
        robot_state = {
            **robot_state,
            "estopActive": data["active"],
            "status": "estop" if data["active"] else robot_state["status"],
            "updatedAt": _now(),
        }

    elif event_type == "compartment":
        robot_state = {**robot_state, "compartmentLocked": data["locked"], "updatedAt": _now()}

    elif event_type == "path":
        raw = data.get("points", [])
        current_path = _rdp_simplify(raw, epsilon=0.1) if len(raw) > 2 else raw

    elif event_type == "nav_status":
        was_active = nav_status.get("active", False)
        merged     = {**nav_status, **data}

        dist_rem = merged.get("distanceRemaining")

        # When a nav segment ends (active True→False), clear the initial distance
        # so it is re-captured fresh for the next segment.  This prevents a stale
        # _nav_phase_initial_dist from bleeding into a subsequent navigate_to call
        # that doesn't go through an SM phase transition (e.g. _return_to_base).
        if was_active and merged.get("active") is False:
            _nav_phase_initial_dist = None

        # Auto-initialize tracker if nav is active but the SM phase event was
        # never seen (e.g. server restarted mid-task).  Progress will start
        # from wherever the robot currently is rather than showing nothing.
        if (_nav_phase_start_mono is None
                and merged.get("active") is True
                and dist_rem is not None and dist_rem > 0):
            _nav_phase_start_mono   = time.monotonic()
            _nav_phase_initial_dist = dist_rem

        # Capture the initial distance on the first feedback after a nav phase
        # started (i.e. first non-zero distanceRemaining we receive).
        # Also re-anchor the start time here so elapsed-time ETA is accurate
        # even when the SM phase fired long before the robot started moving.
        if (_nav_phase_start_mono is not None
                and _nav_phase_initial_dist is None
                and dist_rem is not None and dist_rem > 0):
            _nav_phase_initial_dist = dist_rem
            _nav_phase_start_mono   = time.monotonic()   # anchor to actual move start
            merged["distanceTotal"] = dist_rem

        # Compute progress and ETA purely from SM-phase start + current distance.
        # Nav2 replanning, recovery, or new Nav2 goals do NOT reset these.
        if (_nav_phase_start_mono is not None
                and _nav_phase_initial_dist is not None
                and dist_rem is not None):
            elapsed      = time.monotonic() - _nav_phase_start_mono
            dist_covered = max(0.0, _nav_phase_initial_dist - dist_rem)

            merged["distanceTotal"] = _nav_phase_initial_dist
            merged["progressPct"]   = min(100.0, round(
                dist_covered / _nav_phase_initial_dist * 100, 1
            ))

            # Only update ETA once we have enough data for a reliable speed.
            # Until then, keep whatever was stored (avoids showing nothing).
            if elapsed > 1.0 and dist_covered > 0.05:
                speed = dist_covered / elapsed
                merged["etaSec"] = round(dist_rem / speed, 1)
        else:
            merged["progressPct"] = None

        # Keep btState stable: don't flicker back to "Planning" while the robot
        # is moving — Nav2 continuous replanning fires ComputePath RUNNING even
        # when FollowPath is also RUNNING.
        if (merged.get("active") is True
                and data.get("btState") == "Planning"
                and nav_status.get("btState") == "Following Path"):
            merged["btState"] = "Following Path"

        nav_status = merged

        # Reflect navigation activity in robot_state.status
        if data.get("active") is True and robot_state["status"] not in ("estop",):
            robot_state = {**robot_state, "status": "moving", "updatedAt": _now()}
        elif data.get("active") is False and robot_state["status"] == "moving":
            robot_state = {**robot_state, "status": "idle", "updatedAt": _now()}

    elif event_type == "mission_phase":
        phase = data.get("phase", "")

        if phase in _NAV_PHASES:
            # New navigation segment — anchor progress tracking to now.
            _nav_phase_start_mono   = time.monotonic()
            _nav_phase_initial_dist = None   # captured on first feedback
            # Clear stale progress/ETA so the bar doesn't show old data
            nav_status = {
                **nav_status,
                "distanceTotal": None,
                "progressPct":   None,
                "etaSec":        None,
            }

        elif phase in ("idle", "charging"):
            # Task complete — clear everything.
            _nav_phase_start_mono   = None
            _nav_phase_initial_dist = None
            nav_status = {
                **nav_status,
                "distanceTotal": None,
                "progressPct":   None,
                "etaSec":        None,
            }
