from __future__ import annotations
"""WebRTC signaling endpoint.

Flow:
  1. Frontend creates RTCPeerConnection, creates a DataChannel for cmd_vel,
     adds a recvonly video transceiver, creates an offer.
  2. POST /api/webrtc/offer → server builds peer with video track + cmd_vel DC,
     returns SDP answer.
  3. Frontend sets remote description; video + DC go live.
"""
import logging

from aiortc import RTCSessionDescription
from fastapi import APIRouter
from pydantic import BaseModel

from backend.webrtc.peer import create_peer

logger = logging.getLogger(__name__)
router = APIRouter()


class OfferRequest(BaseModel):
    sdp: str
    type: str


@router.post("/api/webrtc/offer")
async def webrtc_offer(req: OfferRequest):
    from fastapi import HTTPException
    try:
        pc = await create_peer()
    except RuntimeError as e:
        # No video pipeline → 503 so the client can show a useful error
        raise HTTPException(status_code=503, detail=str(e))
    await pc.setRemoteDescription(RTCSessionDescription(sdp=req.sdp, type=req.type))
    answer = await pc.createAnswer()
    await pc.setLocalDescription(answer)
    return {"sdp": pc.localDescription.sdp, "type": pc.localDescription.type}
