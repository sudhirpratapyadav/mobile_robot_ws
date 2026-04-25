"""
Map processing — convert a PGM/YAML map into a clean binary structural grid.
Outputs:
  1. annotations.json (Semantic rooms/points)
  2. floor_map.bin (Binary grid: 0=Obstacle, 1=Navigable)
  3. floor_preview.png (Visual rendering)
"""

import json
import os
from pathlib import Path
import numpy as np
import yaml
from PIL import Image, ImageDraw, ImageFilter

def apply_edits(mask: np.ndarray, edits: list) -> np.ndarray:
    if not edits: return mask

    # ── Boundary edits: numpy-level, applied first ────────────────────────────
    result = mask.copy()
    for edit in edits:
        if edit.get('type') == 'boundary':
            t = max(1, int(edit.get('size', 5)))
            h, w = result.shape
            result[:t,  :] = 0.0
            result[-t:, :] = 0.0
            result[:,  :t] = 0.0
            result[:, -t:] = 0.0

    # ── Paint edits: PIL-based (brush / eraser / line) ────────────────────────
    paint_edits = [e for e in edits if e.get('type') != 'boundary']
    if not paint_edits:
        return result

    # result is (H, W) float32, 1.0=free, 0.0=obstacle
    img = Image.fromarray((result * 255).astype(np.uint8))
    draw = ImageDraw.Draw(img)

    for edit in paint_edits:
        etype = edit.get('type')
        pts = edit.get('points', [])
        size = edit.get('size', 5)
        # val 255 is navigable (White), 0 is obstacle (Blue-Grey)
        # Brush and Line should add obstacles, Eraser should delete them
        val = 255 if etype == 'eraser' else 0

        if not pts: continue

        if etype == 'line' and len(pts) >= 2:
            p1, p2 = pts[0], pts[-1]
            if p1['x'] == p2['x'] and p1['y'] == p2['y']:
                draw.ellipse([p1['x']-size/2, p1['y']-size/2, p1['x']+size/2, p1['y']+size/2], fill=val)
            else:
                draw.line([(p1['x'], p1['y']), (p2['x'], p2['y'])], fill=val, width=size)
        else:
            # brush/eraser (connected path)
            if len(pts) == 1:
                p = pts[0]
                draw.ellipse([p['x']-size/2, p['y']-size/2, p['x']+size/2, p['y']+size/2], fill=val)
            else:
                for p in pts:
                    draw.ellipse([p['x']-size/2, p['y']-size/2, p['x']+size/2, p['y']+size/2], fill=val)
                draw.line([(p['x'], p['y']) for p in pts], fill=val, width=size)

    return np.array(img, dtype=np.float32) / 255.0

def get_raw_occupancy(yaml_path: Path) -> tuple[np.ndarray, dict]:
    with open(yaml_path) as f:
        cfg = yaml.safe_load(f)
    image_file = cfg.get("image", "map.pgm")
    pgm_path = yaml_path.parent / image_file
    if not pgm_path.exists():
        raise FileNotFoundError(f"PGM file not found at {pgm_path}")

    resolution: float = float(cfg.get("resolution", 0.05))
    origin: list      = cfg.get("origin", [0.0, 0.0, 0.0])
    negate: bool      = bool(cfg.get("negate", 0))

    img = Image.open(str(pgm_path)).convert("L")
    arr = np.array(img, dtype=np.float32) / 255.0
    if negate: arr = 1.0 - arr
    occ = 1.0 - arr
    return occ, {"resolution": resolution, "origin": origin, "width": img.width, "height": img.height}

def morph_dilate(arr: np.ndarray, iterations: int = 1) -> np.ndarray:
    """Binary dilation via PIL MaxFilter — C-speed, no edge wraparound."""
    if iterations <= 0: return arr
    img = Image.fromarray((arr * 255).astype(np.uint8), mode='L')
    for _ in range(iterations):
        img = img.filter(ImageFilter.MaxFilter(3))
    return np.array(img, dtype=np.float32) / 255.0

def morph_erode(arr: np.ndarray, iterations: int = 1) -> np.ndarray:
    """Binary erosion via PIL MinFilter — C-speed, no edge wraparound."""
    if iterations <= 0: return arr
    img = Image.fromarray((arr * 255).astype(np.uint8), mode='L')
    for _ in range(iterations):
        img = img.filter(ImageFilter.MinFilter(3))
    return np.array(img, dtype=np.float32) / 255.0

def process(
    yaml_path: Path,
    floor_id: int,
    out_dir: Path,
    downsample: int,
    occupied_thresh: float = 0.65,
    free_thresh: float = 0.25,
    denoise_iterations: int = 1,
    thickening_iterations: int = 1,
    edits: list = None,
    structural: dict = None,
) -> tuple[Path, dict]:
    occ, meta = get_raw_occupancy(yaml_path)

    # ── Binary Extraction ──
    # Everything below free_thresh is Navigable (1), everything else is Obstacle (0)
    # This automatically includes Unknown areas as Obstacles.
    free_mask = (occ < free_thresh).astype(np.float32)

    # Clean the navigable space
    free_mask = morph_erode(free_mask, iterations=denoise_iterations)
    free_mask = morph_dilate(free_mask, iterations=denoise_iterations)

    # Thickening the obstacles (by eroding the free space)
    free_mask = morph_erode(free_mask, iterations=thickening_iterations)

    # Apply Manual Edits
    if edits:
        free_mask = apply_edits(free_mask, edits)

    # ── Downsample ──
    height_px, width_px = free_mask.shape
    cols, rows = width_px // downsample, height_px // downsample
    trimmed = free_mask[:rows * downsample, :cols * downsample]
    tiles = trimmed.reshape(rows, downsample, cols, downsample).transpose(0, 2, 1, 3).reshape(rows, cols, downsample * downsample)
    
    # Conservative navigability: a tile is navigable only if almost all its pixels are navigable.
    # This prevents thin walls (obstacles) from being "swallowed" by the majority rule.
    nav_threshold = downsample * downsample * 0.9 
    final_grid = (tiles.sum(axis=2) >= nav_threshold).astype(np.uint8)

    # ── Save ──
    floor_dir = out_dir / f"floor_{floor_id}"
    floor_dir.mkdir(parents=True, exist_ok=True)

    with open(floor_dir / "floor_map.bin", "wb") as f:
        f.write(final_grid.tobytes())

    # Visual preview (1=White Floor, 0=Clinical Blue Walls)
    vis = np.full((final_grid.shape[0], final_grid.shape[1], 3), 178, dtype=np.uint8)
    vis[final_grid == 1] = [255, 255, 255]
    Image.fromarray(vis).save(floor_dir / "floor_preview.png")

    # Obstacles PNG — obstacle pixels opaque dark, free space fully transparent.
    # Used by the live dashboard viewer (Option A rendering).
    rgba = np.zeros((final_grid.shape[0], final_grid.shape[1], 4), dtype=np.uint8)
    rgba[final_grid == 0] = [20, 20, 28, 255]   # #14141C opaque
    Image.fromarray(rgba, "RGBA").save(floor_dir / "floor_map_obstacles.png")

    ann_path = floor_dir / "annotations.json"
    if ann_path.exists():
        with open(ann_path) as f: annotations = json.load(f)
    else:
        annotations = {"floor": floor_id, "rooms": [], "elevators": [], "chargingDocks": []}

    annotations["map"] = {
        "resolution": meta["resolution"], "origin": meta["origin"],
        "widthPixels": width_px, "heightPixels": height_px,
        "cols": cols, "rows": rows, "downsample": downsample
    }
    if structural is not None:
        annotations["structural"] = structural
    with open(ann_path, "w") as f: json.dump(annotations, f, indent=2)
    return ann_path, annotations["map"]
