from __future__ import annotations
"""V4L2 capture singleton + per-peer fan-out tracks.

Why singleton:
  Linux v4l2 allows exactly ONE capturer per device. With each peer opening
  its own PyAV container, the second peer's open succeeded but later failed
  on QBUF after the first closed (Bad file descriptor). Multi-peer support
  requires a single capture loop fanning frames out to all subscribers.

Architecture:
  V4L2Capture     — process-wide singleton. Owns one PyAV InputContainer.
                    Reads frames in a thread, broadcasts to subscribers.
  V4L2VideoTrack  — per-peer track. Subscribes to V4L2Capture, awaits
                    next frame, returns it as av.VideoFrame.

Lifecycle:
  - First track creation triggers V4L2Capture.start() (idempotent).
  - On the last subscriber leaving, capture lingers a few seconds
    in case another peer connects (avoids open/close churn).
"""
import asyncio
import fractions
import logging
import threading
import time
from typing import Optional

import av
from aiortc.mediastreams import VideoStreamTrack

logger = logging.getLogger(__name__)

VIDEO_CLOCK_RATE = 90000
VIDEO_TIME_BASE = fractions.Fraction(1, VIDEO_CLOCK_RATE)

# Hold the device open for this many seconds after the last subscriber leaves.
LINGER_SECONDS = 30.0


class V4L2Capture:
    """Process-wide singleton: one PyAV demuxer thread, fan-out to subscribers."""

    _inst: Optional["V4L2Capture"] = None
    _lock = threading.Lock()

    def __init__(self, device: str, width: int, height: int, fps: int):
        self._device = device
        self._w = width
        self._h = height
        self._fps = fps
        self._container: Optional[av.container.InputContainer] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._subs: "set[asyncio.Queue[av.VideoFrame]]" = set()
        self._subs_lock = threading.Lock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._linger_handle: Optional[asyncio.TimerHandle] = None
        self._frame_count = 0

    @classmethod
    def get(cls, device: str, width: int, height: int, fps: int) -> "V4L2Capture":
        with cls._lock:
            if cls._inst is None:
                cls._inst = V4L2Capture(device, width, height, fps)
            return cls._inst

    @classmethod
    def reset(cls) -> None:
        with cls._lock:
            if cls._inst is not None:
                cls._inst._teardown()
                cls._inst = None

    def subscribe(self, loop: asyncio.AbstractEventLoop) -> "asyncio.Queue[av.VideoFrame]":
        if self._loop is None:
            self._loop = loop
        if self._linger_handle is not None:
            self._linger_handle.cancel()
            self._linger_handle = None
        q: asyncio.Queue[av.VideoFrame] = asyncio.Queue(maxsize=2)
        with self._subs_lock:
            self._subs.add(q)
        self._ensure_running()
        return q

    def unsubscribe(self, q: "asyncio.Queue[av.VideoFrame]") -> None:
        with self._subs_lock:
            self._subs.discard(q)
            still_have_subs = bool(self._subs)
        if still_have_subs or self._loop is None:
            return
        self._linger_handle = self._loop.call_later(LINGER_SECONDS, self._on_linger_expire)

    def _on_linger_expire(self) -> None:
        with self._subs_lock:
            if self._subs:
                return
        logger.info("v4l2 capture idle for %.0fs — closing", LINGER_SECONDS)
        self._teardown()

    def _ensure_running(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._capture_loop, name="v4l2-capture", daemon=True
        )
        self._thread.start()

    def _open_container(self) -> bool:
        try:
            self._container = av.open(
                self._device,
                format="v4l2",
                options={
                    "input_format": "v4l2",
                    "video_size": f"{self._w}x{self._h}",
                    "framerate": str(self._fps),
                    "pixel_format": "yuyv422",
                },
            )
            logger.info(
                "v4l2 capture opened: %s %dx%d@%dfps",
                self._device, self._w, self._h, self._fps,
            )
            return True
        except Exception as e:
            logger.error("v4l2 open failed: %s", e)
            self._container = None
            return False

    def _capture_loop(self) -> None:
        backoff = 1.0
        while not self._stop.is_set():
            if self._container is None and not self._open_container():
                if self._stop.wait(backoff):
                    break
                backoff = min(backoff * 1.5, 5.0)
                continue
            backoff = 1.0
            try:
                for frame in self._container.decode(video=0):
                    if self._stop.is_set():
                        break
                    self._frame_count += 1
                    self._broadcast(frame)
            except Exception as e:
                logger.warning("v4l2 decode loop error: %s", e)
                try:
                    self._container.close()
                except Exception:
                    pass
                self._container = None
                if self._stop.wait(0.5):
                    break

        if self._container is not None:
            try:
                self._container.close()
            except Exception:
                pass
            self._container = None
        logger.info("v4l2 capture thread exited")

    def _broadcast(self, frame: av.VideoFrame) -> None:
        if self._loop is None:
            return
        with self._subs_lock:
            queues = list(self._subs)
        for q in queues:
            self._loop.call_soon_threadsafe(self._push_drop_old, q, frame)

    @staticmethod
    def _push_drop_old(q: "asyncio.Queue[av.VideoFrame]", frame: av.VideoFrame) -> None:
        if q.full():
            try:
                q.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            q.put_nowait(frame)
        except asyncio.QueueFull:
            pass

    def _teardown(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        if self._linger_handle is not None:
            try:
                self._linger_handle.cancel()
            except Exception:
                pass
            self._linger_handle = None

    def stats(self) -> dict:
        with self._subs_lock:
            n = len(self._subs)
        return {
            "device": self._device,
            "open": self._container is not None,
            "subscribers": n,
            "frames_in": self._frame_count,
            "thread_alive": self._thread is not None and self._thread.is_alive(),
        }


class V4L2VideoTrack(VideoStreamTrack):
    """Per-peer track — fans out from V4L2Capture singleton."""

    kind = "video"

    def __init__(self, device: str, width: int, height: int, fps: int):
        super().__init__()
        self._cap = V4L2Capture.get(device, width, height, fps)
        self._queue: Optional[asyncio.Queue[av.VideoFrame]] = None
        self._start_ns = time.monotonic_ns()

    async def recv(self) -> av.VideoFrame:  # type: ignore[override]
        if self._queue is None:
            self._queue = self._cap.subscribe(asyncio.get_event_loop())
        frame = await self._queue.get()
        pts_ns = time.monotonic_ns() - self._start_ns
        pts = int(pts_ns * VIDEO_CLOCK_RATE / 1_000_000_000)
        frame.pts = pts
        frame.time_base = VIDEO_TIME_BASE
        return frame

    def stop(self) -> None:
        if self._queue is not None:
            self._cap.unsubscribe(self._queue)
            self._queue = None
        super().stop()
