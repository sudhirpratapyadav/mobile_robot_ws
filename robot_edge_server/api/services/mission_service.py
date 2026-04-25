"""
Mission Service
===============
Orchestrates the full lifecycle of a mission action:
  SM transition → Nav2 call → DB update

Routers call this service and return the result. They do not touch the SM
or the ROS adapter directly. This is the only place that imports from both
layers simultaneously.
"""
import logging

from sqlalchemy.ext.asyncio import AsyncSession

from services.mission_sm import mission, MissionPhase, InvalidTransitionError
from api.services.task_service import create_task, update_task_status

logger = logging.getLogger(__name__)


async def dispatch_task(
    db: AsyncSession,
    *,
    room: dict,
    payload_type: str,
    payload_notes: str,
    priority: str,
    actor: str,
):
    """
    Navigate task: send the robot directly to destination (no pickup step).
    Raises ValueError if the SM is not in a dispatchable state.
    Raises RuntimeError if Nav2 rejects the goal.
    """
    if mission.phase != MissionPhase.IDLE:
        raise ValueError(f"Robot is busy (phase: {mission.phase.value})")

    task = await create_task(
        db,
        task_type="navigate",
        payload_type=payload_type,
        payload_notes=payload_notes,
        destination_floor=room["floor"],
        destination_room=room["id"],
        destination_label=room["label"],
        destination_map_x=room["x"],
        destination_map_y=room["y"],
        destination_map_theta=room.get("theta", 0.0),
        priority=priority,
        dispatched_by=actor,
    )

    try:
        mission.transition("dispatch_call", actor=actor, task_id=task.id, task_type="navigate")
    except InvalidTransitionError as e:
        logger.error(f"dispatch_task SM transition failed: {e}")
        raise

    from ros_adapter.actions import navigate_to
    accepted = await navigate_to(room["x"], room["y"], room["theta"], task_id=task.id)
    if not accepted:
        raise RuntimeError("Nav2 rejected the navigation goal")

    return task


async def dispatch_delivery(
    db: AsyncSession,
    *,
    pickup_room: dict,
    destination_room: dict,
    payload_type: str,
    payload_notes: str,
    priority: str,
    actor: str,
):
    """
    Delivery task: robot goes to pickup first, sender loads, then delivers to destination.
    Raises ValueError if the SM is not in a dispatchable state.
    Raises RuntimeError if Nav2 rejects the goal.
    """
    if mission.phase != MissionPhase.IDLE:
        raise ValueError(f"Robot is busy (phase: {mission.phase.value})")

    task = await create_task(
        db,
        task_type="delivery",
        payload_type=payload_type,
        payload_notes=payload_notes,
        pickup_floor=pickup_room["floor"],
        pickup_room=pickup_room["id"],
        pickup_label=pickup_room["label"],
        pickup_map_x=pickup_room["x"],
        pickup_map_y=pickup_room["y"],
        destination_floor=destination_room["floor"],
        destination_room=destination_room["id"],
        destination_label=destination_room["label"],
        destination_map_x=destination_room["x"],
        destination_map_y=destination_room["y"],
        destination_map_theta=destination_room.get("theta", 0.0),
        priority=priority,
        dispatched_by=actor,
    )

    try:
        mission.transition("dispatch_delivery", actor=actor, task_id=task.id, task_type="delivery")
    except InvalidTransitionError as e:
        logger.error(f"dispatch_delivery SM transition failed: {e}")
        raise

    from ros_adapter.actions import navigate_to
    accepted = await navigate_to(
        pickup_room["x"], pickup_room["y"], pickup_room["theta"], task_id=task.id
    )
    if not accepted:
        raise RuntimeError("Nav2 rejected the navigation goal")

    return task


async def confirm_load(db: AsyncSession, *, task_id: str, actor: str):
    """
    Sender confirms item is loaded at pickup. Robot heads to destination.
    Raises ValueError if task not found.
    Raises RuntimeError if Nav2 rejects the goal.
    """
    task = await update_task_status(db, task_id, "in_transit")
    if task is None:
        raise ValueError(f"Task {task_id} not found")

    try:
        mission.transition("load_confirmed", actor=actor, task_id=task_id)
    except InvalidTransitionError as e:
        logger.warning(f"confirm_load SM transition skipped: {e}")

    from ros_adapter.actions import navigate_to
    accepted = await navigate_to(
        task.destination_map_x, task.destination_map_y,
        task.destination_map_theta, task_id=task_id
    )
    if not accepted:
        raise RuntimeError("Nav2 rejected the navigation goal to destination")

    return task


async def abort_task(db: AsyncSession, *, task_id: str, actor: str):
    """
    Abort the active task: update DB, cancel Nav2 goal, SM → idle.
    Raises ValueError if the task is not found.
    """
    task = await update_task_status(db, task_id, "aborted")
    if task is None:
        raise ValueError(f"Task {task_id} not found")

    from ros_adapter.actions import cancel_navigation
    await cancel_navigation()

    try:
        mission.transition("abort_task", actor=actor, task_id=task_id)
    except InvalidTransitionError as e:
        logger.warning(f"abort_task SM transition skipped: {e}")

    return task


async def confirm_arrival(db: AsyncSession, *, task_id: str, actor: str):
    """
    Acknowledge robot arrival for a navigate task (no item handoff).
    SM: at_destination → completing → idle
    DB: task → completed (with completed_at)
    """
    task = await update_task_status(db, task_id, "completed")
    if task is None:
        raise ValueError(f"Task {task_id} not found")

    try:
        mission.transition("call_confirmed", actor=actor, task_id=task_id)
        if mission.can_transition("task_done"):
            mission.transition("task_done", actor="system")
    except InvalidTransitionError as e:
        logger.warning(f"confirm_arrival SM transition skipped: {e}")

    return task


async def confirm_receipt(db: AsyncSession, *, task_id: str, actor: str):
    """
    Confirm receipt and auto-complete the task.
    SM: awaiting_receipt → completing → idle
    DB: receipt_confirmed → completed (with completed_at)
    """
    task = await update_task_status(db, task_id, "receipt_confirmed", received_by=actor)
    if task is None:
        raise ValueError(f"Task {task_id} not found")

    try:
        mission.transition("receipt_confirmed", actor=actor, task_id=task_id)
        if mission.can_transition("task_done"):
            mission.transition("task_done", actor="system")
            task = await update_task_status(db, task_id, "completed")
    except InvalidTransitionError as e:
        logger.warning(f"confirm_receipt SM transition skipped: {e}")

    return task
