"""Showroom tables: quotation branding (one row) and uploaded files (logos and banners)."""
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Integer, Numeric, SmallInteger, String, Text, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from qq.showroom_db.models import ShowroomBase, created, pk, updated

# PROVISIONAL (needs product-owner approval): the specs name "standard PDF templates" for Basic but not which.
PRESETS = ("STANDARD", "MINIMAL", "BOLD", "PRICE_FIRST", "PHONE", "DEALER")


class UploadedFile(ShowroomBase):
    __tablename__ = "uploaded_files"
    __table_args__ = (CheckConstraint("kind IN ('LOGO', 'BANNER')", name="ck_uploaded_files_kind"),)
    id: Mapped[uuid.UUID] = pk()
    kind: Mapped[str] = mapped_column(String(12), nullable=False)
    content_type: Mapped[str] = mapped_column(String(60), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    width: Mapped[int] = mapped_column(Integer, nullable=False)
    height: Mapped[int] = mapped_column(Integer, nullable=False)
    object_key: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    uploaded_by_membership_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = created()


class ShowroomBranding(ShowroomBase):
    """How quotation PDFs look. A single row (id = 1). Changes apply to PDFs generated afterwards; stored PDFs
    are never re-rendered."""
    __tablename__ = "showroom_branding"
    __table_args__ = (CheckConstraint("id = 1", name="ck_showroom_branding_single_row"),
                      CheckConstraint(f"preset IN {PRESETS}", name="ck_showroom_branding_preset"),
                      CheckConstraint("booking_amount > 0", name="ck_showroom_branding_booking"),
                      CheckConstraint("accent_color ~ '^#[0-9a-f]{6}$'", name="ck_showroom_branding_colour"))
    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, server_default=text("1"))
    preset: Mapped[str] = mapped_column(String(12), nullable=False, server_default="STANDARD")
    # Basic (standard templates and basic branding)
    display_name: Mapped[str | None] = mapped_column(String(120))
    accent_color: Mapped[str] = mapped_column(String(7), nullable=False, server_default="#1f4e79")
    logo_file_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("uploaded_files.id", ondelete="SET NULL"))
    show_logo: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
    contact_phone: Mapped[str | None] = mapped_column(String(30))
    contact_email: Mapped[str | None] = mapped_column(String(255))
    terms: Mapped[str | None] = mapped_column(Text)
    # Advanced branding (pdf.advanced_branding)
    footer_text: Mapped[str | None] = mapped_column(Text)
    show_signature: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))
    signature_label: Mapped[str | None] = mapped_column(String(80))
    # The Dealer design's extras, also advanced branding
    banner_file_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("uploaded_files.id", ondelete="SET NULL", name="fk_showroom_branding_banner"))
    social_instagram: Mapped[str | None] = mapped_column(String(30))
    social_facebook: Mapped[str | None] = mapped_column(String(60))
    # Where customers pay the showroom. Only the Owner changes these (PUT /pdf-settings/payment).
    bank_name: Mapped[str | None] = mapped_column(String(80))
    bank_account_name: Mapped[str | None] = mapped_column(String(120))
    bank_account_number: Mapped[str | None] = mapped_column(String(18))
    bank_ifsc: Mapped[str | None] = mapped_column(String(11))
    upi_id: Mapped[str | None] = mapped_column(String(100))
    booking_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    updated_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = updated()
