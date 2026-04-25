"""
FastAPI application factory.

Registers all routers. Starts the Event Bus consumer on startup.
No ROS imports here — ROS adapter is started from main.py before uvicorn.
"""
import asyncio
import logging
import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from api.routers import auth, tasks, building, nav, compartment, webrtc
from api.ws import router as ws_router

logger = logging.getLogger(__name__)

app = FastAPI(title="Husky Robot Edge Server", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(ws_router)
app.include_router(auth.router)
app.include_router(nav.router)
app.include_router(compartment.router)
app.include_router(tasks.router)
app.include_router(building.router)
app.include_router(webrtc.router)


@app.on_event("startup")
async def startup():
    from db.database import init_db, SessionLocal
    from db.seed import seed_users
    from api.bus_consumer import run as bus_consumer_run

    logger.info("Initialising database...")
    await init_db()
    async with SessionLocal() as db:
        await seed_users(db)
        await _restore_sm_state(db)

    logger.info("Starting Event Bus consumer...")
    asyncio.create_task(bus_consumer_run())

    logger.info("Robot Edge Server ready.")


async def _restore_sm_state(db):
    """
    Restore SM state from DB after a restart.
    If a task was in progress when the server crashed, the SM is reset to
    idle and the task is marked failed so the frontend and DB stay consistent.
    """
    from sqlalchemy import select
    from db.models import DbTask
    from services.mission_sm import mission, MissionPhase
    from datetime import datetime, timezone

    result = await db.execute(
        select(DbTask)
        .where(DbTask.status.in_(["pending", "in_progress"]))
        .order_by(DbTask.dispatched_at.desc())
        .limit(1)
    )
    task = result.scalar_one_or_none()
    if task is None:
        return

    # Server restarted mid-task — mark the task as failed and leave SM idle.
    # The robot has no active Nav2 goal so the safest state is idle.
    task.status = "failed"
    task.completed_at = datetime.now(timezone.utc).replace(tzinfo=None)
    await db.commit()
    logger.warning(
        f"Restart recovery: task {task.id} was in_progress — marked failed, SM stays idle"
    )


@app.get("/api/mission")
async def get_mission_state():
    """Current mission phase snapshot — useful for clients reconnecting mid-task."""
    from services.mission_sm import mission
    return mission.snapshot()


@app.post("/api/mission/clear-error")
async def clear_error():
    """Operator acknowledges error and returns robot to idle."""
    from services.mission_sm import mission, MissionPhase, InvalidTransitionError
    if mission.phase != MissionPhase.ERROR:
        return {"phase": mission.phase.value, "changed": False}
    try:
        mission.transition("error_cleared", actor="operator")
        return {"phase": mission.phase.value, "changed": True}
    except InvalidTransitionError as e:
        from fastapi import HTTPException
        raise HTTPException(status_code=409, detail=str(e))


@app.post("/api/mission/return-to-dock")
async def return_to_dock():
    """Manually send robot back to dock."""
    from services.mission_sm import mission, InvalidTransitionError
    from ros_adapter.actions import navigate_to
    from api.services.building_service import get_dock_location

    if not mission.can_transition("return_to_dock"):
        from fastapi import HTTPException
        raise HTTPException(
            status_code=409,
            detail=f"Cannot return to dock from phase '{mission.phase.value}'"
        )
    dock = get_dock_location()
    try:
        mission.transition("return_to_dock", actor="operator")
    except InvalidTransitionError as e:
        from fastapi import HTTPException
        raise HTTPException(status_code=409, detail=str(e))
    if dock:
        await navigate_to(dock["x"], dock["y"], dock["theta"])
    return {"phase": mission.phase.value}


@app.post("/api/mission/stop")
async def stop_robot():
    """Stop the robot immediately: cancel nav, abort active task, SM → idle."""
    from services.mission_sm import mission, MissionPhase, InvalidTransitionError
    from ros_adapter.actions import cancel_navigation

    STOPPABLE = {
        MissionPhase.NAVIGATING_TO_PICKUP, MissionPhase.NAVIGATING,
        MissionPhase.AT_PICKUP, MissionPhase.AWAITING_LOAD,
        MissionPhase.AT_DESTINATION, MissionPhase.AWAITING_RECEIPT,
        MissionPhase.RETURNING, MissionPhase.COMPLETING,
    }
    if mission.phase not in STOPPABLE:
        return {"phase": mission.phase.value, "changed": False}

    await cancel_navigation()

    task_id = mission.task_id
    if task_id:
        from db.database import SessionLocal
        from api.services.task_service import update_task_status, task_to_dict
        from api.ws import broadcast
        async with SessionLocal() as db:
            task = await update_task_status(db, task_id, "aborted")
            if task:
                await broadcast({"type": "task_update", "payload": task_to_dict(task)})

    try:
        mission.transition("abort_task", actor="operator")
    except InvalidTransitionError as e:
        from fastapi import HTTPException
        raise HTTPException(status_code=409, detail=str(e))

    return {"phase": mission.phase.value, "changed": True}


@app.get("/health")
async def health():
    from ros_adapter.node import ROS_AVAILABLE
    return {"status": "ok", "ros": ROS_AVAILABLE}


# Serve webapp static files
WEBAPP_DIST = os.environ.get("WEBAPP_DIST", "../webapp/dist")
if os.path.isdir(WEBAPP_DIST):
    # Static assets (JS/CSS/images)
    app.mount("/assets", StaticFiles(directory=os.path.join(WEBAPP_DIST, "assets")), name="assets")

    # SPA catch-all: serve real files from dist root first (manifest, icons, etc.),
    # then fall back to index.html for client-side routes.
    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        candidate = os.path.join(WEBAPP_DIST, full_path)
        if full_path and os.path.isfile(candidate):
            return FileResponse(candidate)
        return FileResponse(
            os.path.join(WEBAPP_DIST, "index.html"),
            headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
        )

    logger.info(f"Serving webapp from {WEBAPP_DIST}")
