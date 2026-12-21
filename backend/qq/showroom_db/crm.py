"""Showroom tables: leads, follow-ups, test rides and their shared, append-only activity history."""
import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from qq.showroom_db.models import ShowroomBase, created, pk, updated

# Approved by the product owner (2026-11-30): the five statuses of API_CONTRACT §3.4. Transition rules live in
# qq/showroom/leads.py (LEAD_TRANSITIONS).
LEAD_STATUSES = ("NEW", "CONTACTED", "TEST_RIDE", "BOOKED", "LOST")
# How soon the customer needs the vehicle: within a week, within a month, later. Empty: not known.
URGENCIES = ("HOT", "WARM", "COLD")


class Lead(ShowroomBase):
    __tablename__ = "leads"
    __table_args__ = (
        CheckConstraint(f"status IN {LEAD_STATUSES}", name="ck_leads_status"),
        CheckConstraint(f"urgency IN {URGENCIES}", name="ck_leads_urgency"),
        Index("idx_leads_assignee_status", "assigned_to_membership_id", "status"),
        Index("idx_leads_customer", "customer_id"),
        Index("idx_leads_status_activity", "status", "last_activity_at"),
    )
    id: Mapped[uuid.UUID] = pk()
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.id"), nullable=False)
    created_by_membership_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    assigned_to_membership_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="NEW")
    source: Mapped[str | None] = mapped_column(String(60))
    urgency: Mapped[str | None] = mapped_column(String(4))
    interested_variant_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("variants.id"))
    notes: Mapped[str | None] = mapped_column(Text)
    lost_reason: Mapped[str | None] = mapped_column(Text)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_activity_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("clock_timestamp()"),
                                                       nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = updated()


class LeadQuotation(ShowroomBase):
    """Quotations linked to a lead (same customer). A link is never removed, so history stays complete."""
    __tablename__ = "lead_quotations"
    lead_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), primary_key=True)
    quotation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("quotations.id", ondelete="CASCADE"), primary_key=True,
                                                    index=True)
    linked_by_membership_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = created()


class CrmActivity(ShowroomBase):
    """Append-only history of everything that happens to a lead, follow-up or test ride. Changes are recorded
    as new rows; nothing here is ever updated or deleted (the runtime role has no UPDATE/DELETE on it)."""
    __tablename__ = "crm_activity"
    __table_args__ = (
        Index("idx_crm_activity_lead", "lead_id", "created_at"),
        Index("idx_crm_activity_subject", "subject_type", "subject_id", "created_at"),
        CheckConstraint("subject_type IN ('LEAD','FOLLOW_UP','TEST_RIDE')", name="ck_crm_activity_subject"),
    )
    id: Mapped[uuid.UUID] = pk()
    lead_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"))
    subject_type: Mapped[str] = mapped_column(String(12), nullable=False)
    subject_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    actor_membership_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))  # NULL = system job
    details: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = created()


APPEND_ONLY = ["crm_activity"]


FOLLOW_UP_TYPES = ("CALL", "VISIT", "WHATSAPP", "EMAIL")  # a record of contact made by staff; nothing is sent
# RESCHEDULED is an addition to the documented list: a rescheduled follow-up keeps its row (and history) and points
# to the new one, instead of having its time overwritten.
FOLLOW_UP_STATUSES = ("SCHEDULED", "COMPLETED", "CANCELLED", "MISSED", "RESCHEDULED")


class FollowUp(ShowroomBase):
    __tablename__ = "follow_ups"
    __table_args__ = (
        CheckConstraint(f"type IN {FOLLOW_UP_TYPES}", name="ck_follow_ups_type"),
        CheckConstraint(f"status IN {FOLLOW_UP_STATUSES}", name="ck_follow_ups_status"),
        CheckConstraint("status <> 'COMPLETED' OR (completed_at IS NOT NULL AND outcome IS NOT NULL)",
                        name="ck_follow_ups_completed"),
        CheckConstraint("status <> 'RESCHEDULED' OR rescheduled_to_id IS NOT NULL", name="ck_follow_ups_rescheduled"),
        Index("idx_follow_ups_due", "assigned_to_membership_id", "scheduled_at",
              postgresql_where=text("status = 'SCHEDULED'")),
        Index("idx_follow_ups_lead", "lead_id", "scheduled_at"),
    )
    id: Mapped[uuid.UUID] = pk()
    lead_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), nullable=False)
    # NULL = unassigned (its lead was unassigned, or its holder was deactivated); managers reassign it.
    assigned_to_membership_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_by_membership_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    type: Mapped[str] = mapped_column(String(12), nullable=False)
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False, server_default="SCHEDULED")
    notes: Mapped[str | None] = mapped_column(Text)
    outcome: Mapped[str | None] = mapped_column(Text)
    next_action: Mapped[str | None] = mapped_column(Text)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_reason: Mapped[str | None] = mapped_column(Text)
    rescheduled_from_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("follow_ups.id"), unique=True)
    rescheduled_to_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("follow_ups.id"), unique=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = updated()


TEST_RIDE_STATUSES = ("REQUESTED", "CONFIRMED", "COMPLETED", "CANCELLED")


class TestRide(ShowroomBase):
    """A scheduled test ride. Deliberately records no documents, deposit, liability or vehicle reservation: those
    policies aren't specified and need product-owner decisions."""
    __tablename__ = "test_rides"
    __test__ = False  # not a pytest test class
    __table_args__ = (
        CheckConstraint(f"status IN {TEST_RIDE_STATUSES}", name="ck_test_rides_status"),
        CheckConstraint("status <> 'COMPLETED' OR (completed_at IS NOT NULL AND outcome IS NOT NULL)",
                        name="ck_test_rides_completed"),
        Index("idx_test_rides_due", "assigned_to_membership_id", "scheduled_at",
              postgresql_where=text("status IN ('REQUESTED','CONFIRMED')")),
        Index("idx_test_rides_variant_time", "variant_id", "scheduled_at"),
        Index("idx_test_rides_customer", "customer_id"),
        Index("idx_test_rides_lead", "lead_id"),
    )
    id: Mapped[uuid.UUID] = pk()
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.id"), nullable=False)
    lead_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("leads.id", ondelete="SET NULL"))
    variant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("variants.id"), nullable=False)
    # NULL = unassigned (its lead was unassigned, or its holder was deactivated); managers reassign it.
    assigned_to_membership_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_by_membership_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False, server_default="REQUESTED")
    notes: Mapped[str | None] = mapped_column(Text)
    outcome: Mapped[str | None] = mapped_column(Text)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_reason: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = updated()


class Notification(ShowroomBase):
    """An in-app notification for one member. dedupe_key makes generation idempotent: the same event for the same
    person is stored once, however often a job or request produces it."""
    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint("recipient_membership_id", "dedupe_key", name="uq_notifications_dedupe"),
        Index("idx_notifications_inbox", "recipient_membership_id", "created_at"),
        Index("idx_notifications_unread", "recipient_membership_id", postgresql_where=text("read_at IS NULL")),
    )
    id: Mapped[uuid.UUID] = pk()
    recipient_membership_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    type: Mapped[str] = mapped_column(String(40), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str | None] = mapped_column(Text)
    link: Mapped[str | None] = mapped_column(String(200))
    subject_type: Mapped[str | None] = mapped_column(String(12))
    subject_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    dedupe_key: Mapped[str] = mapped_column(String(200), nullable=False)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created()
