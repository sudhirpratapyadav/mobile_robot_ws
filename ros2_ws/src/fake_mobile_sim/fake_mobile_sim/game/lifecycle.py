"""Lifecycle helpers — pidfile lock, GStreamer pipeline state machine, signal-safe shutdown.

Goals (anti-lingering):
- Refuse to start if another instance owns the pidfile.
- Refuse to start if /dev/video10 is held by another process.
- Bring GStreamer pipeline through PLAYING → PAUSED → READY → NULL on exit so v4l2
  releases the device cleanly and NVENC sessions don't leak.
- Send EOS through appsrc so downstream sees clean shutdown.
- Always run cleanup, even on SIGTERM/SIGINT/uncaught exception (signals + atexit).
"""
from __future__ import annotations

import atexit
import errno
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Optional

logger = logging.getLogger(__name__)


# ── Pidfile lock ─────────────────────────────────────────────────────────────

class PidFileBusy(RuntimeError):
    pass


@contextmanager
def pidfile(path: str | os.PathLike):
    """File-based single-instance lock. Raises PidFileBusy if another live PID owns it."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)

    if p.exists():
        try:
            other = int(p.read_text().strip())
            if other > 0 and _pid_alive(other):
                raise PidFileBusy(
                    f"PID {other} already holds {p} — refusing to start a second instance"
                )
        except (ValueError, OSError):
            pass  # stale or unreadable — overwrite below
        p.unlink(missing_ok=True)

    p.write_text(str(os.getpid()))
    try:
        yield
    finally:
        try:
            current = int(p.read_text().strip())
            if current == os.getpid():
                p.unlink()
        except Exception:
            pass


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError as e:
        return e.errno == errno.EPERM
    return True


# ── v4l2 device check ────────────────────────────────────────────────────────

def device_busy(path: str | os.PathLike) -> Optional[int]:
    """Return the PID currently holding the device, or None if free."""
    try:
        out = subprocess.check_output(
            ["fuser", str(path)], stderr=subprocess.DEVNULL, timeout=2
        )
        for tok in out.split():
            try:
                pid = int(tok)
                if pid != os.getpid():
                    return pid
            except ValueError:
                continue
        return None
    except subprocess.CalledProcessError:
        return None  # fuser returns 1 when nothing holds it
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None


def assert_device_free(path: str) -> None:
    holder = device_busy(path)
    if holder is not None:
        raise PidFileBusy(
            f"{path} is held by PID {holder} — refusing to start"
        )


# ── GStreamer pipeline lifecycle ─────────────────────────────────────────────

class GstPipeline:
    """RAII wrapper for a Gst.Pipeline.

    Use as a context manager. Guarantees:
      - Build → READY (validates pipeline)
      - Start → PLAYING
      - Stop  → send EOS → wait briefly → PAUSED → READY → NULL
      - Bus errors logged with element + message
    """

    def __init__(self, pipeline_str: str):
        self._pipeline_str = pipeline_str
        self._pipeline = None
        self._appsrc = None
        self._bus_thread = None
        self._bus_stop = threading.Event()

    def __enter__(self) -> "GstPipeline":
        import gi
        gi.require_version("Gst", "1.0")
        from gi.repository import Gst
        if not Gst.is_initialized():
            Gst.init(None)
        self._Gst = Gst

        self._pipeline = Gst.parse_launch(self._pipeline_str)
        # Optional appsrc lookup — caller may not need it
        self._appsrc = self._pipeline.get_by_name("src")

        # Bus thread for error/EOS surfacing
        self._bus_thread = threading.Thread(
            target=self._bus_loop, name="gst-bus", daemon=True
        )
        self._bus_thread.start()

        rc = self._pipeline.set_state(Gst.State.PLAYING)
        if rc == Gst.StateChangeReturn.FAILURE:
            self._teardown()
            raise RuntimeError("GStreamer pipeline failed to enter PLAYING state")
        return self

    def __exit__(self, exc_type, exc, tb):
        self._teardown()

    def push_buffer(self, data: bytes, pts_ns: int, dur_ns: int) -> None:
        if self._appsrc is None or self._pipeline is None:
            return
        Gst = self._Gst
        buf = Gst.Buffer.new_wrapped(data)
        buf.pts = pts_ns
        buf.duration = dur_ns
        ret = self._appsrc.emit("push-buffer", buf)
        if ret != Gst.FlowReturn.OK:
            logger.warning("appsrc push-buffer ret=%s", ret)

    def _bus_loop(self):
        Gst = self._Gst
        bus = self._pipeline.get_bus()
        while not self._bus_stop.is_set():
            msg = bus.timed_pop_filtered(
                100 * Gst.MSECOND,
                Gst.MessageType.ERROR | Gst.MessageType.EOS | Gst.MessageType.WARNING,
            )
            if msg is None:
                continue
            if msg.type == Gst.MessageType.ERROR:
                err, debug = msg.parse_error()
                src = msg.src.get_name() if msg.src else "?"
                logger.error("gst error from %s: %s (%s)", src, err.message, debug)
            elif msg.type == Gst.MessageType.WARNING:
                err, debug = msg.parse_warning()
                src = msg.src.get_name() if msg.src else "?"
                logger.warning("gst warn from %s: %s (%s)", src, err.message, debug)
            elif msg.type == Gst.MessageType.EOS:
                logger.info("gst EOS")
                return

    def _teardown(self):
        if self._pipeline is None:
            return
        Gst = self._Gst
        try:
            if self._appsrc is not None:
                self._appsrc.emit("end-of-stream")
                # Give downstream a moment to drain
                self._pipeline.get_bus().timed_pop_filtered(
                    200 * Gst.MSECOND, Gst.MessageType.EOS
                )
            for state in (Gst.State.PAUSED, Gst.State.READY, Gst.State.NULL):
                self._pipeline.set_state(state)
                # set_state is async; small wait keeps it ordered
                time.sleep(0.05)
        except Exception as e:
            logger.warning("gst teardown error: %s", e)
        finally:
            self._bus_stop.set()
            if self._bus_thread is not None:
                self._bus_thread.join(timeout=1.0)
            self._pipeline = None
            self._appsrc = None


# ── Signal handling ──────────────────────────────────────────────────────────

class ShutdownLatch:
    """Composable shutdown trigger. Set once; never re-fires."""

    def __init__(self):
        self._event = threading.Event()
        self._reasons: list[str] = []

    def fire(self, reason: str = "") -> None:
        if not self._event.is_set():
            self._reasons.append(reason or "unknown")
            self._event.set()

    def wait(self, timeout: Optional[float] = None) -> bool:
        return self._event.wait(timeout)

    @property
    def fired(self) -> bool:
        return self._event.is_set()

    @property
    def reason(self) -> str:
        return self._reasons[0] if self._reasons else ""


def install_signal_handlers(latch: ShutdownLatch) -> None:
    """SIGINT, SIGTERM, SIGHUP all set the latch (no other side effects)."""
    def _handler(sig, _frame):
        name = signal.Signals(sig).name
        latch.fire(name)
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        try:
            signal.signal(sig, _handler)
        except (ValueError, OSError):
            pass


def install_atexit(cleanup: Callable[[], None]) -> None:
    """Register a last-resort cleanup that runs even on uncaught exceptions."""
    atexit.register(_safe(cleanup))
    # Also wrap sys.excepthook so we know why we died
    orig = sys.excepthook
    def _hook(t, v, tb):
        logger.error("uncaught exception, running cleanup", exc_info=(t, v, tb))
        try:
            cleanup()
        except Exception:
            logger.exception("cleanup failed")
        orig(t, v, tb)
    sys.excepthook = _hook


def _safe(fn: Callable[[], None]) -> Callable[[], None]:
    def wrapped():
        try:
            fn()
        except Exception:
            logger.exception("cleanup raised")
    return wrapped
