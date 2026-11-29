"""Showroom tables: leads, follow-ups, test rides and their shared, append-only activity history."""
import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from qq.showroom_db.models import ShowroomBase, created, pk, updated

# PROVISIONAL (needs product-owner approval): the specs disagree on the status list (API_CONTRACT §3.4 lists five,
# the original contract and the existing frontend use eight). The eight-status superset is used so no frontend
# value is rejected. Transition rules live in qq/showroom/leads.py (LEAD_TRANSITIONS).
LEAD_STATUSES = ("NEW", "CONTACTED", "INTERESTED", "TEST_RIDE", "NEGOTIATION", "BOOKED", "PURCHASED", "LOST")


class Lead(ShowroomBase):
    __tablename__ = "leads"
    __table_args__ = (
        CheckConstraint(f"status IN {LEAD_STATUSES}", name="ck_leads_status"),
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
