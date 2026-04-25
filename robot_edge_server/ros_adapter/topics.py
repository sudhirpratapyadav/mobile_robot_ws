"""
ROS topic subscribers.

All callbacks put events onto the Event Bus using asyncio.run_coroutine_threadsafe.
No FastAPI imports. No business logic — just translate and forward.
"""
import asyncio
import logging

import numpy as np

from bridge.event_bus import event_queue, RobotEvent
from ros_adapter.camera import camera_buffer
from ros_adapter.transforms import (
    pose_msg_to_dict,
    battery_msg_to_dict,
    path_msg_to_list,
    bt_log_to_state,
)

logger = logging.getLogger(__name__)

# Current BT state — tracked here so feedback can include it
_bt_state: str = "Idle"


def get_bt_state() -> str:
    return _bt_state


def _put(loop: asyncio.AbstractEventLoop, event: RobotEvent):
    """Thread-safe put onto the asyncio queue from the rclpy thread."""
    asyncio.run_coroutine_threadsafe(event_queue.put(event), loop)


def register_subscribers(node, loop: asyncio.AbstractEventLoop):
    """
    Subscribe to all standard ROS topics.
    Called from ros_adapter/node.py after the node is created.
    """
    from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy, HistoryPolicy
    from geometry_msgs.msg import PoseWithCovarianceStamped
    from nav_msgs.msg import Path
    from sensor_msgs.msg import BatteryState
    from std_msgs.msg import Bool
    from nav2_msgs.msg import BehaviorTreeLog

    # AMCL publishes with TRANSIENT_LOCAL — match it so we get the last pose immediately
    amcl_qos = QoSProfile(
        reliability=ReliabilityPolicy.RELIABLE,
        durability=DurabilityPolicy.TRANSIENT_LOCAL,
        history=HistoryPolicy.KEEP_LAST,
        depth=1,
    )

    def on_pose(msg: PoseWithCovarianceStamped):
        _put(loop, RobotEvent(type="pose", data=pose_msg_to_dict(msg)))

    def on_battery(msg: BatteryState):
        _put(loop, RobotEvent(type="battery", data=battery_msg_to_dict(msg)))

    def on_path(msg: Path):
        pts = path_msg_to_list(msg)
        logger.info("on_path: %d points", len(pts))
        _put(loop, RobotEvent(type="path", data={"points": pts}))

    def on_estop(msg: Bool):
        _put(loop, RobotEvent(type="estop", data={"active": msg.data}))

    def on_compartment_status(msg: Bool):
        # True = unlocked (open), False = locked (closed)
        _put(loop, RobotEvent(type="compartment", data={"locked": not msg.data}))

    def on_bt_log(msg: BehaviorTreeLog):
        global _bt_state
        state = bt_log_to_state(msg)
        if state:
            _bt_state = state
            _put(loop, RobotEvent(type="nav_status", data={"btState": state}))

    from sensor_msgs.msg import Image as RosImage
    from rclpy.qos import QoSProfile, ReliabilityPolicy, HistoryPolicy

    camera_qos = QoSProfile(
        reliability=ReliabilityPolicy.BEST_EFFORT,
        history=HistoryPolicy.KEEP_LAST,
        depth=1,
    )

    def on_camera(msg: RosImage):
        arr = np.frombuffer(msg.data, dtype=np.uint8).reshape(msg.height, msg.width, -1)
        if msg.encoding == 'bgr8':
            arr = arr[:, :, ::-1].copy()
        elif msg.encoding == 'rgb8':
            pass
        else:
            return
        camera_buffer.update(arr)

    node.create_subscription(PoseWithCovarianceStamped, "/amcl_pose",          on_pose,              amcl_qos)
    node.create_subscription(Path,                       "/plan",               on_path,              10)
    node.create_subscription(BatteryState,               "/battery_state",      on_battery,           10)
    node.create_subscription(Bool,                       "/estop",              on_estop,             10)
    node.create_subscription(Bool,                       "/compartment/status", on_compartment_status, 10)
    node.create_subscription(BehaviorTreeLog,            "/behavior_tree_log",  on_bt_log,            10)
    node.create_subscription(RosImage,                   "/camera/image_raw",   on_camera,            camera_qos)

    logger.info("ROS subscribers registered: /amcl_pose /plan /battery_state /estop /compartment/status /behavior_tree_log /camera/image_raw")
