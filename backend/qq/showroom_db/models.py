"""Tables inside each showroom's own database. The database is the tenant boundary: no tenant_id columns."""
import uuid
from datetime import datetime

from sqlalchemy import DateTime, Index, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class ShowroomBase(DeclarativeBase):
    # Fetch server-set columns (ids, timestamps) back with RETURNING, so no lazy load is needed later.
    __mapper_args__ = {"eager_defaults": True}


def pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))


def created() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp(), nullable=False)


def updated() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp(),
                         onupdate=func.clock_timestamp(), nullable=False)


class StaffProfile(ShowroomBase):
    """Display mirror of the showroom's members (names for joins and lists). Authorisation never reads it:
    the control-plane membership is authoritative."""
    __tablename__ = "staff_profiles"
    membership_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    email: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(String(30), nullable=False)
    is_active: Mapped[bool] = mapped_column(nullable=False, server_default=text("TRUE"))
    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = updated()


class ActivityLog(ShowroomBase):
    """Showroom-level audit. Append-only: the runtime role has no UPDATE or DELETE on it."""
    __tablename__ = "activity_log"
    __table_args__ = (Index("ix_activity_log_created", "created_at"),)
    id: Mapped[uuid.UUID] = pk()
    actor_membership_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    action: Mapped[str] = mapped_column(String(60), nullable=False)
    entity_type: Mapped[str | None] = mapped_column(String(40))
    entity_id: Mapped[str | None] = mapped_column(String(64))
    summary: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = created()


# Tables the runtime role may only INSERT into and SELECT from.
APPEND_ONLY = ["activity_log"]


def _register_all() -> None:
    """Imports every showroom table module so the metadata is complete (migrations, autogenerate)."""
    from qq.showroom_db import branding, catalogue, crm, messaging, quotations  # noqa: F401


_register_all()
