"""
Robot Edge Server — entry point.

Startup sequence:
  1. Create the asyncio event loop
  2. Start ROS adapter (daemon thread) — passes loop so callbacks can put events on it
  3. Run FastAPI via uvicorn.Server on that same loop (guaranteed same loop)

The ROS adapter and FastAPI share nothing except the Event Bus queue.
Using uvicorn.Server directly (instead of uvicorn.run) ensures the FastAPI
app and the ROS thread share the same asyncio event loop.
"""
import asyncio
import logging
import os

import uvicorn

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(name)s %(levelname)s %(message)s",
)
logger = logging.getLogger(__name__)


async def _serve(host: str, port: int):
    config = uvicorn.Config("api.app:app", host=host, port=port, log_level="info")
    server = uvicorn.Server(config)
    await server.serve()


def main():
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "8765"))

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    # Start ROS adapter — passes this loop so run_coroutine_threadsafe targets the right loop
    from ros_adapter.node import start as start_ros
    start_ros(loop)

    logger.info(f"Starting Robot Edge Server on {host}:{port}")
    loop.run_until_complete(_serve(host, port))


if __name__ == "__main__":
    main()
