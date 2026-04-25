from __future__ import annotations
"""Background memory janitor + diagnostics.

- Periodic gc.collect()           — releases Python ref-cycle garbage.
- Periodic malloc_trim(0)         — tells glibc to give freed heap back to OS.
- Tracks RSS with simple trend    — exposed via /api/state and logged hourly.

Why: aiortc + PyAV + numpy create lots of small allocations. Without
malloc_trim, glibc's heuristics keep RSS climbing even when the actual
working set is small. Backend dying silently — most likely culprit: OOM-kill
on Nano (4 GB shared CPU/GPU). Cheap insurance.
"""
import asyncio
import ctypes
import ctypes.util
import gc
import logging
import os
import time
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger(__name__)

# Resolve libc once
_libc: Optional[ctypes.CDLL]
try:
    _libc = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6", use_errno=True)
    _libc.malloc_trim.argtypes = [ctypes.c_size_t]
    _libc.malloc_trim.restype = ctypes.c_int
except Exception as e:
    logger.warning("libc.malloc_trim unavailable: %s", e)
    _libc = None


@dataclass
class MemSnapshot:
    rss_kb: int = 0
    vms_kb: int = 0
    started_at: float = 0.0
    last_trim_at: float = 0.0
    last_gc_at: float = 0.0
    gc_objects: int = 0
    peak_rss_kb: int = 0


_state = MemSnapshot(started_at=time.time())


def snapshot() -> dict:
    """Read current RSS from /proc/self/status. Cheap, no psutil dependency."""
    rss = vms = 0
    try:
        with open("/proc/self/status", "r") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    rss = int(line.split()[1])
                elif line.startswith("VmSize:"):
                    vms = int(line.split()[1])
    except Exception:
        pass
    _state.rss_kb = rss
    _state.vms_kb = vms
    if rss > _state.peak_rss_kb:
        _state.peak_rss_kb = rss
    return {
        "rss_mb": round(rss / 1024, 1),
        "vms_mb": round(vms / 1024, 1),
        "peak_rss_mb": round(_state.peak_rss_kb / 1024, 1),
        "uptime_s": round(time.time() - _state.started_at, 1),
        "last_trim_age_s": round(time.time() - _state.last_trim_at, 1) if _state.last_trim_at else None,
        "last_gc_age_s": round(time.time() - _state.last_gc_at, 1) if _state.last_gc_at else None,
        "gc_objects": _state.gc_objects,
    }


def trim() -> int:
    """Ask glibc to release freed heap to the OS. Returns 1 if memory was actually released."""
    _state.last_trim_at = time.time()
    if _libc is None:
        return -1
    try:
        return int(_libc.malloc_trim(0))
    except Exception as e:
        logger.warning("malloc_trim failed: %s", e)
        return -1


def collect() -> int:
    """Run a full Python GC. Returns the number of unreachable objects collected."""
    n = gc.collect()
    _state.last_gc_at = time.time()
    _state.gc_objects = len(gc.get_objects())
    return n


async def janitor_loop(interval_s: int = 60, log_interval_s: int = 600) -> None:
    """Run forever. Every `interval_s`: gc + trim. Every `log_interval_s`: log RSS trend."""
    last_log = time.time()
    while True:
        await asyncio.sleep(interval_s)
        try:
            n = collect()
            t = trim()
            snap = snapshot()
            if (time.time() - last_log) >= log_interval_s:
                logger.info(
                    "memwatch: rss=%.1fMB peak=%.1fMB gc_freed=%d trim=%d objects=%d",
                    snap["rss_mb"], snap["peak_rss_mb"], n, t, snap["gc_objects"],
                )
                last_log = time.time()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("memwatch tick failed")
