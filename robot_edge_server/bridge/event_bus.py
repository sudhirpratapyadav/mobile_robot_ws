"""
Event Bus — the ONLY shared boundary between the ROS Adaptation Layer and the API Layer.

ros_adapter puts events here (via asyncio.run_coroutine_threadsafe).
api/bus_consumer drains the queue and updates cached state + broadcasts to WebSocket clients.

Neither layer imports from the other — only this file is shared.
"""
import asyncio
from dataclasses import dataclass
from typing import Literal

EventType = Literal[
    "pose",
    "battery",
    "estop",
    "path",
    "nav_status",
    "compartment",
    "goal_result",
    "mission_phase",   # emitted by MissionStateMachine on every transition
]


@dataclass
class RobotEvent:
    type: EventType
    data: dict


# Singleton queue — ros_adapter puts, api consumes
event_queue: asyncio.Queue["RobotEvent"] = asyncio.Queue()
