from __future__ import annotations
"""Cmd_vel DataChannel handler + server-side deadman.

Wire format (20 bytes, little-endian):
    offset  size  field
      0      4    seq         u32
      4      8    client_ts   f64 (performance.now(), ms)
     12      4    linear_x    f32 (m/s)
     16      4    angular_z   f32 (rad/s)

DataChannel config: ordered=false, maxRetransmits=0 (set on the CLIENT side;
we just accept whatever the peer opens).

Deadman: asyncio task polls every 50 ms. If last_cmd_ts is older than
settings.deadman_ms, publish zero Twist and keep publishing at 10 Hz until the
next live packet arrives.
"""
import asyncio
import logging
import struct
import time

from aiortc import RTCDataChannel, RTCPeerConnection

from backend.settings import settings
from backend.ros_adapter import cmd_vel

logger = logging.getLogger(__name__)

_PACKET_STRUCT = struct.Struct("<Idff")  # 4 + 8 + 4 + 4 = 20 bytes


def wire_datachannel(pc: RTCPeerConnection) -> None:
    """Register on("datachannel") so the server accepts the cmdvel channel created by the peer."""

    @pc.on("datachannel")
    def on_datachannel(channel: RTCDataChannel):
        if channel.label != "cmdvel":
            logger.info("ignoring unexpected datachannel: %s", channel.label)
            return
        logger.info("cmdvel datachannel open")

        @channel.on("message")
        def on_message(message):
            if not isinstance(message, (bytes, bytearray)):
                return
            if len(message) != _PACKET_STRUCT.size:
                return
            try:
                _seq, _client_ts, lx, az = _PACKET_STRUCT.unpack(message)
            except struct.error:
                return
            cmd_vel.publish(lx, az)
            # Echo the same 20 bytes back so the client can compute RTT.
            # Channel is unreliable+unordered — losses don't matter, the next
            # tick will produce a fresh sample. Cost: 20 B × 20 Hz = 400 B/s.
            try:
                channel.send(bytes(message))
            except Exception:
                pass


async def deadman_run() -> None:
    """If no cmd_vel received in `deadman_ms`, publish zero Twist at 10 Hz until it's back."""
    deadman_s = settings.deadman_ms / 1000.0
    while True:
        await asyncio.sleep(0.05)
        if cmd_vel.last_cmd_ts == 0.0:
            continue
        if (time.monotonic() - cmd_vel.last_cmd_ts) > deadman_s:
            cmd_vel.publish_stop()
