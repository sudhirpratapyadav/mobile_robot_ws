from __future__ import annotations
"""FastAPI application factory.

Mounts signaling, telemetry WS, starts the event bus consumer and deadman task.
No DB, no auth — this is v1.
"""
import asyncio
import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.webrtc.signaling import router as webrtc_router
from backend.ws.router import router as ws_router

logger = logging.getLogger(__name__)

app = FastAPI(title="mobile_ws backend", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(webrtc_router)
app.include_router(ws_router)


@app.on_event("startup")
async def on_startup():
    from backend.ws.manager import bus_consumer_run
    from backend.webrtc.control import deadman_run
    from backend.ros_adapter.cmd_vel import init_publisher
    from backend.memwatch import janitor_loop

    init_publisher()
    asyncio.create_task(bus_consumer_run(), name="bus_consumer")
    asyncio.create_task(deadman_run(), name="deadman")
    asyncio.create_task(janitor_loop(), name="memwatch")
    logger.info("mobile_ws backend ready")


@app.on_event("shutdown")
async def on_shutdown():
    from backend.webrtc.peer import close_all
    from backend.video.track import V4L2Capture
    await close_all()
    V4L2Capture.reset()


@app.get("/health")
async def health():
    from backend.ros_adapter.node import ROS_AVAILABLE
    return {"status": "ok", "ros": ROS_AVAILABLE}


@app.get("/api/state")
async def diagnostics():
    """Operational snapshot."""
    from backend.webrtc.peer import _pcs
    from backend.ros_adapter.node import ROS_AVAILABLE
    from backend.ros_adapter import cmd_vel
    from backend.settings import settings
    from backend.video.track import V4L2Capture
    from backend import memwatch
    import os
    cap_inst = V4L2Capture._inst
    cap_stats = cap_inst.stats() if cap_inst is not None else {"open": False}
    return {
        "ros_available": ROS_AVAILABLE,
        "video": {
            "device": settings.video_device,
            "device_exists": os.path.exists(settings.video_device),
            "width": settings.video_width,
            "height": settings.video_height,
            "fps": settings.video_fps,
            "capture": cap_stats,
        },
        "peers": len(_pcs),
        "last_cmd_vel_age_s": (
            None if cmd_vel.last_cmd_ts == 0
            else (__import__('time').monotonic() - cmd_vel.last_cmd_ts)
        ),
        "last_cmd_lin": cmd_vel.last_lin,
        "last_cmd_ang": cmd_vel.last_ang,
        "mem": memwatch.snapshot(),
    }
