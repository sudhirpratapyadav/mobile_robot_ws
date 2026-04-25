"""
Mission State Machine
=====================
Single source of truth for the robot's current mission phase.

Loaded from config/state_machine.yaml, which defines all valid phases and
the legal (from_phase, trigger) → to_phase mappings.

This class is intentionally thin:
  - Validates that a transition is legal per the YAML definition
  - Updates the current phase
  - Emits a mission_phase event onto the Event Bus (non-blocking)

Everything else (DB writes, nav calls, WS broadcasts) lives in the callers
(bus_consumer.py, tasks.py, compartment.py). The SM has no imports from
FastAPI, SQLAlchemy, or ROS.

Usage
-----
    from services.mission_sm import mission, MissionPhase, InvalidTransitionError

    # Attempt a transition
    try:
        mission.transition("dispatch_call", actor="user:42", task_id=task.id)
    except InvalidTransitionError as e:
        ...  # guard against invalid trigger

    # Read current phase
    if mission.phase == MissionPhase.AT_DESTINATION:
        ...

    # Check before transitioning (optional guard)
    if mission.can_transition("cabinet_opened_dest"):
        mission.transition("cabinet_opened_dest")
"""
import logging
import pathlib
from datetime import datetime, timezone
from enum import Enum

import yaml

from bridge.event_bus import RobotEvent, event_queue

logger = logging.getLogger(__name__)

_CONFIG_PATH = pathlib.Path(__file__).parent.parent / "config" / "state_machine.yaml"
_WILDCARD = "*"


# ── Phase enum ────────────────────────────────────────────────────────────────

class MissionPhase(str, Enum):
    """All valid mission phases. Values match the keys in state_machine.yaml."""
    IDLE                = "idle"
    NAVIGATING_TO_PICKUP = "navigating_to_pickup"
    AT_PICKUP           = "at_pickup"
    AWAITING_LOAD       = "awaiting_load"
    NAVIGATING          = "navigating"
    AT_DESTINATION      = "at_destination"
    AWAITING_RECEIPT    = "awaiting_receipt"
    COMPLETING          = "completing"
    RETURNING           = "returning"
    CHARGING            = "charging"
    ERROR               = "error"


class InvalidTransitionError(Exception):
    """Raised when a trigger is not valid from the current phase."""


# ── State machine ─────────────────────────────────────────────────────────────

class MissionStateMachine:
    """
    Loaded once at import time (singleton below). Thread-safe for reads;
    transition() should only be called from the asyncio event loop thread.
    """

    def __init__(self, config_path: pathlib.Path = _CONFIG_PATH):
        with open(config_path) as f:
            cfg = yaml.safe_load(f)

        # Build lookup: (from_phase_value, trigger) → to_phase_value
        self._transitions: dict[tuple[str, str], str] = {}
        for t in cfg.get("transitions", []):
            froms = t["from"]
            to_phase = t["to"]
            trigger = t["trigger"]
            if froms == _WILDCARD:
                for phase in MissionPhase:
                    self._transitions[(phase.value, trigger)] = to_phase
            else:
                for from_phase in froms:
                    self._transitions[(from_phase, trigger)] = to_phase

        # Display names for each phase (for broadcasting to UI)
        self._display: dict[str, str] = {
            k: v["display"] for k, v in cfg.get("phases", {}).items()
        }

        # ── Runtime state ──
        self.phase: MissionPhase = MissionPhase.IDLE
        self.task_id: str | None = None
        # "delivery" (has pickup step) | "call" (direct to destination) | None
        self.task_type: str | None = None

    # ── Public API ────────────────────────────────────────────────────────────

    def can_transition(self, trigger: str) -> bool:
        """Return True if trigger is valid from the current phase."""
        return (self.phase.value, trigger) in self._transitions

    def transition(
        self,
        trigger: str,
        *,
        actor: str | None = None,
        task_id: str | None = None,
        task_type: str | None = None,
        metadata: dict | None = None,
    ) -> MissionPhase:
        """
        Execute a transition.

        Raises InvalidTransitionError if the trigger is not valid from the
        current phase. On success, emits a mission_phase event to the bus
        (non-blocking put_nowait) and returns the new phase.

        Parameters
        ----------
        trigger   : trigger name as defined in state_machine.yaml
        actor     : who initiated this (e.g. "user:42", "system:battery_monitor")
        task_id   : set when a new task begins (dispatch_* triggers)
        task_type : "delivery" or "call" — set on dispatch triggers
        metadata  : arbitrary dict for extra context in the audit log
        """
        key = (self.phase.value, trigger)
        if key not in self._transitions:
            raise InvalidTransitionError(
                f"Trigger '{trigger}' is not valid from phase '{self.phase.value}'. "
                f"Valid triggers: {self._valid_triggers_from(self.phase)}"
            )

        new_phase = MissionPhase(self._transitions[key])
        old_phase = self.phase

        # ── Update internal state ──
        self.phase = new_phase
        if task_id is not None:
            self.task_id = task_id
        if task_type is not None:
            self.task_type = task_type
        if new_phase == MissionPhase.IDLE:
            # Task complete — clear task context
            self.task_id = None
            self.task_type = None

        # ── Emit to Event Bus (non-blocking) ──
        event_queue.put_nowait(RobotEvent(
            type="mission_phase",
            data={
                "phase":     new_phase.value,
                "prevPhase": old_phase.value,
                "trigger":   trigger,
                "taskId":    self.task_id,
                "taskType":  self.task_type,
                "actor":     actor,
                "metadata":  metadata or {},
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "display":   self._display.get(new_phase.value, new_phase.value),
            },
        ))

        logger.info(
            "[SM] %s --[%s]--> %s%s%s",
            old_phase.value,
            trigger,
            new_phase.value,
            f" | task={self.task_id}" if self.task_id else "",
            f" | actor={actor}" if actor else "",
        )
        return new_phase

    def snapshot(self) -> dict:
        """Return a serialisable snapshot of current SM state."""
        return {
            "phase":    self.phase.value,
            "display":  self._display.get(self.phase.value, self.phase.value),
            "taskId":   self.task_id,
            "taskType": self.task_type,
        }

    # ── Internal helpers ──────────────────────────────────────────────────────

    def _valid_triggers_from(self, phase: MissionPhase) -> list[str]:
        return [
            trigger
            for (from_p, trigger) in self._transitions
            if from_p == phase.value
        ]


# ── Singleton ─────────────────────────────────────────────────────────────────
# Import this everywhere: `from services.mission_sm import mission`
mission = MissionStateMachine()
