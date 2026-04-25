"""
Camera frame buffer — shared between ROS subscriber thread and WebRTC track.
"""
import threading
import numpy as np


class CameraFrameBuffer:
    def __init__(self):
        self._frame: np.ndarray | None = None
        self._lock = threading.Lock()

    def update(self, frame: np.ndarray):
        with self._lock:
            self._frame = frame

    def get(self) -> np.ndarray | None:
        with self._lock:
            return self._frame if self._frame is None else self._frame.copy()


camera_buffer = CameraFrameBuffer()
