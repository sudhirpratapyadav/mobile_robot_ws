"""
ROS message → clean Python dict translations.

No ROS types leak out of this file. All dicts use camelCase to match the
WebSocket protocol consumed by the webapp.
"""
import math


def pose_msg_to_dict(msg) -> dict:
    """geometry_msgs/PoseWithCovarianceStamped → pose dict."""
    q = msg.pose.pose.orientation
    siny = 2.0 * (q.w * q.z + q.x * q.y)
    cosy = 1.0 - 2.0 * (q.y * q.y + q.z * q.z)
    theta = math.atan2(siny, cosy)
    return {
        "x": round(msg.pose.pose.position.x, 3),
        "y": round(msg.pose.pose.position.y, 3),
        "theta": round(theta, 3),
    }


def battery_msg_to_dict(msg) -> dict:
    """sensor_msgs/BatteryState → battery dict."""
    pct = msg.percentage * 100.0 if msg.percentage <= 1.0 else msg.percentage
    minutes = int((pct / 100.0) * 240) if pct > 0 else 0
    return {
        "percentage": round(pct, 1),
        "voltage": round(msg.voltage, 2),
        "charging": msg.power_supply_status == 1,
        "estimatedMinutesRemaining": minutes,
    }


def path_msg_to_list(msg) -> list[dict]:
    """nav_msgs/Path → list of {x, y} waypoints."""
    return [
        {"x": round(p.pose.position.x, 3), "y": round(p.pose.position.y, 3)}
        for p in msg.poses
    ]


def nav_feedback_to_dict(feedback_msg, current_bt_state: str) -> dict:
    """NavigateToPose feedback → nav_status dict."""
    fb = feedback_msg.feedback
    raw_eta = fb.estimated_time_remaining.sec + fb.estimated_time_remaining.nanosec / 1e9
    eta_sec = round(raw_eta, 1) if raw_eta > 0 else None  # 0 means Nav2 hasn't computed it yet
    elapsed_sec = fb.navigation_time.sec + fb.navigation_time.nanosec / 1e9
    return {
        "active": True,
        "distanceRemaining": round(fb.distance_remaining, 2),
        "etaSec": eta_sec,
        "elapsedSec": round(elapsed_sec, 1),
        "recoveries": int(fb.number_of_recoveries),
        "btState": current_bt_state,
    }


def bt_log_to_state(msg) -> str | None:
    """BehaviorTreeLog → human-readable nav state string, or None if no RUNNING node."""
    state = None
    for event in msg.event_log:
        if event.current_status != "RUNNING":
            continue
        name = event.node_name
        if "FollowPath" in name or "follow_path" in name:
            # FollowPath RUNNING means the robot is actively moving — return immediately
            # so it takes priority over any ComputePath that may also be RUNNING
            # (Nav2 continuous replanning runs both nodes concurrently).
            return "Following Path"
        elif "ComputePath" in name or "Plan" in name:
            state = "Planning"
        elif "Recovery" in name or "Backup" in name or "Spin" in name:
            state = "Recovering"
        elif "Wait" in name:
            state = "Waiting"
    return state
