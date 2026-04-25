"""
ROS action clients and publishers.

Handles Nav2 NavigateToPose action + compartment publisher.
Puts nav_status events onto the Event Bus as feedback arrives.

No FastAPI imports. Called from the asyncio event loop via run_in_executor
so the async API layer can await these without blocking.
"""
import asyncio
import logging
import math

from bridge.event_bus import event_queue, RobotEvent
from ros_adapter.transforms import nav_feedback_to_dict
from ros_adapter.topics import get_bt_state

logger = logging.getLogger(__name__)

_node = None
_action_client = None
_compartment_pub = None
_estop_pub = None
_current_handle = None
_active_task_id: str | None = None
_main_loop: asyncio.AbstractEventLoop | None = None


def init_clients(node, loop: asyncio.AbstractEventLoop):
    """Called from ros_adapter/node.py after node creation."""
    global _node, _action_client, _compartment_pub, _estop_pub, _main_loop
    _node = node
    _main_loop = loop
    try:
        from rclpy.action import ActionClient
        from nav2_msgs.action import NavigateToPose
        from std_msgs.msg import Bool
        _action_client = ActionClient(node, NavigateToPose, "navigate_to_pose")
        _compartment_pub = node.create_publisher(Bool, "/compartment/unlock", 1)
        _estop_pub = node.create_publisher(Bool, "/estop", 1)
        logger.info("Nav2 action client and compartment publisher ready")
    except Exception as e:
        logger.error(f"Failed to init ROS action clients: {e}")


def _put(event: RobotEvent):
    if _main_loop:
        asyncio.run_coroutine_threadsafe(event_queue.put(event), _main_loop)


def _on_feedback(feedback_msg):
    """Called from rclpy thread on NavigateToPose feedback."""
    data = nav_feedback_to_dict(feedback_msg, get_bt_state())
    _put(RobotEvent(type="nav_status", data=data))


def _on_goal_result(future):
    """Called when Nav2 goal completes, fails, or is cancelled."""
    global _current_handle, _active_task_id
    tid = _active_task_id
    _active_task_id = None
    _current_handle = None
    succeeded  = False
    cancelled  = False
    try:
        result = future.result()
        logger.info(f"Nav2 goal finished: status={result.status}")
        succeeded = (result.status == 4)  # GoalStatus.STATUS_SUCCEEDED
        cancelled = (result.status == 5)  # GoalStatus.STATUS_CANCELED
    except Exception as e:
        logger.warning(f"Nav2 goal result error: {e}")
    _put(RobotEvent(type="nav_status", data={
        "active": False,
        "distanceRemaining": 0.0,
        "etaSec": None,
        "btState": "Idle",
    }))
    if tid:
        _put(RobotEvent(type="goal_result", data={"task_id": tid, "succeeded": succeeded, "cancelled": cancelled}))


async def navigate_to(x: float, y: float, theta: float = 0.0, task_id: str | None = None) -> bool:
    """Send a NavigateToPose goal. Returns True if accepted."""
    global _current_handle, _active_task_id
    if _node is None or _action_client is None:
        logger.error("Nav2 action client not initialised")
        return False
    try:
        from nav2_msgs.action import NavigateToPose
        from geometry_msgs.msg import PoseStamped

        if not _action_client.wait_for_server(timeout_sec=3.0):
            logger.error("NavigateToPose action server not available")
            return False

        goal = NavigateToPose.Goal()
        pose = PoseStamped()
        pose.header.frame_id = "map"
        pose.pose.position.x = x
        pose.pose.position.y = y
        pose.pose.orientation.z = math.sin(theta / 2)
        pose.pose.orientation.w = math.cos(theta / 2)
        goal.pose = pose

        loop = asyncio.get_event_loop()

        # Bridge rclpy Future → asyncio Future to avoid competing with the rclpy
        # executor thread (send_goal calls spin_until_future_complete internally,
        # which races with the already-running executor and can return the wrong
        # future result — a GetResult_Response instead of the ClientGoalHandle).
        accepted_fut: asyncio.Future = loop.create_future()

        def _goal_response_cb(goal_future):
            try:
                hdl = goal_future.result()
            except Exception as exc:
                loop.call_soon_threadsafe(accepted_fut.set_exception, exc)
            else:
                loop.call_soon_threadsafe(accepted_fut.set_result, hdl)

        _action_client.send_goal_async(
            goal, feedback_callback=_on_feedback
        ).add_done_callback(_goal_response_cb)

        handle = await accepted_fut

        if handle is None or not handle.accepted:
            logger.warning("Nav2 goal rejected")
            return False

        _current_handle = handle
        _active_task_id = task_id
        handle.get_result_async().add_done_callback(_on_goal_result)

        _put(RobotEvent(type="nav_status", data={
            "active": True,
            "btState": "Planning",
            "recoveries": 0,
            "distanceRemaining": None,
            "etaSec": None,
        }))
        logger.info(f"Nav2 goal accepted: ({x:.3f}, {y:.3f}, θ={theta:.3f})")
        return True

    except Exception as e:
        logger.error(f"navigate_to error: {e}")
        return False


async def cancel_navigation() -> bool:
    """Cancel the active navigation goal."""
    global _current_handle
    if _action_client is None:
        return False
    try:
        loop = asyncio.get_event_loop()
        handle = _current_handle
        _current_handle = None

        cancel_fut: asyncio.Future = loop.create_future()

        def _do_cancel():
            try:
                if handle is not None:
                    f = handle.cancel_goal_async()
                else:
                    f = _action_client.cancel_goal_async()
                f.add_done_callback(
                    lambda _: loop.call_soon_threadsafe(cancel_fut.set_result, True)
                )
            except Exception as exc:
                loop.call_soon_threadsafe(cancel_fut.set_exception, exc)

        loop.run_in_executor(None, _do_cancel)
        await cancel_fut

        _put(RobotEvent(type="nav_status", data={"active": False, "btState": "Idle"}))
        # Clear path in webapp immediately via event bus (avoids race with on_path subscriber)
        _put(RobotEvent(type="path", data={"points": []}))

        logger.info("Nav2 goal cancelled")
        return True
    except Exception as e:
        logger.error(f"cancel_navigation error: {e}")
        return False


async def unlock_compartment() -> bool:
    """Publish True to /compartment/unlock."""
    if _compartment_pub is None:
        logger.error("Compartment publisher not initialised")
        return False
    try:
        from std_msgs.msg import Bool
        msg = Bool()
        msg.data = True
        _compartment_pub.publish(msg)
        # Do NOT emit a compartment event here — /compartment/status feedback
        # from the sim node (or real hardware) will update state via topics.py
        logger.info("Compartment unlock command published — awaiting /compartment/status feedback")
        return True
    except Exception as e:
        logger.error(f"unlock_compartment error: {e}")
        return False


async def trigger_estop() -> bool:
    """Publish estop signal to /estop."""
    if _estop_pub is None:
        logger.error("E-stop publisher not initialised")
        return False
    try:
        from std_msgs.msg import Bool
        msg = Bool()
        msg.data = True
        _estop_pub.publish(msg)
        logger.info("E-stop published")
        return True
    except Exception as e:
        logger.error(f"trigger_estop error: {e}")
        return False
