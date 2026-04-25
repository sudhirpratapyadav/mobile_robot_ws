"""Task REST endpoints — thin layer, delegates to mission_service."""
import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select, desc
from sqlalchemy.ext.asyncio import AsyncSession

from db.database import get_db
from db.models import DbTask, DbUser, DbAuditLog
from api.services.task_service import task_to_dict
from api.services.building_service import get_all_rooms, get_room
from api.services.mission_service import dispatch_task, dispatch_delivery, abort_task, confirm_receipt, confirm_load, confirm_arrival

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["tasks"])


@router.get("/tasks")
async def get_tasks(
    limit: int = Query(50, le=200),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(DbTask).order_by(desc(DbTask.dispatched_at)).limit(limit).offset(offset)
    )
    return [task_to_dict(t) for t in result.scalars().all()]


@router.get("/tasks/active")
async def get_active_task(db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(DbTask)
        .where(DbTask.status.in_(["pending", "in_progress", "waiting_pickup", "in_transit", "waiting_handoff"]))
        .order_by(desc(DbTask.dispatched_at))
        .limit(1)
    )
    task = result.scalar_one_or_none()
    return task_to_dict(task) if task else None


@router.get("/rooms")
async def get_rooms():
    """Rooms come directly from annotation files — no DB."""
    return [
        {"id": r["id"], "label": r["label"], "floor": r["floor"]}
        for r in get_all_rooms()
    ]


@router.get("/users")
async def get_users(db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(DbUser).order_by(DbUser.name))
    return [
        {"id": u.id, "name": u.name, "role": u.role, "active": u.active}
        for u in result.scalars().all()
    ]


@router.get("/audit")
async def get_audit_log(
    limit: int = Query(100, le=500),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(DbAuditLog).order_by(desc(DbAuditLog.timestamp)).limit(limit)
    )
    return [
        {
            "id": e.id,
            "eventType": e.event_type,
            "userId": e.user_id,
            "taskId": e.task_id,
            "details": e.details,
            "timestamp": e.timestamp.isoformat(),
        }
        for e in result.scalars().all()
    ]


class CreateTaskRequest(BaseModel):
    payloadType: str
    payloadNotes: str = ""
    destinationRoom: str
    priority: str = "normal"
    dispatchedBy: str


class CreateDeliveryRequest(BaseModel):
    payloadType: str
    payloadNotes: str = ""
    pickupRoom: str
    destinationRoom: str
    priority: str = "normal"
    dispatchedBy: str


class UpdateTaskRequest(BaseModel):
    status: Literal["aborted", "receipt_confirmed", "load_confirmed", "call_confirmed"]
    receivedBy: str | None = None


@router.post("/tasks")
async def create_task_endpoint(req: CreateTaskRequest, db: AsyncSession = Depends(get_db)):
    room = get_room(req.destinationRoom)
    if not room:
        raise HTTPException(status_code=404, detail=f"Room '{req.destinationRoom}' not found")

    try:
        task = await dispatch_task(
            db,
            room=room,
            payload_type=req.payloadType,
            payload_notes=req.payloadNotes,
            priority=req.priority,
            actor=req.dispatchedBy,
        )
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))

    return task_to_dict(task)


@router.post("/tasks/delivery")
async def create_delivery_endpoint(req: CreateDeliveryRequest, db: AsyncSession = Depends(get_db)):
    pickup = get_room(req.pickupRoom)
    if not pickup:
        raise HTTPException(status_code=404, detail=f"Pickup room '{req.pickupRoom}' not found")
    dest = get_room(req.destinationRoom)
    if not dest:
        raise HTTPException(status_code=404, detail=f"Destination room '{req.destinationRoom}' not found")

    try:
        task = await dispatch_delivery(
            db,
            pickup_room=pickup,
            destination_room=dest,
            payload_type=req.payloadType,
            payload_notes=req.payloadNotes,
            priority=req.priority,
            actor=req.dispatchedBy,
        )
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))

    return task_to_dict(task)


@router.patch("/tasks/{task_id}")
async def update_task_endpoint(
    task_id: str,
    req: UpdateTaskRequest,
    db: AsyncSession = Depends(get_db),
):
    try:
        if req.status == "aborted":
            task = await abort_task(db, task_id=task_id, actor=req.receivedBy or "system")
        elif req.status == "receipt_confirmed":
            task = await confirm_receipt(db, task_id=task_id, actor=req.receivedBy or "system")
        elif req.status == "load_confirmed":
            task = await confirm_load(db, task_id=task_id, actor=req.receivedBy or "system")
        elif req.status == "call_confirmed":
            task = await confirm_arrival(db, task_id=task_id, actor=req.receivedBy or "system")
        else:
            raise HTTPException(status_code=400, detail=f"Unhandled status: {req.status}")
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

    from api.ws import broadcast
    await broadcast({"type": "task_update", "payload": task_to_dict(task)})
    return task_to_dict(task)
