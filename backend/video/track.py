from __future__ import annotations
"""aiortc VideoStreamTrack — feeds RAW frames; aiortc handles encoding.

This is the simple, known-working path. Pre-encoded NVENC was too brittle
(SDP codec mismatch + decoder errors). Software H.264 encode at 640x360@30
is ~25-40% CPU on Jetson Nano — acceptable for v1.

Reads YUYV from /dev/video10 directly via the v4l2 capture pipeline,
converts to YUV420p, hands aiortc a VideoFrame.
"""
import asyncio
import fractions
import logging
import time
from typing import Optional

import av
from aiortc.mediastreams import VideoStreamTrack

logger = logging.getLogger(__name__)

VIDEO_CLOCK_RATE = 90000
VIDEO_TIME_BASE = fractions.Fraction(1, VIDEO_CLOCK_RATE)


class V4L2VideoTrack(VideoStreamTrack):
    """Reads frames from a v4l2 device using PyAV's libavformat v4l2 demuxer.

    We bypass GStreamer entirely on the read side — PyAV's v4l2 input is
    rock-solid and gives us VideoFrame objects directly.
    """

    kind = "video"

    def __init__(self, device: str, width: int, height: int, fps: int):
        super().__init__()
        self._device = device
        self._w = width
        self._h = height
        self._fps = fps
        self._container: Optional[av.container.InputContainer] = None
        self._frames_iter = None
        self._start_ns = time.monotonic_ns()
        self._open_lock = asyncio.Lock()

    def _open(self) -> None:
        if self._container is not None:
            return
        opts = {
            "input_format": "v4l2",
            "video_size": f"{self._w}x{self._h}",
            "framerate": str(self._fps),
            "pixel_format": "yuyv422",
        }
        self._container = av.open(self._device, format="v4l2", options=opts)
        self._frames_iter = self._container.decode(video=0)
        logger.info("V4L2 track opened: %s %dx%d@%dfps", self._device, self._w, self._h, self._fps)

    def _close(self) -> None:
        if self._container is not None:
            try:
                self._container.close()
            except Exception:
                pass
            self._container = None
            self._frames_iter = None

    _recv_count = 0

    async def recv(self) -> av.VideoFrame:  # type: ignore[override]
        async with self._open_lock:
            if self._container is None:
                await asyncio.get_event_loop().run_in_executor(None, self._open)

        loop = asyncio.get_event_loop()
        frame = await loop.run_in_executor(None, next, self._frames_iter)

        pts_ns = time.monotonic_ns() - self._start_ns
        pts = int(pts_ns * VIDEO_CLOCK_RATE / 1_000_000_000)
        frame.pts = pts
        frame.time_base = VIDEO_TIME_BASE

        V4L2VideoTrack._recv_count += 1
        if V4L2VideoTrack._recv_count <= 5 or V4L2VideoTrack._recv_count % 30 == 0:
            logger.info("recv #%d: %dx%d %s",
                        V4L2VideoTrack._recv_count, frame.width, frame.height, frame.format.name)
        return frame

    def stop(self) -> None:
        self._close()
        super().stop()
