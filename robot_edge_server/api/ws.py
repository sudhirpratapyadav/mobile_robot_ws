"""
WebSocket connection manager + endpoint.

Handles:
- Fan-out of robot events to all connected clients
- Sending current cached state to newly connected clients
- Receiving and dispatching command messages from clients
"""
import asyncio
import json
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from api import state as robot_state_cache
from api.services.auth_service import verify_token

logger = logging.getLogger(__name__)
router = APIRouter()

# ── Connection manager ────────────────────────────────────────────────────────

_clients: list[WebSocket] = []


async def _connect(ws: WebSocket):
    await ws.accept()
    _clients.append(ws)
    logger.info(f"WS client connected. Total: {len(_clients)}")


def _disconnect(ws: WebSocket):
    if ws in _clients:
        _clients.remove(ws)
    logger.info(f"WS client disconnected. Total: {len(_clients)}")


async def _send(ws: WebSocket, msg: dict):
    try:
        await ws.send_text(json.dumps(msg))
    except Exception:
        _disconnect(ws)


async def broadcast(msg: dict):
    """Send to all connected clients. Remove dead connections."""
    data = json.dumps(msg)
    dead = []
    for ws in list(_clients):
        try:
            await ws.send_text(data)
        except Exception:
            dead.append(ws)
    for ws in dead:
        _disconnect(ws)


# ── WebSocket endpoint ────────────────────────────────────────────────────────

@router.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await _connect(ws)

    # Send current cached state immediately so client doesn't wait for next ROS tick
    await _send(ws, {"type": "robot_state", "payload": robot_state_cache.robot_state})
    await _send(ws, {"type": "nav_status",  "payload": robot_state_cache.nav_status})
    if robot_state_cache.current_path:
        await _send(ws, {"type": "path", "payload": {"points": robot_state_cache.current_path}})

    try:
        while True:
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                await _send(ws, {"type": "error", "payload": {"code": "PARSE_ERROR", "message": "Invalid JSON"}})
                continue

            msg_type = msg.get("type")
            payload = msg.get("payload", {})

            if msg_type == "ping":
                await _send(ws, {"type": "pong", "payload": {"ts": payload.get("ts")}})
                continue

            # All action messages require a valid auth token
            if msg_type in _ACTION_TYPES:
                user_id = verify_token(payload.get("authToken", ""))
                if not user_id:
                    await _send(ws, {"type": "error", "payload": {"code": "UNAUTHORIZED", "message": "Invalid or expired session"}})
                    continue
                await _dispatch_action(ws, msg_type, payload, user_id)
            else:
                await _send(ws, {"type": "error", "payload": {"code": "UNKNOWN_TYPE", "message": f"Unknown type: {msg_type}"}})

    except WebSocketDisconnect:
        _disconnect(ws)


# ── Action dispatcher ─────────────────────────────────────────────────────────

_ACTION_TYPES = {
    "dispatch_task",
    "dispatch_delivery",
    "call_robot",
    "open_compartment",
    "confirm_load",
    "confirm_receipt",
    "abort_task",
    "return_to_base",
    "trigger_estop",
}


async def _dispatch_action(ws: WebSocket, msg_type: str, payload: dict, user_id: str):
    from db.database import SessionLocal
    async with SessionLocal() as db:
        if msg_type == "dispatch_task":
            await _dispatch_task(ws, payload, user_id, db)
        elif msg_type == "dispatch_delivery":
            await _dispatch_delivery(ws, payload, user_id, db)
        elif msg_type == "call_robot":
            await _call_robot(ws, payload, user_id, db)
        elif msg_type == "open_compartment":
            await _open_compartment(ws, payload, user_id, db)
        elif msg_type == "confirm_load":
            await _confirm_load(ws, payload, user_id, db)
        elif msg_type == "confirm_receipt":
            await _confirm_receipt(ws, payload, user_id, db)
        elif msg_type == "abort_task":
            await _abort_task(ws, payload, user_id, db)
        elif msg_type == "return_to_base":
            await _return_to_base(ws, payload, user_id, db)
        elif msg_type == "trigger_estop":
            await _trigger_estop(ws, payload, user_id, db)


# ── Action handlers ───────────────────────────────────────────────────────────

async def _dispatch_task(ws, payload, user_id, db):
    from api.services.building_service import get_room
    from api.services.mission_service import dispatch_task

    room_id = payload.get("destinationRoom")
    room = get_room(room_id)
    if not room:
        await _send(ws, {"type": "error", "payload": {"code": "ROOM_NOT_FOUND", "message": f"Room '{room_id}' not found"}})
        return

    try:
        task = await dispatch_task(
            db,
            room=room,
            payload_type=payload.get("payloadType", "other"),
            payload_notes=payload.get("payloadNotes", ""),
            priority=payload.get("priority", "normal"),
            actor=user_id,
        )
    except ValueError as e:
        await _send(ws, {"type": "error", "payload": {"code": "ROBOT_BUSY", "message": str(e)}})
        return
    except RuntimeError as e:
        await _send(ws, {"type": "error", "payload": {"code": "NAV_FAILED", "message": str(e)}})
        return

    from api.services.task_service import task_to_dict
    await broadcast({"type": "task_update", "payload": task_to_dict(task)})


async def _dispatch_delivery(ws, payload, user_id, db):
    from api.services.building_service import get_room
    from api.services.mission_service import dispatch_delivery
    from api.services.task_service import task_to_dict

    pickup_id = payload.get("pickupRoom")
    dest_id = payload.get("destinationRoom")

    pickup_room = get_room(pickup_id)
    if not pickup_room:
        await _send(ws, {"type": "error", "payload": {"code": "ROOM_NOT_FOUND", "message": f"Pickup room '{pickup_id}' not found"}})
        return

    dest_room = get_room(dest_id)
    if not dest_room:
        await _send(ws, {"type": "error", "payload": {"code": "ROOM_NOT_FOUND", "message": f"Destination room '{dest_id}' not found"}})
        return

    try:
        task = await dispatch_delivery(
            db,
            pickup_room=pickup_room,
            destination_room=dest_room,
            payload_type=payload.get("payloadType", "other"),
            payload_notes=payload.get("payloadNotes", ""),
            priority=payload.get("priority", "normal"),
            actor=user_id,
        )
    except ValueError as e:
        await _send(ws, {"type": "error", "payload": {"code": "ROBOT_BUSY", "message": str(e)}})
        return
    except RuntimeError as e:
        await _send(ws, {"type": "error", "payload": {"code": "NAV_FAILED", "message": str(e)}})
        return

    await broadcast({"type": "task_update", "payload": task_to_dict(task)})


async def _call_robot(ws, payload, user_id, db):
    from ros_adapter.actions import navigate_to
    from api.services.auth_service import log_audit
    from api.services.building_service import get_room

    room_id = payload.get("room")
    room = get_room(room_id)
    if not room:
        await _send(ws, {"type": "error", "payload": {"code": "ROOM_NOT_FOUND", "message": f"Room '{room_id}' not found in annotations"}})
        return
    await log_audit(db, "robot_called", user_id=user_id, details={"room": room_id, "nav_x": room["x"], "nav_y": room["y"]})
    asyncio.create_task(navigate_to(room["x"], room["y"], room["theta"]))
    await broadcast({"type": "robot_state", "payload": {**robot_state_cache.robot_state, "status": "en_route"}})


async def _open_compartment(ws, payload, user_id, db):
    from ros_adapter.actions import unlock_compartment
    from api.services.auth_service import log_audit
    from services.mission_sm import mission, MissionPhase, InvalidTransitionError

    task_id = payload.get("taskId")
    success = await unlock_compartment()
    await log_audit(db, "compartment_opened", user_id=user_id, task_id=task_id, details={"success": success})
    await broadcast({"type": "compartment_status", "payload": {"locked": not success}})

    # Advance the SM so the UI transitions (e.g. at_destination → awaiting_receipt)
    if success:
        if mission.phase == MissionPhase.AT_DESTINATION:
            trigger = "cabinet_opened_dest"
        elif mission.phase == MissionPhase.AT_PICKUP:
            trigger = "cabinet_opened_pickup"
        else:
            trigger = None

        if trigger and mission.can_transition(trigger):
            try:
                mission.transition(trigger, actor=user_id, task_id=task_id)
            except InvalidTransitionError as e:
                logger.warning(f"_open_compartment SM transition skipped: {e}")


async def _confirm_load(ws, payload, user_id, db):
    from api.services.mission_service import confirm_load
    from api.services.task_service import task_to_dict
    from api.services.auth_service import log_audit

    task_id = payload.get("taskId")
    await log_audit(db, "load_confirmed", user_id=user_id, task_id=task_id)
    try:
        task = await confirm_load(db, task_id=task_id, actor=user_id)
    except ValueError as e:
        await _send(ws, {"type": "error", "payload": {"code": "TASK_NOT_FOUND", "message": str(e)}})
        return
    except RuntimeError as e:
        await _send(ws, {"type": "error", "payload": {"code": "NAV_FAILED", "message": str(e)}})
        return

    await broadcast({"type": "task_update", "payload": task_to_dict(task)})


async def _confirm_receipt(ws, payload, user_id, db):
    from api.services.mission_service import confirm_receipt
    from api.services.task_service import task_to_dict
    from api.services.auth_service import log_audit

    task_id = payload.get("taskId")
    if not task_id:
        await _send(ws, {"type": "error", "payload": {"code": "BAD_REQUEST", "message": "taskId required"}})
        return
    try:
        task = await confirm_receipt(db, task_id=task_id, actor=user_id)
    except ValueError as e:
        await _send(ws, {"type": "error", "payload": {"code": "TASK_NOT_FOUND", "message": str(e)}})
        return
    await log_audit(db, "receipt_confirmed", user_id=user_id, task_id=task_id)
    await broadcast({"type": "task_update", "payload": task_to_dict(task)})


async def _abort_task(ws, payload, user_id, db):
    from api.services.mission_service import abort_task
    from api.services.task_service import task_to_dict
    from api.services.auth_service import log_audit

    task_id = payload.get("taskId")
    if not task_id:
        await _send(ws, {"type": "error", "payload": {"code": "BAD_REQUEST", "message": "taskId required"}})
        return
    try:
        task = await abort_task(db, task_id=task_id, actor=user_id)
    except ValueError as e:
        await _send(ws, {"type": "error", "payload": {"code": "TASK_NOT_FOUND", "message": str(e)}})
        return
    await log_audit(db, "task_aborted", user_id=user_id, task_id=task_id)
    await broadcast({"type": "task_update", "payload": task_to_dict(task)})


async def _return_to_base(ws, payload, user_id, db):
    from ros_adapter.actions import navigate_to
    from api.services.auth_service import log_audit
    from api.services.building_service import get_room
    from services.mission_sm import mission

    dock = get_room("charging_dock")
    # SM transition first so _nav_phase trackers are reset before nav feedback arrives
    if mission.can_transition("return_to_dock"):
        mission.transition("return_to_dock", actor=f"user:{user_id}")
    if dock:
        asyncio.create_task(navigate_to(dock["x"], dock["y"], dock["theta"]))
    await log_audit(db, "return_to_base", user_id=user_id,
                    details={"nav_x": dock["x"], "nav_y": dock["y"]} if dock else {"error": "charging_dock not found"})
    await broadcast({"type": "robot_state", "payload": {**robot_state_cache.robot_state, "status": "returning"}})


async def _trigger_estop(ws, payload, user_id, db):
    from ros_adapter.actions import trigger_estop
    from api.services.auth_service import log_audit

    await log_audit(db, "estop_triggered", user_id=user_id)
    await trigger_estop()
    await broadcast({"type": "estop", "payload": {"active": True}})


# ── Helpers ───────────────────────────────────────────────────────────────────

def _task_to_dict(task) -> dict:
    return {
        "id": task.id,
        "payloadType": task.payload_type,
        "payloadNotes": task.payload_notes,
        "destination": {
            "floor": task.destination_floor,
            "room": task.destination_room,
            "label": task.destination_label,
            "mapX": task.destination_map_x,
            "mapY": task.destination_map_y,
        },
        "priority": task.priority,
        "status": task.status,
        "dispatchedBy": task.dispatched_by,
        "dispatchedAt": task.dispatched_at.isoformat() if task.dispatched_at else None,
        "completedAt": task.completed_at.isoformat() if task.completed_at else None,
        "receivedBy": task.received_by,
        "path": task.path or [],
    }
