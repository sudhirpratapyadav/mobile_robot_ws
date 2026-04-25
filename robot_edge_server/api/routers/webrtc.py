"""
WebRTC signaling endpoint.

Flow:
  1. Frontend creates RTCPeerConnection, adds a recvonly video transceiver, creates offer.
  2. POST /api/webrtc/offer  →  server creates answer, adds RosCameraTrack, returns SDP answer.
  3. Frontend sets remote description — video stream starts.
"""
import asyncio
import logging
import time

import av
import numpy as np
from aiortc import RTCPeerConnection, RTCSessionDescription, VideoStreamTrack
from aiortc.contrib.media import MediaRelay
from fastapi import APIRouter
from pydantic import BaseModel

logger = logging.getLogger(__name__)
router = APIRouter()

_pcs: set[RTCPeerConnection] = set()
_relay = MediaRelay()

BLANK_FRAME = np.zeros((480, 640, 3), dtype=np.uint8)


class RosCameraTrack(VideoStreamTrack):
    """Pulls the latest frame from the ROS camera buffer and forwards it as video."""

    kind = "video"

    def __init__(self):
        super().__init__()
        self._start = time.time()

    async def recv(self):
        from ros_adapter.camera import camera_buffer

        pts, time_base = await self.next_timestamp()

        frame_data = camera_buffer.get()
        img = frame_data if frame_data is not None else BLANK_FRAME

        video_frame = av.VideoFrame.from_ndarray(img, format="rgb24")
        video_frame.pts = pts
        video_frame.time_base = time_base
        return video_frame


class OfferRequest(BaseModel):
    sdp: str
    type: str


@router.post("/api/webrtc/offer")
async def webrtc_offer(req: OfferRequest):
    offer = RTCSessionDescription(sdp=req.sdp, type=req.type)

    pc = RTCPeerConnection()
    _pcs.add(pc)
    logger.info("WebRTC peer connection created (total: %d)", len(_pcs))

    @pc.on("connectionstatechange")
    async def on_state_change():
        logger.info("WebRTC state → %s", pc.connectionState)
        if pc.connectionState in ("failed", "closed"):
            await pc.close()
            _pcs.discard(pc)

    pc.addTrack(RosCameraTrack())

    await pc.setRemoteDescription(offer)
    answer = await pc.createAnswer()
    await pc.setLocalDescription(answer)

    return {"sdp": pc.localDescription.sdp, "type": pc.localDescription.type}
