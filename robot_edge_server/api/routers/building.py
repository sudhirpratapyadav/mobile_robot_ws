"""
Building config API — map annotations, floor maps, and map processing.
Supports 2-state Binary extraction: Navigable vs Obstacle.
"""
import io
import json
from pathlib import Path
import numpy as np
from fastapi import APIRouter, HTTPException, Header, UploadFile, File, Form
from fastapi.responses import StreamingResponse, FileResponse, Response
from PIL import Image
from sqlalchemy import select

from api.services.auth_service import verify_token
from api.services.building_service import building_path
from db.database import SessionLocal
from db.models import DbUser
from services.map_processing import (
    process as process_map_files,
    get_raw_occupancy,
    morph_dilate,
    morph_erode,
    apply_edits
)
from services.zone_detection import detect_zones as _detect_zones

router = APIRouter(prefix="/api/building", tags=["building"])

def _floor_dir(floor_id: int):
    return building_path() / f"floor_{floor_id}"

async def _require_admin(authorization: str | None) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing Authorization header")
    user_id = verify_token(authorization[len("Bearer "):])
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    async with SessionLocal() as db:
        result = await db.execute(select(DbUser).where(DbUser.id == user_id))
        user = result.scalar_one_or_none()
    if not user or user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin role required")
    return user_id

@router.get("/manifest")
async def get_manifest():
    path = building_path() / "manifest.json"
    if not path.exists():
        raise HTTPException(status_code=404, detail="Building manifest not found")
    with open(path) as f:
        return json.load(f)

@router.get("/floor/{floor_id}/annotations")
async def get_floor_annotations(floor_id: int):
    path = _floor_dir(floor_id) / "annotations.json"
    if not path.exists():
        return {"floor": floor_id, "rooms": [], "elevators": [], "chargingDocks": []}
    with open(path) as f:
        return json.load(f)

@router.put("/floor/{floor_id}/annotations")
async def put_floor_annotations(
    floor_id: int,
    body: dict,
    authorization: str | None = Header(default=None),
):
    await _require_admin(authorization)
    path = _floor_dir(floor_id) / "annotations.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        json.dump(body, f, indent=2)
    return {"status": "saved"}

@router.get("/floor/{floor_id}/map.bin")
async def get_floor_map_bin(floor_id: int):
    path = _floor_dir(floor_id) / "floor_map.bin"
    if not path.exists():
        raise HTTPException(status_code=404, detail="Binary map not found")
    return FileResponse(path, media_type="application/octet-stream")

@router.get("/floor/{floor_id}/preview.png")
async def get_floor_preview(floor_id: int):
    path = _floor_dir(floor_id) / "floor_preview.png"
    if not path.exists():
        raise HTTPException(status_code=404, detail="Map preview not found")
    return FileResponse(path, media_type="image/png")

@router.get("/floor/{floor_id}/map_obstacles.png")
async def get_floor_map_obstacles(floor_id: int):
    path = _floor_dir(floor_id) / "floor_map_obstacles.png"
    if not path.exists():
        raise HTTPException(status_code=404, detail="Obstacles map not found — re-process the map in Map Studio to generate it")
    return FileResponse(path, media_type="image/png")

@router.post("/floor/{floor_id}/upload_yaml")
async def upload_floor_yaml(
    floor_id: int,
    yaml_file: UploadFile = File(...),
    authorization: str | None = Header(default=None),
):
    await _require_admin(authorization)
    floor_dir = _floor_dir(floor_id)
    floor_dir.mkdir(parents=True, exist_ok=True)
    content = await yaml_file.read()
    with open(floor_dir / "map.yaml", "wb") as f: f.write(content)
    return {"status": "uploaded"}

@router.post("/process_map")
async def process_map(
    floor_id: int = Form(...),
    downsample: int = Form(1),
    occupied_thresh: float = Form(0.65),
    free_thresh: float = Form(0.25),
    denoise_iterations: int = Form(1),
    thickening_iterations: int = Form(1),
    edits: str = Form("[]"),
    structural: str = Form("{}"),
    authorization: str | None = Header(default=None),
):
    await _require_admin(authorization)
    yaml_path = _floor_dir(floor_id) / "map.yaml"
    if not yaml_path.exists():
        raise HTTPException(status_code=404, detail="YAML missing")
    try:
        edit_list = json.loads(edits)
        structural_dict = json.loads(structural) or None
        _, map_meta = process_map_files(
            yaml_path = yaml_path, floor_id = floor_id, out_dir = building_path(),
            downsample = downsample, occupied_thresh = occupied_thresh,
            free_thresh = free_thresh, denoise_iterations = denoise_iterations,
            thickening_iterations = thickening_iterations,
            edits = edit_list,
            structural = structural_dict,
        )
        return {"status": "processed", "map": map_meta}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
@router.post("/floor/{floor_id}/detect_zones")
async def detect_floor_zones(
    floor_id: int,
    body: dict,
    authorization: str | None = Header(default=None),
):
    await _require_admin(authorization)
    try:
        zones = _detect_zones(
            floor_id           = floor_id,
            out_dir            = building_path(),
            min_area_m2        = float(body.get("min_area_m2",        2.0)),
            max_area_m2        = float(body.get("max_area_m2",      100.0)),
            separation_erosion_m = float(body.get("separation_erosion_m", 0.5)),
            simplify_epsilon_m = float(body.get("simplify_epsilon_m",   0.3)),
        )
        return {"zones": zones, "count": len(zones)}
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/pipeline_preview")
async def pipeline_preview(
    floor_id: int = Form(...),
    stage: str = Form(...),
    downsample: int = Form(1),
    occupied_thresh: float = Form(0.65),
    free_thresh: float = Form(0.25),
    denoise_iterations: int = Form(1),
    thickening_iterations: int = Form(1),
    edits: str = Form("[]"),
    authorization: str | None = Header(default=None),
):
    await _require_admin(authorization)
    yaml_path = _floor_dir(floor_id) / "map.yaml"
    if not yaml_path.exists(): raise HTTPException(status_code=404, detail="Upload YAML first")

    occ, _ = get_raw_occupancy(yaml_path)

    # ── Binary Logic ──
    free_mask = (occ < free_thresh).astype(np.float32)

    if stage in ['denoise', 'thicken', 'manual', 'resolution']:
        free_mask = morph_erode(free_mask, iterations=denoise_iterations)
        free_mask = morph_dilate(free_mask, iterations=denoise_iterations)

    if stage in ['thicken', 'manual', 'resolution']:
        free_mask = morph_erode(free_mask, iterations=thickening_iterations)

    # Apply Manual Edits (available from 'manual' stage onwards)
    if stage in ['manual', 'resolution']:
        try:
            edit_list = json.loads(edits)
            free_mask = apply_edits(free_mask, edit_list)
        except: pass

    # ── Downsample for accuracy (only in final stage) ──
    # If in 'resolution' stage, show the effect of downsampling.
    # Otherwise, show high-res preview for better editing.
    active_downsample = downsample if stage == 'resolution' else 1

    if active_downsample > 1:
        height_px, width_px = free_mask.shape
        cols, rows = width_px // active_downsample, height_px // active_downsample
        trimmed = free_mask[:rows * active_downsample, :cols * active_downsample]
        tiles = trimmed.reshape(rows, active_downsample, cols, active_downsample).transpose(0, 2, 1, 3).reshape(rows, cols, active_downsample * active_downsample)
        nav_thresh = active_downsample * active_downsample * 0.9
        final_grid = (tiles.sum(axis=2) >= nav_thresh).astype(np.uint8)
    else:
        final_grid = (free_mask > 0.5).astype(np.uint8)
    # Visual (Blue-Grey background, White floor)
    vis = np.full((final_grid.shape[0], final_grid.shape[1], 3), 178, dtype=np.uint8) # clinical-400
    vis[final_grid == 1] = [255, 255, 255]
    
    img = Image.fromarray(vis)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return Response(content=buf.getvalue(), media_type="image/png")
