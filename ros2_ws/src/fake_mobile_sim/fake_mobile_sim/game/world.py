"""Game world: map, robot state, raycaster, integrator.

Pure simulation — no I/O, no rendering. Testable in isolation.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

# 20×20 walled map. '#' = wall, '.' = floor.
MAP = [
    "####################",
    "#..................#",
    "#..###......###....#",
    "#..#....#...#......#",
    "#..#....#..........#",
    "#.......#.....###..#",
    "#....####..........#",
    "#..................#",
    "#.##...........##..#",
    "#..#...........#...#",
    "#..................#",
    "#....######........#",
    "#..................#",
    "#....#....#....#...#",
    "#....#....#....#...#",
    "#..................#",
    "#..###......###....#",
    "#..................#",
    "#..................#",
    "####################",
]
MAP_W = len(MAP[0])
MAP_H = len(MAP)

# Camera intrinsics
FOV = math.pi / 3
MAX_DEPTH = 20.0


@dataclass
class RobotState:
    # Pose in map cells (x grows right, y grows down — screen convention)
    x: float = 1.5
    y: float = 1.5
    theta: float = 0.0  # radians

    # Inputs
    cmd_lin: float = 0.0   # m/s   (1 unit = 1 cell)
    cmd_ang: float = 0.0   # rad/s

    # Battery (fraction 0..1). Drains while moving, regenerates at 0.
    battery: float = 1.0
    charging: bool = False


def is_wall(cx: int, cy: int) -> bool:
    if cx < 0 or cx >= MAP_W or cy < 0 or cy >= MAP_H:
        return True
    return MAP[cy][cx] == "#"


def step(state: RobotState, dt: float) -> None:
    """Differential-drive integration with axis-aligned slide collision."""
    # Heading update
    state.theta += state.cmd_ang * dt
    # Wrap to (-pi, pi]
    if state.theta > math.pi:
        state.theta -= 2 * math.pi
    elif state.theta <= -math.pi:
        state.theta += 2 * math.pi

    # Position update with slide collision
    dx = state.cmd_lin * math.cos(state.theta) * dt
    dy = state.cmd_lin * math.sin(state.theta) * dt
    nx = state.x + dx
    ny = state.y + dy
    if not is_wall(int(nx), int(state.y)):
        state.x = nx
    if not is_wall(int(state.x), int(ny)):
        state.y = ny

    # Battery drain
    speed_factor = min(1.0, abs(state.cmd_lin) + 0.5 * abs(state.cmd_ang))
    drain = (0.0005 + 0.0045 * speed_factor) * dt
    state.battery = max(0.0, state.battery - drain)
    if state.battery == 0.0:
        # Auto-recharge so a long run doesn't brick the demo
        state.battery = 1.0
        state.charging = True
    else:
        state.charging = False


def cast_ray(px: float, py: float, angle: float):
    """DDA raycaster. Returns (perpendicular_distance, wall_side)."""
    rdx = math.cos(angle)
    rdy = math.sin(angle)
    mx, my = int(px), int(py)
    ddx = 1e30 if rdx == 0 else abs(1.0 / rdx)
    ddy = 1e30 if rdy == 0 else abs(1.0 / rdy)
    sx = 1 if rdx > 0 else -1
    sy = 1 if rdy > 0 else -1
    sdx = (mx + 1.0 - px) * ddx if rdx > 0 else (px - mx) * ddx
    sdy = (my + 1.0 - py) * ddy if rdy > 0 else (py - my) * ddy
    side = 0
    for _ in range(64):
        if sdx < sdy:
            sdx += ddx
            mx += sx
            side = 0
        else:
            sdy += ddy
            my += sy
            side = 1
        if mx < 0 or mx >= MAP_W or my < 0 or my >= MAP_H:
            return MAX_DEPTH, side
        if MAP[my][mx] == "#":
            break
    dist = (sdx - ddx) if side == 0 else (sdy - ddy)
    return max(0.1, dist), side
