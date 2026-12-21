"""Showroom tables: the durable outbound message queue (email and WhatsApp) and delivery history.

The quotation's status and a message's delivery status are separate (ARCHITECTURE §5): a message moving to
COMPLETED is what marks an ISSUED quotation as SENT, never the other way round.
"""
import uuid
from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, SmallInteger, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from qq.showroom_db.models import ShowroomBase, created, pk, updated

CHANNELS = ("EMAIL", "WHATSAPP")
STATUSES = ("PENDING", "PROCESSING", "COMPLETED", "RETRYABLE", "UNKNOWN_OUTCOME", "DEAD_LETTER",
            "CANCELLED")  # an automatic reminder that stopped being wanted before it was sent
IN_FLIGHT = ("PENDING", "PROCESSING", "RETRYABLE", "UNKNOWN_OUTCOME")


class OutboundMessage(ShowroomBase):
    __tablename__ = "outbound_messages"
    __table_args__ = (
        UniqueConstraint("quotation_id", "channel", "idempotency_key", name="uq_outbound_idempotency"),
        CheckConstraint(f"channel IN {CHANNELS}", name="ck_outbound_channel"),
        CheckConstraint(f"status IN {STATUSES}", name="ck_outbound_status"),
        CheckConstraint("""(kind = 'QUOTATION' AND quotation_id IS NOT NULL AND quotation_version IS NOT NULL
         AND sent_by_membership_id IS NOT NULL)
        OR (kind = 'QUOTATION_EXPIRING' AND quotation_id IS NOT NULL)
        OR (kind = 'TEST_RIDE' AND test_ride_id IS NOT NULL)""", name="ck_outbound_kind"),
        Index("uq_outbound_reminder", "idempotency_key", unique=True, postgresql_where=text("kind <> 'QUOTATION'")),
        CheckConstraint("status <> 'COMPLETED' OR dispatched_at IS NOT NULL", name="ck_outbound_completed"),
        Index("idx_outbound_queue", "status", "next_retry_at", postgresql_where=text(
            "status IN ('PENDING','RETRYABLE')")),
        Index("idx_outbound_usage", "channel", "period_key", "status"),
        Index("idx_outbound_credit", "status", postgresql_where=text("uses_credit")),
        Index("idx_outbound_quotation", "quotation_id", "created_at"),
    )
    id: Mapped[uuid.UUID] = pk()
    # QUOTATION = a person sent it; the other kinds are automatic reminders (messaging/reminders.py).
    kind: Mapped[str] = mapped_column(String(20), nullable=False, server_default="QUOTATION")
    channel: Mapped[str] = mapped_column(String(10), nullable=False)
    quotation_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("quotations.id", ondelete="CASCADE"))
    test_ride_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("test_rides.id", ondelete="CASCADE", name="fk_outbound_test_ride"))
    document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("quotation_documents.id", ondelete="SET NULL"))
    quotation_version: Mapped[int | None] = mapped_column(Integer)
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.id"), nullable=False)
    sent_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    recipient: Mapped[str] = mapped_column(String(255), nullable=False)  # email address or E.164 phone
    recipient_name: Mapped[str] = mapped_column(String(150), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False)
    # Paid for with a credit, because the month's allowance was used up (control/credits.py).
    uses_credit: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))
    template: Mapped[str] = mapped_column(String(100), nullable=False)
    parameters: Mapped[dict] = mapped_column(JSONB, nullable=False)
    period_key: Mapped[str] = mapped_column(String(7), nullable=False)  # IST month the send counts against
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="PENDING")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="5")
    lease_token: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    leased_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    unknown_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    provider_message_id: Mapped[str | None] = mapped_column(String(200), unique=True)
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(60))
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = updated()


class MessageStatusHistory(ShowroomBase):
    """Append-only: every status a message passes through, with the provider's timestamp when there is one."""
    __tablename__ = "message_status_history"
    id: Mapped[uuid.UUID] = pk()
    message_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("outbound_messages.id", ondelete="CASCADE"),
                                                  nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    detail: Mapped[str | None] = mapped_column(Text)
    provider_timestamp: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    raw_payload: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = created()


class CustomerReminderSettings(ShowroomBase):
    """One row (id = 1). Nothing is sent to customers automatically until a manager switches it on."""
    __tablename__ = "customer_reminder_settings"
    __table_args__ = (CheckConstraint("id = 1", name="ck_customer_reminders_single_row"),
                      CheckConstraint("quotation_days BETWEEN 1 AND 7", name="ck_customer_reminders_days"))
    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, server_default=text("1"))
    quotations: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))
    quotation_days: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("2"))
    test_rides: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))
    updated_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    updated_at: Mapped[datetime] = updated()


APPEND_ONLY = ["message_status_history"]
