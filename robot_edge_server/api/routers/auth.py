"""Auth REST endpoints — PIN and QR login."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from db.database import get_db
from api.services.auth_service import authenticate_pin, authenticate_qr, make_token, log_audit

router = APIRouter(prefix="/auth", tags=["auth"])


class PinLoginRequest(BaseModel):
    pin: str


class QrLoginRequest(BaseModel):
    qr_payload: str


class LoginResponse(BaseModel):
    token: str
    userId: str
    name: str
    role: str


@router.post("/pin", response_model=LoginResponse)
async def login_with_pin(req: PinLoginRequest, db: AsyncSession = Depends(get_db)):
    user = await authenticate_pin(db, req.pin)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid PIN")
    token = make_token(user.id)
    await log_audit(db, "login_pin", user_id=user.id)
    return LoginResponse(token=token, userId=user.id, name=user.name, role=user.role)


@router.post("/qr", response_model=LoginResponse)
async def login_with_qr(req: QrLoginRequest, db: AsyncSession = Depends(get_db)):
    user = await authenticate_qr(db, req.qr_payload)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid QR code")
    token = make_token(user.id)
    await log_audit(db, "login_qr", user_id=user.id)
    return LoginResponse(token=token, userId=user.id, name=user.name, role=user.role)
