"""
Event Bus consumer — asyncio background task.

Drains events from the Event Bus queue (produced by the ROS adapter thread),
applies them to the cached robot state, broadcasts to WebSocket clients, and
advances the Mission State Machine on nav/battery events.

This is the bridge between the two layers. It runs inside the FastAPI asyncio loop.
"""
import asyncio
import logging
from datetime import datetime, timezone

from bridge.event_bus import event_queue
from api import state as robot_state_cache
from api.ws import broadcast
from api.services.task_service import task_to_dict

logger = logging.getLogger(__name__)

# Low-battery threshold for auto-return (percentage 0–100)
LOW_BATTERY_THRESHOLD = 20
# Battery percentage considered "full enough" to leave charging
FULL_BATTERY_THRESHOLD = 95


async def run():
    """
    Long-running coroutine. Call via asyncio.create_task() on FastAPI startup.
    Runs forever, draining the queue as events arrive.
    """
    logger.info("Event Bus consumer started")
    while True:
        try:
            event = await event_queue.get()
            robot_state_cache.apply_event(event.type, event.data)
            await _dispatch(event.type, event.data)
            event_queue.task_done()
        except asyncio.CancelledError:
            logger.info("Event Bus consumer cancelled")
            break
        except Exception as e:
            logger.error(f"Bus consumer error: {e}", exc_info=True)


# ── Event dispatcher ──────────────────────────────────────────────────────────

async def _dispatch(event_type: str, data: dict):
    if event_type in ("pose", "estop", "compartment"):
        await broadcast({"type": "robot_state", "payload": robot_state_cache.robot_state})

    elif event_type == "battery":
        await broadcast({"type": "robot_state", "payload": robot_state_cache.robot_state})
        await _handle_battery(data)

    elif event_type == "nav_status":
        await broadcast({"type": "nav_status", "payload": robot_state_cache.nav_status})
        # robot_state.status (moving/idle) is derived from nav_status — broadcast both
        await broadcast({"type": "robot_state", "payload": robot_state_cache.robot_state})

    elif event_type == "path":
        await broadcast({"type": "path", "payload": {"points": robot_state_cache.current_path}})

    elif event_type == "goal_result":
        await _handle_goal_result(data)

    elif event_type == "mission_phase":
        await _handle_mission_phase(data)


# ── mission_phase handler ─────────────────────────────────────────────────────

async def _handle_mission_phase(data: dict):
    """Persist transition to audit log and broadcast to WebSocket clients."""
    await broadcast({"type": "mission_phase", "payload": data})

    try:
        from db.database import SessionLocal
        from db.models import DbAuditLog
        async with SessionLocal() as db:
            db.add(DbAuditLog(
                event_type="mission_transition",
                user_id=data.get("actor"),
                task_id=data.get("taskId"),
                details={
                    "trigger":   data.get("trigger"),
                    "from":      data.get("prevPhase"),
                    "to":        data.get("phase"),
                    "taskType":  data.get("taskType"),
                    "metadata":  data.get("metadata"),
                },
            ))
            await db.commit()
    except Exception as e:
        logger.error(f"mission_phase DB write failed: {e}")


# ── goal_result handler ───────────────────────────────────────────────────────

async def _handle_goal_result(data: dict):
    """
    Nav2 reported goal success or failure.

    Advances the Mission SM:
      - success + phase NAVIGATING_TO_PICKUP → nav_arrived_pickup
      - success + phase NAVIGATING           → nav_arrived
      - success + phase RETURNING            → nav_arrived_dock
      - failure (any nav phase)              → nav_failed
    """
    from services.mission_sm import mission, MissionPhase, InvalidTransitionError

    task_id   = data.get("task_id")
    succeeded = data.get("succeeded", False)
    cancelled = data.get("cancelled", False)

    # Determine the right SM trigger
    if succeeded:
        phase_trigger_map = {
            MissionPhase.NAVIGATING_TO_PICKUP: "nav_arrived_pickup",
            MissionPhase.NAVIGATING:           "nav_arrived",
            MissionPhase.RETURNING:            "nav_arrived_dock",
        }
        trigger = phase_trigger_map.get(mission.phase)
        if trigger is None:
            logger.warning(
                f"goal_result (success) received but SM is in unexpected phase: {mission.phase}"
            )
    elif cancelled:
        # Intentional cancel — robot stopped cleanly.
        # abort_complete is NOT triggered here: abort_task navigates to dock and
        # stays in RETURNING until the dock nav arrives (nav_arrived_dock → charging)
        # or the user presses Stop Return (which calls abort_complete explicitly).
        trigger = None
    else:
        trigger = "nav_failed" if mission.can_transition("nav_failed") else None

    if trigger:
        try:
            mission.transition(trigger, actor="system:nav2", metadata={"taskId": task_id})
        except InvalidTransitionError as e:
            logger.warning(f"goal_result SM transition skipped: {e}")

    # Update task DB status
    if not task_id:
        return
    try:
        from db.database import SessionLocal
        from db.models import DbTask
        from sqlalchemy import select
        async with SessionLocal() as db:
            result = await db.execute(select(DbTask).where(DbTask.id == task_id))
            task = result.scalar_one_or_none()
            if not task or task.status not in ("pending", "in_progress", "in_transit"):
                return
            if succeeded:
                # Delivery task arrived at pickup → waiting_pickup
                # Any task arrived at destination / dock → waiting_handoff
                from services.mission_sm import mission, MissionPhase
                if mission.phase == MissionPhase.AT_PICKUP:
                    task.status = "waiting_pickup"
                else:
                    task.status = "waiting_handoff"
            else:
                task.status = "failed"
                task.completed_at = datetime.now(timezone.utc).replace(tzinfo=None)
            await db.commit()
            await broadcast({"type": "task_update", "payload": task_to_dict(task)})
            logger.info(f"Task {task_id} → {task.status}")
    except Exception as e:
        logger.error(f"goal_result DB update failed: {e}")


# ── battery handler ───────────────────────────────────────────────────────────

async def _handle_battery(data: dict):
    """
    Auto-advance the SM on battery events:
      - Low battery while IDLE  → return_to_dock
      - Charging detected while RETURNING → nav_arrived_dock (robot docked)
      - Battery full while CHARGING → battery_full
    """
    from services.mission_sm import mission, MissionPhase, InvalidTransitionError

    pct      = data.get("percentage", 100)
    charging = data.get("charging", False)

    try:
        if (pct < LOW_BATTERY_THRESHOLD
                and mission.phase == MissionPhase.IDLE
                and mission.can_transition("return_to_dock")):
            logger.info(f"Battery low ({pct:.0f}%) — auto returning to dock")
            mission.transition("return_to_dock", actor="system:battery_monitor",
                               metadata={"battery_pct": pct})

        elif (charging
              and mission.phase == MissionPhase.RETURNING
              and mission.can_transition("nav_arrived_dock")):
            # Charging signal confirms dock arrived even without nav goal result
            mission.transition("nav_arrived_dock", actor="system:battery_monitor",
                               metadata={"battery_pct": pct})

        elif (pct >= FULL_BATTERY_THRESHOLD
              and mission.phase == MissionPhase.CHARGING
              and mission.can_transition("battery_full")):
            logger.info(f"Battery full ({pct:.0f}%) — returning to idle")
            mission.transition("battery_full", actor="system:battery_monitor",
                               metadata={"battery_pct": pct})

    except InvalidTransitionError as e:
        logger.warning(f"battery SM transition skipped: {e}")


