"""
Task business logic — create, dispatch, and update tasks.
No ROS imports. No FastAPI imports.
"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from db.models import DbTask, DbAuditLog


async def create_task(
    db: AsyncSession,
    *,
    task_type: str = "navigate",
    payload_type: str,
    payload_notes: str,
    # Pickup — only for delivery tasks
    pickup_floor: int | None = None,
    pickup_room: str | None = None,
    pickup_label: str | None = None,
    pickup_map_x: float | None = None,
    pickup_map_y: float | None = None,
    # Destination
    destination_floor: int,
    destination_room: str,
    destination_label: str,
    destination_map_x: float,
    destination_map_y: float,
    destination_map_theta: float = 0.0,
    priority: str,
    dispatched_by: str,
) -> DbTask:
    task = DbTask(
        id=str(uuid.uuid4()),
        task_type=task_type,
        payload_type=payload_type,
        payload_notes=payload_notes,
        pickup_floor=pickup_floor,
        pickup_room=pickup_room,
        pickup_label=pickup_label,
        pickup_map_x=pickup_map_x,
        pickup_map_y=pickup_map_y,
        destination_floor=destination_floor,
        destination_room=destination_room,
        destination_label=destination_label,
        destination_map_x=destination_map_x,
        destination_map_y=destination_map_y,
        destination_map_theta=destination_map_theta,
        priority=priority,
        status="pending",
        dispatched_by=dispatched_by,
        dispatched_at=datetime.now(timezone.utc),
    )
    db.add(task)
    await db.commit()
    await db.refresh(task)

    details: dict = {"destination": destination_label, "priority": priority, "taskType": task_type}
    if task_type == "delivery":
        details["pickup"] = pickup_label
    db.add(DbAuditLog(
        event_type="task_created",
        user_id=dispatched_by,
        task_id=task.id,
        details=details,
    ))
    await db.commit()
    return task


def task_to_dict(task: "DbTask") -> dict:
    pickup = None
    if task.task_type == "delivery" and task.pickup_room:
        pickup = {
            "floor": task.pickup_floor,
            "room":  task.pickup_room,
            "label": task.pickup_label,
            "mapX":  task.pickup_map_x,
            "mapY":  task.pickup_map_y,
        }
    return {
        "id":           task.id,
        "taskType":     task.task_type,
        "payloadType":  task.payload_type,
        "payloadNotes": task.payload_notes,
        "pickup":       pickup,
        "destination": {
            "floor": task.destination_floor,
            "room":  task.destination_room,
            "label": task.destination_label,
            "mapX":  task.destination_map_x,
            "mapY":  task.destination_map_y,
        },
        "priority":     task.priority,
        "status":       task.status,
        "dispatchedBy": task.dispatched_by,
        "dispatchedAt": task.dispatched_at.isoformat() if task.dispatched_at else None,
        "completedAt":  task.completed_at.isoformat() if task.completed_at else None,
        "receivedBy":   task.received_by,
        "path":         task.path or [],
    }


async def update_task_status(
    db: AsyncSession,
    task_id: str,
    status: str,
    received_by: str | None = None,
) -> DbTask | None:
    result = await db.execute(select(DbTask).where(DbTask.id == task_id))
    task = result.scalar_one_or_none()
    if task is None:
        return None

    task.status = status
    if status in ("completed", "aborted", "failed"):
        task.completed_at = datetime.now(timezone.utc)
    if received_by is not None:
        task.received_by = received_by

    db.add(DbAuditLog(
        event_type="task_status_updated",
        task_id=task_id,
        details={"status": status},
    ))
    await db.commit()
    await db.refresh(task)
    return task
