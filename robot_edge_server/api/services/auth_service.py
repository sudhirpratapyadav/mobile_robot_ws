"""
Auth business logic — JWT-like HMAC tokens, PIN/QR verification, audit logging.
No ROS imports. No FastAPI imports.
"""
import hashlib
import hmac
import os
import time
import uuid
from datetime import datetime, timedelta, timezone

import bcrypt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from db.models import DbUser, DbAuditLog

SECRET_KEY = os.environ.get("AUTH_SECRET", "change-me-in-production")
SESSION_MINUTES = int(os.environ.get("SESSION_MINUTES", "480"))  # 8 hours


def hash_pin(pin: str) -> str:
    return bcrypt.hashpw(pin.encode(), bcrypt.gensalt()).decode()


def verify_pin(pin: str, pin_hash: str) -> bool:
    return bcrypt.checkpw(pin.encode(), pin_hash.encode())


def make_token(user_id: str) -> str:
    """Simple HMAC token: userId.expiry.signature"""
    expiry = int((datetime.now(timezone.utc) + timedelta(minutes=SESSION_MINUTES)).timestamp())
    payload = f"{user_id}.{expiry}"
    sig = hmac.new(SECRET_KEY.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def verify_token(token: str) -> str | None:
    """Returns user_id if token is valid and not expired, else None."""
    try:
        parts = token.split(".")
        if len(parts) != 3:
            return None
        user_id, expiry_str, sig = parts
        payload = f"{user_id}.{expiry_str}"
        expected = hmac.new(SECRET_KEY.encode(), payload.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        if int(expiry_str) < int(time.time()):
            return None
        return user_id
    except Exception:
        return None


async def authenticate_pin(db: AsyncSession, pin: str) -> DbUser | None:
    result = await db.execute(select(DbUser).where(DbUser.active == True))
    for user in result.scalars().all():
        if verify_pin(pin, user.pin_hash):
            return user
    return None


async def authenticate_qr(db: AsyncSession, qr_payload: str) -> DbUser | None:
    result = await db.execute(
        select(DbUser).where(DbUser.badge_qr == qr_payload, DbUser.active == True)
    )
    return result.scalar_one_or_none()


async def log_audit(
    db: AsyncSession,
    event_type: str,
    user_id: str | None = None,
    task_id: str | None = None,
    details: dict | None = None,
):
    entry = DbAuditLog(
        event_type=event_type,
        user_id=user_id,
        task_id=task_id,
        details=details or {},
    )
    db.add(entry)
    await db.commit()
