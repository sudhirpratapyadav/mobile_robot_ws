from __future__ import annotations
"""Entrypoint.

Startup sequence (copied pattern from robot_edge_server/main.py):
  1. Install uvloop
  2. Create the asyncio loop
  3. Start ROS adapter in a daemon thread (gets the loop so callbacks can hop onto it)
  4. Run uvicorn.Server on that same loop
"""
import asyncio
import logging

import uvicorn

try:
    import uvloop
    asyncio.set_event_loop_policy(uvloop.EventLoopPolicy())
    _HAS_UVLOOP = True
except ImportError:
    _HAS_UVLOOP = False

from backend.settings import settings

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(name)s %(levelname)s %(message)s",
)
logger = logging.getLogger(__name__)


async def _serve():
    config = uvicorn.Config(
        "backend.app:app",
        host=settings.host,
        port=settings.port,
        loop="uvloop" if _HAS_UVLOOP else "asyncio",
        http="httptools",
        ws="websockets",
        log_level="info",
    )
    server = uvicorn.Server(config)
    await server.serve()


def main():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    # Python 3.8: asyncio.Queue() at module-level needs the event loop set.
    # Pre-import modules that create top-level Queues on this (main) thread
    # so the rclpy thread doesn't trigger them later.
    from backend.bridge import event_bus  # noqa: F401
    from backend.video import pipeline  # noqa: F401

    from backend.ros_adapter.node import start as start_ros
    start_ros(loop)

    logger.info(
        "Starting mobile_ws backend on %s:%d (uvloop=%s)",
        settings.host, settings.port, _HAS_UVLOOP,
    )
    loop.run_until_complete(_serve())


if __name__ == "__main__":
    main()
