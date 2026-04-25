from __future__ import annotations
"""Environment-driven configuration.

Keep this tiny. Read env once at startup, hand out typed values.
"""
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    host: str = os.environ.get("HOST", "0.0.0.0")
    port: int = int(os.environ.get("PORT", "8080"))

    # Video — single v4l2 source. Real RealSense exposes /dev/video0; the
    # game writes to /dev/video10 via v4l2loopback.
    video_device: str = os.environ.get("VIDEO_DEVICE", "/dev/video10")
    video_width: int = int(os.environ.get("VIDEO_WIDTH", "640"))
    video_height: int = int(os.environ.get("VIDEO_HEIGHT", "360"))
    video_fps: int = int(os.environ.get("VIDEO_FPS", "30"))
    video_bitrate: int = int(os.environ.get("VIDEO_BITRATE", "2000000"))

    # Cmd_vel safety
    max_linear: float = float(os.environ.get("MAX_LINEAR", "0.6"))   # m/s
    max_angular: float = float(os.environ.get("MAX_ANGULAR", "1.2"))  # rad/s
    deadman_ms: int = int(os.environ.get("DEADMAN_MS", "200"))

    # Topics
    cmd_vel_topic: str = os.environ.get("CMD_VEL_TOPIC", "/cmd_vel")

    # WS
    ws_client_queue_max: int = int(os.environ.get("WS_CLIENT_QUEUE_MAX", "32"))

    # Event bus
    event_queue_max: int = int(os.environ.get("EVENT_QUEUE_MAX", "256"))


settings = Settings()
