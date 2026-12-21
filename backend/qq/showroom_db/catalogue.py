"""Showroom tables: customers, vehicle catalogue, offers and inventory."""
import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Numeric, String, Text,
                        UniqueConstraint, func, text)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from qq.showroom_db.models import ShowroomBase, created, pk, updated

MONEY = Numeric(12, 2)


def money(default: str | None = None) -> Mapped[Decimal]:
    kwargs = {"server_default": default} if default is not None else {}
    return mapped_column(MONEY, nullable=False, **kwargs)


class Customer(ShowroomBase):
    __tablename__ = "customers"
    __table_args__ = (Index("idx_customers_phone", "phone", postgresql_where=text("deleted_at IS NULL")),
                      Index("idx_customers_creator", "created_by_membership_id"))
    id: Mapped[uuid.UUID] = pk()
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    phone: Mapped[str] = mapped_column(String(30), nullable=False)  # E.164
    email: Mapped[str | None] = mapped_column(String(255))
    address: Mapped[str | None] = mapped_column(Text)
    city: Mapped[str | None] = mapped_column(String(100))
    notes: Mapped[str | None] = mapped_column(Text)
    created_by_membership_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    whatsapp_consent: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))
    consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consent_source: Mapped[str | None] = mapped_column(String(60))
    opted_out_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Automatic reminders by email: the token is in the "stop" link; off_by is CUSTOMER or STAFF.
    reminders_token: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, unique=True,
                                                       server_default=text("gen_random_uuid()"))
    reminders_off_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reminders_off_by: Mapped[str | None] = mapped_column(String(10))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Set when the details above were wiped, and when the quotation PDFs were deleted (showroom/customer_deletion.py).
    erased_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    files_erased_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = updated()


class Brand(ShowroomBase):
    __tablename__ = "brands"
    __table_args__ = (Index("uq_brands_name", func.lower(text("name")), unique=True),)
    id: Mapped[uuid.UUID] = pk()
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    created_at: Mapped[datetime] = created()


class VehicleModel(ShowroomBase):
    __tablename__ = "vehicle_models"
    __table_args__ = (Index("uq_models_brand_name", "brand_id", func.lower(text("name")), unique=True),)
    id: Mapped[uuid.UUID] = pk()
    brand_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("brands.id", ondelete="RESTRICT"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    category: Mapped[str | None] = mapped_column(String(50))
    created_at: Mapped[datetime] = created()


class Variant(ShowroomBase):
    __tablename__ = "variants"
    __table_args__ = (
        Index("uq_variants_model_name", "model_id", func.lower(text("name")), unique=True,
              postgresql_where=text("deleted_at IS NULL")),
        CheckConstraint("ex_showroom_price >= 0 AND insurance_price >= 0 AND rto_price >= 0 AND other_charges >= 0",
                        name="ck_variants_prices"),
    )
    id: Mapped[uuid.UUID] = pk()
    model_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("vehicle_models.id", ondelete="RESTRICT"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    fuel_type: Mapped[str | None] = mapped_column(String(30))
    colour: Mapped[str | None] = mapped_column(String(50))
    ex_showroom_price: Mapped[Decimal] = money()
    insurance_price: Mapped[Decimal] = money("0")
    rto_price: Mapped[Decimal] = money("0")
    other_charges: Mapped[Decimal] = money("0")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = updated()


class Accessory(ShowroomBase):
    __tablename__ = "accessories"
    __table_args__ = (CheckConstraint("price >= 0", name="ck_accessories_price"),)
    id: Mapped[uuid.UUID] = pk()
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    price: Mapped[Decimal] = money()
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
    created_at: Mapped[datetime] = created()


class VariantAccessory(ShowroomBase):
    __tablename__ = "variant_accessories"
    variant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("variants.id", ondelete="CASCADE"), primary_key=True)
    accessory_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accessories.id", ondelete="CASCADE"), primary_key=True)


class Offer(ShowroomBase):
    __tablename__ = "offers"
    __table_args__ = (CheckConstraint("type IN ('AMOUNT','PERCENTAGE')", name="ck_offers_type"),
                      CheckConstraint("value >= 0 AND (type = 'AMOUNT' OR value <= 100)", name="ck_offers_value"),
                      CheckConstraint("valid_to >= valid_from", name="ck_offers_dates"))
    id: Mapped[uuid.UUID] = pk()
    title: Mapped[str] = mapped_column(String(150), nullable=False)
    type: Mapped[str] = mapped_column(String(12), nullable=False)
    value: Mapped[Decimal] = money()
    valid_from: Mapped[date] = mapped_column(Date, nullable=False)
    valid_to: Mapped[date] = mapped_column(Date, nullable=False)
    applies_to_all: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
    created_at: Mapped[datetime] = created()


class OfferVariant(ShowroomBase):
    __tablename__ = "offer_variants"
    offer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("offers.id", ondelete="CASCADE"), primary_key=True)
    variant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("variants.id", ondelete="CASCADE"), primary_key=True)


class InventoryUnit(ShowroomBase):
    __tablename__ = "inventory_units"
    __table_args__ = (CheckConstraint("status IN ('AVAILABLE','RESERVED','SOLD')", name="ck_inventory_status"),
                      Index("idx_inventory_variant_status", "variant_id", "status"))
    id: Mapped[uuid.UUID] = pk()
    variant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("variants.id", ondelete="RESTRICT"), nullable=False)
    chassis_number: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    engine_number: Mapped[str | None] = mapped_column(String(100))
    colour: Mapped[str | None] = mapped_column(String(50))
    status: Mapped[str] = mapped_column(String(30), nullable=False, server_default="AVAILABLE")
    reserved_for_quotation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reserved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reserved_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    arrived_on: Mapped[date | None] = mapped_column(Date)  # None: not known
    sold_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sold_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = updated()
