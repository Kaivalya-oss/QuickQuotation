"""Showroom tables: quotations (edited in place, with a version for conflict detection), their priced options,
and the append-only history: audit events (hash-chained per quotation), milestone snapshots, stored PDFs."""
import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, Sequence,
                        SmallInteger, String, Text, UniqueConstraint)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from qq.showroom_db.catalogue import MONEY, money
from qq.showroom_db.models import ShowroomBase, created, pk, updated

QUOTATION_NUMBER_SEQ = Sequence("quotation_number_seq", metadata=ShowroomBase.metadata)

STATUSES = ("DRAFT", "ISSUED", "SENT", "ACCEPTED", "REJECTED", "EXPIRED", "CANCELLED")


class Quotation(ShowroomBase):
    __tablename__ = "quotations"
    __table_args__ = (
        CheckConstraint(f"status IN {STATUSES}", name="ck_quotation_status"),
        CheckConstraint("payment_mode IN ('CASH','FINANCE')", name="ck_quotation_payment_mode"),
        Index("idx_quotations_customer", "customer_id"),
        Index("idx_quotations_creator", "created_by_membership_id", "created_at"),
        Index("idx_quotations_status", "status"),
    )
    id: Mapped[uuid.UUID] = pk()
    quotation_number: Mapped[str] = mapped_column(String(30), unique=True, nullable=False)
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.id"), nullable=False)
    created_by_membership_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, server_default="DRAFT")
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    current_audit_sequence: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    payment_mode: Mapped[str] = mapped_column(String(20), nullable=False, server_default="CASH")
    notes: Mapped[str | None] = mapped_column(Text)
    valid_until: Mapped[date | None] = mapped_column(Date)
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accepted_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    accepted_at_version: Mapped[int | None] = mapped_column(Integer)
    accepted_document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("quotation_documents.id", ondelete="SET NULL", use_alter=True, name="fk_quotations_accepted_doc"))
    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = updated()


class QuotationOption(ShowroomBase):
    """One priced vehicle. Position 1 is the main vehicle, position 2 the comparison. All prices are copied in
    when the option is priced, so later catalogue changes never alter an existing quotation."""
    __tablename__ = "quotation_options"
    __table_args__ = (UniqueConstraint("quotation_id", "position", name="uq_quotation_option_position"),
                      CheckConstraint("position IN (1, 2)", name="ck_quotation_option_position"),
                      CheckConstraint("government_discount_type IN ('AMOUNT','PERCENTAGE')", name="ck_gov_disc_type"),
                      CheckConstraint("company_discount_type IN ('AMOUNT','PERCENTAGE')", name="ck_co_disc_type"))
    id: Mapped[uuid.UUID] = pk()
    quotation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("quotations.id", ondelete="CASCADE"), nullable=False)
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    variant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("variants.id"), nullable=False)
    vehicle_label: Mapped[str] = mapped_column(String(320), nullable=False)
    ex_showroom_price: Mapped[Decimal] = money()
    insurance_price: Mapped[Decimal] = money()
    rto_price: Mapped[Decimal] = money()
    other_charges: Mapped[Decimal] = money()
    accessories_total: Mapped[Decimal] = money()
    custom_items_total: Mapped[Decimal] = money()
    on_road_price: Mapped[Decimal] = money()
    offer_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    offer_title: Mapped[str | None] = mapped_column(String(150))
    offer_discount: Mapped[Decimal] = money()
    government_discount_type: Mapped[str] = mapped_column(String(12), nullable=False, server_default="AMOUNT")
    government_discount_value: Mapped[Decimal] = money()
    government_discount: Mapped[Decimal] = money()
    company_discount_type: Mapped[str] = mapped_column(String(12), nullable=False, server_default="AMOUNT")
    company_discount_value: Mapped[Decimal] = money()
    company_discount: Mapped[Decimal] = money()
    total_discount: Mapped[Decimal] = money()
    final_price: Mapped[Decimal] = money()


class QuotationOptionItem(ShowroomBase):
    __tablename__ = "quotation_option_items"
    __table_args__ = (CheckConstraint("kind IN ('ACCESSORY','CUSTOM')", name="ck_option_item_kind"),
                      CheckConstraint("amount >= 0", name="ck_option_item_amount"))
    id: Mapped[uuid.UUID] = pk()
    option_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("quotation_options.id", ondelete="CASCADE"), nullable=False,
                                                 index=True)
    kind: Mapped[str] = mapped_column(String(12), nullable=False)
    accessory_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    label: Mapped[str] = mapped_column(String(150), nullable=False)
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)


class QuotationAuditEvent(ShowroomBase):
    """Append-only. event_hash chains each event to the previous one for the same quotation. Commercial data
    is hashed; identifying customer details sit in identifying_data, outside the hash, so they can be redacted
    on erasure without breaking the chain."""
    __tablename__ = "quotation_audit_events"
    __table_args__ = (UniqueConstraint("quotation_id", "sequence_number", name="uq_quotation_audit_seq"),
                      CheckConstraint("source IN ('WEB_UI','API','BACKGROUND_WORKER','INTEGRATION')",
                                      name="ck_audit_source"),
                      Index("idx_quote_audit_quote", "quotation_id", "created_at"))
    id: Mapped[uuid.UUID] = pk()
    quotation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("quotations.id", ondelete="CASCADE"), nullable=False)
    sequence_number: Mapped[int] = mapped_column(BigInteger, nullable=False)
    actor_membership_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    actor_role: Mapped[str] = mapped_column(String(30), nullable=False)
    operation_type: Mapped[str] = mapped_column(String(40), nullable=False)
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.id"), nullable=False)
    commercial_data: Mapped[dict] = mapped_column(JSONB, nullable=False)
    identifying_data: Mapped[dict | None] = mapped_column(JSONB)
    change_reason: Mapped[str | None] = mapped_column(Text)
    is_post_acceptance: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    source: Mapped[str] = mapped_column(String(30), nullable=False, default="API")
    previous_event_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    event_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    # Set when a deleted customer's notes were removed: protects what is left, since event_hash covers the original.
    redacted_hash: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = created()


class QuotationStateSnapshot(ShowroomBase):
    """Append-only. The full commercial state frozen at a milestone (issue, send, acceptance)."""
    __tablename__ = "quotation_state_snapshots"
    __table_args__ = (UniqueConstraint("quotation_id", "quotation_version", "trigger_event",
                                       name="uq_quotation_snapshot_ver"),
                      Index("idx_quote_snapshots_quote", "quotation_id", "created_at"))
    id: Mapped[uuid.UUID] = pk()
    quotation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("quotations.id", ondelete="CASCADE"), nullable=False)
    quotation_version: Mapped[int] = mapped_column(Integer, nullable=False)
    as_of_audit_sequence_number: Mapped[int] = mapped_column(BigInteger, nullable=False)
    trigger_event: Mapped[str] = mapped_column(String(40), nullable=False)
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.id"), nullable=False)
    commercial_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    identifying_snapshot: Mapped[dict | None] = mapped_column(JSONB)
    snapshot_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    redacted_hash: Mapped[str | None] = mapped_column(String(64))
    captured_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = created()


class QuotationDocument(ShowroomBase):
    """Append-only. A generated PDF exactly as stored; regenerating makes a new row, never overwrites."""
    __tablename__ = "quotation_documents"
    __table_args__ = (CheckConstraint("generation_source IN ('MANUAL_PRINT','WHATSAPP_DISPATCH','EMAIL_DISPATCH')",
                                      name="ck_document_source"),
                      Index("idx_quote_documents_quote", "quotation_id", "generated_at"))
    id: Mapped[uuid.UUID] = pk()
    quotation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("quotations.id", ondelete="CASCADE"), nullable=False)
    snapshot_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("quotation_state_snapshots.id",
                                                                     ondelete="SET NULL"))
    quotation_version: Mapped[int] = mapped_column(Integer, nullable=False)
    pdf_object_key: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    generated_at: Mapped[datetime] = created()
    generated_by_membership_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    generation_source: Mapped[str] = mapped_column(String(30), nullable=False)


APPEND_ONLY = ["quotation_audit_events", "quotation_state_snapshots", "quotation_documents"]
