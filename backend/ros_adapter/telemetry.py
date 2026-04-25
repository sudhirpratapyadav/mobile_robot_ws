from __future__ import annotations
"""Telemetry subscribers — translate ROS messages to RobotEvents on the event bus.

All callbacks run on the rclpy thread; they enqueue via put_threadsafe().
No FastAPI imports. No business logic.
"""
import asyncio
import logging

from backend.bridge.event_bus import RobotEvent, put_threadsafe

logger = logging.getLogger(__name__)


def register_subscribers(node, loop: asyncio.AbstractEventLoop) -> None:
    """Subscribe to standard ROS topics. Best-effort — missing message packages are logged and skipped."""
    try:
        from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy, HistoryPolicy
    except ImportError:
        logger.warning("rclpy.qos not importable — telemetry disabled")
        return

    # Pose (AMCL is TRANSIENT_LOCAL; odom is VOLATILE. Subscribe to odom by default.)
    try:
        from nav_msgs.msg import Odometry

        def on_odom(msg: Odometry):
            p = msg.pose.pose.position
            o = msg.pose.pose.orientation
            put_threadsafe(loop, RobotEvent(
                type="pose",
                data={"x": p.x, "y": p.y, "qz": o.z, "qw": o.w},
            ))
        node.create_subscription(Odometry, "/odom", on_odom, 10)
        logger.info("subscribed: /odom")
    except Exception as e:
        logger.info("skipping /odom subscription: %s", e)

    # Battery
    try:
        from sensor_msgs.msg import BatteryState

        def on_battery(msg: BatteryState):
            put_threadsafe(loop, RobotEvent(
                type="battery",
                data={
                    "percentage": float(msg.percentage) if msg.percentage == msg.percentage else None,
                    "voltage": float(msg.voltage) if msg.voltage == msg.voltage else None,
                    "charging": bool(getattr(msg, "power_supply_status", 0) == 1),
                },
            ))
        node.create_subscription(BatteryState, "/battery_state", on_battery, 10)
        logger.info("subscribed: /battery_state")
    except Exception as e:
        logger.info("skipping /battery_state subscription: %s", e)
