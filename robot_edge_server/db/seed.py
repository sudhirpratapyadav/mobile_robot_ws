"""Seed default admin users on first run."""
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from db.models import DbUser
from api.services.auth_service import hash_pin


async def seed_users(db: AsyncSession):
    if (await db.execute(select(DbUser))).scalars().first() is not None:
        return
    for u in [
        DbUser(id=str(uuid.uuid4()), name="Admin",       role="admin",           pin_hash=hash_pin("1234")),
        DbUser(id=str(uuid.uuid4()), name="Nurse Alice", role="dispatcher",      pin_hash=hash_pin("2222")),
        DbUser(id=str(uuid.uuid4()), name="Nurse Bob",   role="receiving_staff", pin_hash=hash_pin("3333")),
    ]:
        db.add(u)
    await db.commit()
