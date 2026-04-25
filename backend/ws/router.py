from __future__ import annotations
"""WebSocket endpoint.

v1 is broadcast-only — we don't accept commands over WS. cmd_vel goes over
the WebRTC DataChannel. This keeps the WS handler trivial.
"""
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from backend.ws.manager import connect, disconnect

logger = logging.getLogger(__name__)
router = APIRouter()


@router.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    client = await connect(ws)
    try:
        while True:
            # We ignore inbound messages — but we need to await them to detect close.
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        await disconnect(client)
