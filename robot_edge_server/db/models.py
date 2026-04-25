"""SQLAlchemy ORM models."""
from datetime import datetime, timezone
from sqlalchemy import String, Integer, Float, Boolean, Text, DateTime, JSON
from sqlalchemy.orm import Mapped, mapped_column
from db.database import Base


class DbUser(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    role: Mapped[str] = mapped_column(String, nullable=False)  # admin|dispatcher|receiving_staff
    pin_hash: Mapped[str] = mapped_column(String, nullable=False)
    badge_qr: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class DbTask(Base):
    __tablename__ = "tasks"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    # 'navigate' (direct to destination) | 'delivery' (pickup → destination)
    task_type: Mapped[str] = mapped_column(String, default="navigate")
    payload_type: Mapped[str] = mapped_column(String, nullable=False)
    payload_notes: Mapped[str] = mapped_column(Text, default="")
    # Pickup location — only set for delivery tasks
    pickup_floor: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pickup_room: Mapped[str | None] = mapped_column(String, nullable=True)
    pickup_label: Mapped[str | None] = mapped_column(String, nullable=True)
    pickup_map_x: Mapped[float | None] = mapped_column(Float, nullable=True)
    pickup_map_y: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Destination
    destination_floor: Mapped[int] = mapped_column(Integer, nullable=False)
    destination_room: Mapped[str] = mapped_column(String, nullable=False)
    destination_label: Mapped[str] = mapped_column(String, nullable=False)
    destination_map_x: Mapped[float] = mapped_column(Float, nullable=False)
    destination_map_y: Mapped[float] = mapped_column(Float, nullable=False)
    destination_map_theta: Mapped[float] = mapped_column(Float, default=0.0)
    priority: Mapped[str] = mapped_column(String, default="normal")
    # Statuses: pending → in_progress → waiting_pickup → in_transit → waiting_handoff → completed/failed/aborted
    status: Mapped[str] = mapped_column(String, default="pending")
    dispatched_by: Mapped[str] = mapped_column(String, nullable=False)
    dispatched_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    received_by: Mapped[str | None] = mapped_column(String, nullable=True)
    path: Mapped[list | None] = mapped_column(JSON, nullable=True)
    synced_to_cloud: Mapped[bool] = mapped_column(Boolean, default=False)


class DbAuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_type: Mapped[str] = mapped_column(String, nullable=False)
    user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    task_id: Mapped[str | None] = mapped_column(String, nullable=True)
    details: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
    synced_to_cloud: Mapped[bool] = mapped_column(Boolean, default=False)


