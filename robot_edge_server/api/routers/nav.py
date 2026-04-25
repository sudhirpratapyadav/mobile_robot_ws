"""Nav2 navigation REST endpoints."""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ros_adapter.actions import navigate_to, cancel_navigation

router = APIRouter(prefix="/nav", tags=["nav"])


class NavGoRequest(BaseModel):
    x: float
    y: float
    theta: float = 0.0


@router.post("/go")
async def nav_go(req: NavGoRequest):
    accepted = await navigate_to(req.x, req.y, req.theta)
    if not accepted:
        raise HTTPException(status_code=503, detail="Nav2 goal rejected or server unavailable")
    return {"accepted": True}


@router.post("/cancel")
async def nav_cancel():
    ok = await cancel_navigation()
    return {"cancelled": ok}
