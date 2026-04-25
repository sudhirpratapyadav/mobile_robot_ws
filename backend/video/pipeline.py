from __future__ import annotations
"""Backend video pipeline — reads from a v4l2 device, encodes via NVENC, publishes packets.

ONE source mode. The same pipeline drives:
  • Real RealSense at /dev/video0 (UVC)
  • v4l2loopback fake camera at /dev/video10 (game render)

GStreamer chain:
  v4l2src device=$VIDEO_DEVICE
    → videoconvert → I420
    → nvvidconv → NV12 in NvMM
    → nvv4l2h264enc bitrate=$VIDEO_BITRATE …
    → h264parse config-interval=-1   (SPS/PPS on every keyframe for mid-stream joiners)
    → appsink (encoded H.264 access units)

Lifecycle:
  start() — idempotent. If the device is missing or busy, logs and refuses to PLAY.
  stop()  — sets pipeline to NULL, releases the v4l2 fd and the NVENC session.
"""

import asyncio
import logging
import threading
import time
from typing import Optional

from backend.settings import settings

logger = logging.getLogger(__name__)


# Module state — the pipeline is a singleton tied to the process.
_pipeline = None
_appsink = None
_running = False
_loop: Optional[asyncio.AbstractEventLoop] = None
_bus_thread: Optional[threading.Thread] = None
_bus_stop = threading.Event()
_state_lock = threading.Lock()

# Packet ring — bounded + drop-old. Producers (gst callback) push; webrtc track pulls.
_packet_queue: "asyncio.Queue[bytes]" = asyncio.Queue(maxsize=4)

# Diagnostics
_stats = {
    "frames_in": 0,
    "frames_dropped": 0,
    "started_at": 0.0,
    "device": "",
    "running": False,
    "error": "",
}


def stats() -> dict:
    """Snapshot of pipeline state — exposed via /api/state."""
    return dict(_stats)


def start(loop: asyncio.AbstractEventLoop) -> None:
    """Idempotent start. Safe to call multiple times."""
    global _pipeline, _appsink, _running, _loop, _bus_thread
    with _state_lock:
        if _running:
            return
        _loop = loop

        try:
            import gi
            gi.require_version("Gst", "1.0")
            from gi.repository import Gst
        except Exception as e:
            _stats["error"] = f"GStreamer python bindings missing: {e}"
            logger.error(_stats["error"])
            return

        if not Gst.is_initialized():
            Gst.init(None)
        globals()["_Gst"] = Gst

        # Pre-flight: device exists?
        import os as _os
        if not _os.path.exists(settings.video_device):
            _stats["error"] = f"video device not present: {settings.video_device}"
            logger.error(_stats["error"])
            return

        try:
            _pipeline = Gst.parse_launch(_pipeline_str())
        except Exception as e:
            _stats["error"] = f"parse_launch failed: {e}"
            logger.error(_stats["error"])
            return

        _appsink = _pipeline.get_by_name("sink")
        _appsink.connect("new-sample", _on_new_sample)

        _bus_stop.clear()
        _bus_thread = threading.Thread(
            target=_bus_loop, name="gst-bus-backend", daemon=True
        )
        _bus_thread.start()

        rc = _pipeline.set_state(Gst.State.PLAYING)
        if rc == Gst.StateChangeReturn.FAILURE:
            _stats["error"] = "pipeline set_state(PLAYING) failed"
            logger.error(_stats["error"])
            _teardown_locked()
            return

        _running = True
        _stats.update({
            "running": True,
            "device": settings.video_device,
            "started_at": time.time(),
            "frames_in": 0,
            "frames_dropped": 0,
            "error": "",
        })
        logger.info(
            "video pipeline PLAYING (device=%s, %dx%d@%dfps, %d bps)",
            settings.video_device, settings.video_width,
            settings.video_height, settings.video_fps, settings.video_bitrate,
        )


def stop() -> None:
    """Bring pipeline through PAUSED → READY → NULL. Releases v4l2 fd + NVENC."""
    with _state_lock:
        _teardown_locked()


def _teardown_locked() -> None:
    """Caller must hold _state_lock."""
    global _pipeline, _appsink, _running, _bus_thread
    if _pipeline is None:
        _running = False
        _stats["running"] = False
        return
    Gst = globals().get("_Gst")
    try:
        for state in (Gst.State.PAUSED, Gst.State.READY, Gst.State.NULL):
            _pipeline.set_state(state)
            time.sleep(0.05)
    except Exception as e:
        logger.warning("pipeline teardown error: %s", e)
    finally:
        _bus_stop.set()
        if _bus_thread is not None:
            _bus_thread.join(timeout=1.0)
        _bus_thread = None
        _pipeline = None
        _appsink = None
        _running = False
        _stats["running"] = False
        logger.info("video pipeline stopped")


def _pipeline_str() -> str:
    w = settings.video_width
    h = settings.video_height
    fps = settings.video_fps
    bitrate = settings.video_bitrate
    dev = settings.video_device
    # Explicit YUY2 caps from v4l2src — matches what v4l2loopback advertises
    # when a writer (pyfakewebcam) is attached.
    #
    # alignment=nal (instead of au) — h264parse emits ONE NAL per appsink sample.
    # The track filters out AUD (nal_unit_type=9) before handing to aiortc,
    # which can't packetize AUDs and would otherwise produce undecodable RTP.
    return (
        f"v4l2src device={dev} io-mode=2 do-timestamp=true "
        f"! video/x-raw,format=YUY2,width={w},height={h},framerate={fps}/1 "
        "! videoconvert ! video/x-raw,format=I420 "
        "! nvvidconv ! video/x-raw(memory:NVMM),format=NV12 "
        # iframeinterval=10 — IDR every 10 frames (~0.33s) so a new peer
        # gets a keyframe quickly. SPS/PPS are also injected by the track on
        # every AU as a safety net, so this is just for I-frame cadence.
        f"! nvv4l2h264enc bitrate={bitrate} insert-sps-pps=true "
        f"  iframeinterval=10 maxperf-enable=true preset-level=1 profile=0 "
        "! h264parse config-interval=-1 "
        "! video/x-h264,stream-format=byte-stream,alignment=au "
        "! appsink name=sink emit-signals=true sync=false max-buffers=2 drop=true"
    )


def _bus_loop() -> None:
    """Surface gst error/warning/EOS messages."""
    Gst = globals().get("_Gst")
    if _pipeline is None or Gst is None:
        return
    bus = _pipeline.get_bus()
    while not _bus_stop.is_set():
        msg = bus.timed_pop_filtered(
            100 * Gst.MSECOND,
            Gst.MessageType.ERROR | Gst.MessageType.WARNING | Gst.MessageType.EOS,
        )
        if msg is None:
            continue
        src = msg.src.get_name() if msg.src else "?"
        if msg.type == Gst.MessageType.ERROR:
            err, debug = msg.parse_error()
            logger.error("gst[%s] error: %s (%s)", src, err.message, debug)
            _stats["error"] = f"{src}: {err.message}"
        elif msg.type == Gst.MessageType.WARNING:
            err, debug = msg.parse_warning()
            logger.warning("gst[%s] warn: %s (%s)", src, err.message, debug)
        elif msg.type == Gst.MessageType.EOS:
            logger.info("gst EOS")
            return


def _on_new_sample(sink) -> int:
    """Pull one encoded H.264 access unit and enqueue it."""
    Gst = globals().get("_Gst")
    if Gst is None:
        return 0
    sample = sink.emit("pull-sample")
    if sample is None:
        return 0
    buf = sample.get_buffer()
    ok, mapinfo = buf.map(Gst.MapFlags.READ)
    if not ok:
        return 0
    try:
        data = bytes(mapinfo.data)
    finally:
        buf.unmap(mapinfo)
    if _loop is None:
        return 0
    _loop.call_soon_threadsafe(_push_packet, data)
    return 0


def _push_packet(data: bytes) -> None:
    if _packet_queue.full():
        try:
            _packet_queue.get_nowait()
            _stats["frames_dropped"] += 1
        except asyncio.QueueEmpty:
            pass
    try:
        _packet_queue.put_nowait(data)
        _stats["frames_in"] += 1
    except asyncio.QueueFull:
        pass


async def latest_packet() -> bytes:
    return await _packet_queue.get()
