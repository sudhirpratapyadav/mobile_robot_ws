from __future__ import annotations
"""RTCPeerConnection lifecycle.

Owns the set of live peer connections, wires the video track and cmd_vel
DataChannel onto each one, and cleans up on disconnect.
"""
import asyncio
import logging

from aiortc import RTCPeerConnection

from backend.video.track import V4L2VideoTrack
from backend.settings import settings
from backend.webrtc.control import wire_datachannel

logger = logging.getLogger(__name__)

_pcs: "set[RTCPeerConnection]" = set()


async def create_peer() -> RTCPeerConnection:
    import os
    if not os.path.exists(settings.video_device):
        raise RuntimeError(f"video device missing: {settings.video_device}")

    pc = RTCPeerConnection()
    _pcs.add(pc)
    logger.info("peer created (total: %d)", len(_pcs))

    pc.addTrack(V4L2VideoTrack(
        settings.video_device,
        settings.video_width,
        settings.video_height,
        settings.video_fps,
    ))
    wire_datachannel(pc)

    @pc.on("connectionstatechange")
    async def _on_state():
        logger.info("peer state → %s", pc.connectionState)
        if pc.connectionState in ("failed", "closed", "disconnected"):
            await _cleanup(pc)

    return pc


async def _cleanup(pc: RTCPeerConnection) -> None:
    if pc in _pcs:
        _pcs.discard(pc)
    try:
        await pc.close()
    except Exception:
        pass


async def close_all() -> None:
    await asyncio.gather(*[_cleanup(pc) for pc in list(_pcs)], return_exceptions=True)
