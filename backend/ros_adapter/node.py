from __future__ import annotations
"""rclpy thread entry point.

The ONLY place rclpy.init() is called. Starts the node, registers publisher +
subscribers, then spins forever. Graceful fallback if rclpy isn't importable
so the backend can run on a dev laptop without ROS2.
"""
import asyncio
import logging
import threading
from typing import Optional

logger = logging.getLogger(__name__)

ROS_AVAILABLE = False
try:
    import rclpy as _probe  # noqa: F401
    ROS_AVAILABLE = True
except ImportError:
    logger.warning("rclpy not found — running without ROS (cmd_vel publishes will no-op)")

_node = None
_loop: Optional[asyncio.AbstractEventLoop] = None


def get_node():
    return _node


def get_loop():
    return _loop


def start(loop: asyncio.AbstractEventLoop) -> None:
    global _loop
    _loop = loop
    if not ROS_AVAILABLE:
        return
    t = threading.Thread(target=_ros_thread, args=(loop,), daemon=True, name="ros-adapter")
    t.start()
    logger.info("ROS adapter thread started")


def _ros_thread(loop: asyncio.AbstractEventLoop) -> None:
    global _node
    try:
        import rclpy
        from rclpy.node import Node
        from backend.ros_adapter.telemetry import register_subscribers

        if not rclpy.ok():
            rclpy.init()

        _node = Node("mobile_ws_bridge")
        logger.info("ROS node 'mobile_ws_bridge' created")
        register_subscribers(_node, loop)

        logger.info("ROS adapter spinning...")
        try:
            rclpy.spin(_node)
        except Exception as e:
            logger.warning("ROS spin error: %s", e)
        finally:
            try:
                _node.destroy_node()
            except Exception:
                pass
    except Exception as e:
        logger.error("ROS adapter thread failed: %s — robot will stay offline", e)
