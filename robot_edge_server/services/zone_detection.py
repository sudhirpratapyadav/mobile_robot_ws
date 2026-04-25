"""
Zone auto-detection from a processed binary map.
Uses only numpy + PIL (no additional dependencies).

Pipeline:
  1. Load floor_map.bin (navigable=1, obstacle=0)
  2. Erode to close doorways and separate rooms
  3. BFS connected-component labelling of eroded blobs
  4. Dilate each blob back to approximate room boundary
  5. Convex hull of boundary pixels
  6. Ramer-Douglas-Peucker simplification
  7. Area filter, convert to ROS coordinates
"""

import json
import numpy as np
from collections import deque
from pathlib import Path
from PIL import Image, ImageFilter


# ── Morphology (reuse PIL — already a dependency) ────────────────────────────

def _erode(grid: np.ndarray, iterations: int) -> np.ndarray:
    if iterations <= 0:
        return grid
    img = Image.fromarray((grid * 255).astype(np.uint8))
    for _ in range(iterations):
        img = img.filter(ImageFilter.MinFilter(3))
    return (np.array(img) > 127).astype(np.uint8)


def _dilate(grid: np.ndarray, iterations: int) -> np.ndarray:
    if iterations <= 0:
        return grid
    img = Image.fromarray((grid * 255).astype(np.uint8))
    for _ in range(iterations):
        img = img.filter(ImageFilter.MaxFilter(3))
    return (np.array(img) > 127).astype(np.uint8)


# ── Connected components (BFS, pure Python + numpy) ──────────────────────────

def _label_components(binary: np.ndarray):
    """4-connected BFS component labelling. Returns (label_array, num_labels)."""
    labels = np.zeros_like(binary, dtype=np.int32)
    count = 0

    # Build a set of (row, col) for all navigable pixels — O(1) membership tests
    nav = set(map(tuple, np.argwhere(binary > 0).tolist()))

    while nav:
        sr, sc = next(iter(nav))
        count += 1
        q = deque([(sr, sc)])
        nav.discard((sr, sc))
        labels[sr, sc] = count

        while q:
            r, c = q.popleft()
            for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                nb = (r + dr, c + dc)
                if nb in nav:
                    nav.discard(nb)
                    labels[nb[0], nb[1]] = count
                    q.append(nb)

    return labels, count


# ── Geometry helpers ──────────────────────────────────────────────────────────

def _boundary_pixels(mask: np.ndarray):
    """Return (col, row) pairs that lie on the outer boundary of a binary mask."""
    pad = np.pad(mask, 1, constant_values=0)
    is_edge = (mask == 1) & (
        (pad[:-2, 1:-1] == 0) | (pad[2:, 1:-1] == 0) |
        (pad[1:-1, :-2] == 0) | (pad[1:-1, 2:] == 0)
    )
    ys, xs = np.where(is_edge)
    return list(zip(xs.tolist(), ys.tolist()))   # (col, row)


def _convex_hull(points):
    """Andrew's monotone-chain convex hull. Input/output: list of (x, y)."""
    pts = sorted(set(points))
    if len(pts) < 3:
        return pts

    def cross(O, A, B):
        return (A[0] - O[0]) * (B[1] - O[1]) - (A[1] - O[1]) * (B[0] - O[0])

    lower, upper = [], []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def _rdp(pts, epsilon):
    """Ramer-Douglas-Peucker polyline simplification."""
    if len(pts) < 3:
        return pts

    def dist(p, a, b):
        ax, ay = a
        bx, by = b
        dx, dy = bx - ax, by - ay
        mag = (dx * dx + dy * dy) ** 0.5
        if mag == 0:
            return ((p[0] - ax) ** 2 + (p[1] - ay) ** 2) ** 0.5
        return abs(dx * (ay - p[1]) - dy * (ax - p[0])) / mag

    dmax, idx = 0.0, 0
    for i in range(1, len(pts) - 1):
        d = dist(pts[i], pts[0], pts[-1])
        if d > dmax:
            dmax, idx = d, i

    if dmax > epsilon:
        left  = _rdp(pts[:idx + 1], epsilon)
        right = _rdp(pts[idx:],     epsilon)
        return left[:-1] + right
    return [pts[0], pts[-1]]


# ── Main detection function ───────────────────────────────────────────────────

def detect_zones(
    floor_id: int,
    out_dir: Path,
    min_area_m2: float = 2.0,
    max_area_m2: float = 100.0,
    separation_erosion_m: float = 0.5,
    simplify_epsilon_m: float = 0.3,
) -> list[dict]:
    """
    Detect room-like zones from the binary map of the given floor.

    Returns a list of dicts:
        { "polygon": [[ros_x, ros_y], ...], "area_m2": float }
    """
    floor_dir = out_dir / f"floor_{floor_id}"
    bin_path  = floor_dir / "floor_map.bin"
    ann_path  = floor_dir / "annotations.json"

    if not bin_path.exists() or not ann_path.exists():
        raise FileNotFoundError(f"Processed map not found for floor {floor_id}")

    with open(ann_path) as f:
        ann = json.load(f)

    m          = ann["map"]
    cols       = m["cols"]
    rows_count = m["rows"]
    resolution = m["resolution"]
    origin     = m["origin"]
    downsample = m.get("downsample", 1)
    eff_res    = resolution * downsample          # metres per pixel

    grid = np.frombuffer(bin_path.read_bytes(), dtype=np.uint8).reshape(rows_count, cols)

    # ── 1. Separate rooms by eroding doorways ─────────────────────────────────
    sep_px = max(1, round(separation_erosion_m / eff_res))
    eroded = _erode(grid, sep_px)

    # ── 2. Connected components ───────────────────────────────────────────────
    labels, n_components = _label_components(eroded)

    min_px = min_area_m2 / (eff_res ** 2)
    max_px = max_area_m2 / (eff_res ** 2)
    eps_px = simplify_epsilon_m / eff_res

    zones = []
    for comp_id in range(1, n_components + 1):
        mask    = (labels == comp_id).astype(np.uint8)
        area_px = int(mask.sum())

        if area_px < min_px or area_px > max_px:
            continue

        # ── 3. Dilate back to recover room boundary ───────────────────────────
        dilated = _dilate(mask, sep_px)

        # ── 4. Convex hull of boundary pixels ─────────────────────────────────
        boundary = _boundary_pixels(dilated)
        if len(boundary) < 3:
            continue
        hull = _convex_hull(boundary)
        if len(hull) < 3:
            continue

        # ── 5. Simplify ────────────────────────────────────────────────────────
        closed     = hull + [hull[0]]
        simplified = _rdp(closed, eps_px)
        if len(simplified) < 4:          # < 3 unique points (4 includes closing)
            continue

        # ── 6. Convert to ROS coordinates ─────────────────────────────────────
        ros_poly = []
        for col, row in simplified[:-1]:   # drop duplicate closing point
            ros_x = origin[0] + col * eff_res
            ros_y = origin[1] + (rows_count - row) * eff_res
            ros_poly.append([round(ros_x, 4), round(ros_y, 4)])

        zones.append({
            "polygon":  ros_poly,
            "area_m2":  round(area_px * eff_res ** 2, 2),
        })

    # Sort largest-first so higher-level zones (wards) come before small rooms
    zones.sort(key=lambda z: z["area_m2"], reverse=True)
    return zones
