"""Renderer: RobotState → RGB ndarray.

Pure 3D first-person view via DDA raycasting. Returns RGB uint8 ndarray.
HUD/minimap overlays live in the frontend, not in the camera image.
"""
from __future__ import annotations

import math

import numpy as np

from fake_mobile_sim.game.world import FOV, RobotState, cast_ray


class Renderer:
    """Holds resolution-dependent caches (background gradient, etc.)."""

    def __init__(self, width: int, height: int):
        self.w = width
        self.h = height
        self._bg = self._build_background()

    def _build_background(self) -> np.ndarray:
        """Pre-bake ceiling/floor gradients. Done once."""
        bg = np.zeros((self.h, self.w, 3), dtype=np.uint8)
        half = self.h // 2

        # RGB
        ceil_top = np.array([8, 8, 28], dtype=np.float32)     # deep navy
        ceil_bot = np.array([18, 18, 55], dtype=np.float32)
        floor_top = np.array([20, 35, 15], dtype=np.float32)  # dark soil
        floor_bot = np.array([45, 75, 30], dtype=np.float32)

        for y in range(half):
            t = y / max(half - 1, 1)
            bg[y, :] = (ceil_top * (1 - t) + ceil_bot * t).astype(np.uint8)
        for y in range(half, self.h):
            t = (y - half) / max(self.h - half - 1, 1)
            bg[y, :] = (floor_top * (1 - t) + floor_bot * t).astype(np.uint8)
        return bg

    def render(self, state: RobotState) -> np.ndarray:
        buf = self._bg.copy()
        half_h = self.h // 2

        for x in range(self.w):
            ray_a = state.theta - FOV / 2 + (x / self.w) * FOV
            dist, side = cast_ray(state.x, state.y, ray_a)
            pdist = dist * math.cos(ray_a - state.theta)  # fisheye fix

            wall_h = int(self.h / max(pdist, 0.01))
            top = max(0, half_h - wall_h // 2)
            bot = min(self.h, half_h + wall_h // 2)

            brt = max(0, min(255, int(220 / (pdist * 0.45 + 1))))
            if side == 1:
                brt = brt * 6 // 10
            # RGB: warm orange wall
            wall_col = np.array(
                [brt, int(brt * 0.55), int(brt * 0.25)], dtype=np.uint8
            )
            if top < bot:
                buf[top:bot, x] = wall_col

        # Pure 3D POV — minimap and HUD are frontend concerns
        return buf
