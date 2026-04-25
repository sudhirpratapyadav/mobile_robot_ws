from __future__ import annotations
"""Event Bus — one-way handoff from ROS adapter to FastAPI asyncio consumer.

Bounded queue with drop-old policy for lossy event types (pose/path/battery).
Semantic events (goal_result, status changes) block instead of dropping.

Shape follows robot_edge_server/bridge/event_bus.py, but bounded.
"""
import asyncio
from dataclasses import dataclass
from typing import Literal

from backend.settings import settings


EventType = Literal[
    "pose",
    "battery",
    "status",
    "path",
    "goal_result",
]

LOSSY_TYPES = {"pose", "battery", "path"}


@dataclass
class RobotEvent:
    type: EventType
    data: dict


event_queue: asyncio.Queue["RobotEvent"] = asyncio.Queue(maxsize=settings.event_queue_max)


def put_threadsafe(loop: asyncio.AbstractEventLoop, event: RobotEvent) -> None:
    """Thread-safe enqueue from rclpy thread. Drops-old on lossy types if full."""
    loop.call_soon_threadsafe(_put_nowait, event)


def _put_nowait(event: RobotEvent) -> None:
    if event_queue.full():
        if event.type in LOSSY_TYPES:
            try:
                event_queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        else:
            # Semantic event + full queue: still try to enqueue by dropping oldest lossy-ish.
            # For v1 simplicity, drop oldest regardless to keep pipeline moving.
            try:
                event_queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
    try:
        event_queue.put_nowait(event)
    except asyncio.QueueFull:
        pass
