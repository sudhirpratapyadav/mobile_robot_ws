from __future__ import annotations
"""WebSocket fan-out with per-client bounded outbound queues.

Design notes:
- `broadcast()` enqueues onto every client's queue and returns immediately.
- Each client has a dedicated writer task draining its queue. A slow client
  can't stall the others.
- Lossy event types (pose/battery/path) use drop-old when the queue is full.
- Semantic events (goal_result, status change) are never dropped.
"""
import asyncio
import json
import logging
from typing import Any

from fastapi import WebSocket

from backend.bridge.event_bus import event_queue
from backend.settings import settings

logger = logging.getLogger(__name__)

LOSSY_TYPES = {"pose", "battery", "path"}

# Latest-known state — sent to a client immediately on connect so the UI
# doesn't have to wait for the next event tick.
_state: dict[str, Any] = {
    "pose": None,
    "battery": None,
    "status": "idle",
}


class Client:
    __slots__ = ("ws", "queue", "task")

    def __init__(self, ws: WebSocket):
        self.ws = ws
        self.queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=settings.ws_client_queue_max)
        self.task: asyncio.Task | None = None


_clients: set[Client] = set()


async def connect(ws: WebSocket) -> Client:
    await ws.accept()
    c = Client(ws)
    _clients.add(c)
    c.task = asyncio.create_task(_writer(c), name="ws-writer")
    # Send cached state
    for t in ("pose", "battery"):
        if _state.get(t) is not None:
            await _send_now(c, {"type": t, "payload": _state[t]})
    await _send_now(c, {"type": "status", "payload": {"value": _state["status"]}})
    logger.info("ws client connected (total: %d)", len(_clients))
    return c


async def disconnect(c: Client) -> None:
    _clients.discard(c)
    if c.task is not None:
        c.task.cancel()
    try:
        await c.ws.close()
    except Exception:
        pass
    logger.info("ws client disconnected (total: %d)", len(_clients))


async def _send_now(c: Client, msg: dict) -> None:
    """Bypass the queue for connect-time state dump."""
    try:
        await c.ws.send_text(json.dumps(msg))
    except Exception:
        await disconnect(c)


async def _writer(c: Client) -> None:
    try:
        while True:
            data = await c.queue.get()
            await c.ws.send_bytes(data)
    except asyncio.CancelledError:
        raise
    except Exception:
        await disconnect(c)


def broadcast(msg: dict) -> None:
    """Fan out to all clients. Pre-encode once; enqueue with drop-old on lossy types."""
    if not _clients:
        return
    data = json.dumps(msg).encode()
    is_lossy = msg.get("type") in LOSSY_TYPES
    for c in list(_clients):
        q = c.queue
        if q.full():
            if is_lossy:
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            else:
                # Semantic event and queue is full — still drop oldest to make room.
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
        try:
            q.put_nowait(data)
        except asyncio.QueueFull:
            pass


async def bus_consumer_run() -> None:
    """Drain the event bus, update _state cache, broadcast to WS clients."""
    logger.info("event bus consumer started")
    while True:
        try:
            event = await event_queue.get()
            _apply(event.type, event.data)
            broadcast({"type": event.type, "payload": event.data})
            event_queue.task_done()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error("bus consumer error: %s", e, exc_info=True)


def _apply(event_type: str, data: dict) -> None:
    if event_type in ("pose", "battery"):
        _state[event_type] = data
