from __future__ import annotations
"""Twist publisher for /cmd_vel.

rclpy publishers are thread-safe, so we create the publisher on the rclpy node
and call publish() directly from the asyncio thread. No run_coroutine_threadsafe
needed for this direction.

Safety: all values clamped against settings.max_linear / max_angular.
"""
import logging
import time

from backend.settings import settings
from backend.ros_adapter.node import get_node, ROS_AVAILABLE

logger = logging.getLogger(__name__)

_pub = None
# Monotonic timestamp of last command received. Read by the deadman task.
last_cmd_ts: float = 0.0
last_lin: float = 0.0
last_ang: float = 0.0


def init_publisher() -> None:
    """Create the /cmd_vel publisher on the ROS node. Idempotent."""
    global _pub
    if not ROS_AVAILABLE or _pub is not None:
        return
    node = get_node()
    if node is None:
        # Node may not exist yet if rclpy thread is still spinning up; retry lazily on first publish.
        return
    try:
        from geometry_msgs.msg import Twist
        _pub = node.create_publisher(Twist, settings.cmd_vel_topic, 10)
        logger.info("cmd_vel publisher created on %s", settings.cmd_vel_topic)
    except Exception as e:
        logger.error("cmd_vel publisher init failed: %s", e)


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def publish(linear_x: float, angular_z: float, refresh_deadman: bool = True) -> None:
    """Publish a clamped Twist. Updates deadman timestamp when refresh_deadman is True."""
    global last_cmd_ts, last_lin, last_ang, _pub
    lx = _clamp(linear_x, -settings.max_linear, settings.max_linear)
    az = _clamp(angular_z, -settings.max_angular, settings.max_angular)
    last_lin = lx
    last_ang = az

    if refresh_deadman:
        last_cmd_ts = time.monotonic()

    if not ROS_AVAILABLE:
        return
    if _pub is None:
        init_publisher()
    if _pub is None:
        return

    try:
        from geometry_msgs.msg import Twist
        msg = Twist()
        msg.linear.x = lx
        msg.angular.z = az
        _pub.publish(msg)
    except Exception as e:
        logger.warning("cmd_vel publish failed: %s", e)


def publish_stop() -> None:
    """Zero Twist used by the deadman. Does NOT refresh deadman timestamp."""
    publish(0.0, 0.0, refresh_deadman=False)
