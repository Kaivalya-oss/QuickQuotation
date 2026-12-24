"""Quotation PDF branding: settings, logo and banner upload, payment details, preview, and the presentation used when rendering.

Managed by Owners and Heads of Sales (ARCHITECTURE: both manage quotation templates), except the bank and UPI
details: customers send money there, so only an Owner changes them.

PROVISIONAL split (needs product-owner approval; the specs don't list which options are basic):
- Basic plan (pdf.standard_templates, CORE): preset, display name, one accent colour, logo, contact phone and
  email, terms text.
- Advanced branding (pdf.advanced_branding, Intermediate+): footer text and a signature block; in the Dealer design also
  a banner, social links, and bank details with a UPI QR code. (The Dealer design always has signature spaces.)
Advanced options can't be saved without the feature, and if a plan later loses it they stop being applied when
rendering (they're kept, so they come back on upgrade). Saved settings only affect PDFs generated afterwards.
"""
import hashlib
import io
import uuid
from datetime import datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, File, Response, UploadFile
from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator
from sqlalchemy import select

from qq.control.legal_identity import legal_identity_of
from qq.errors import AppError, forbidden, not_found, ok
from qq.showroom.context import MANAGERS, OWNER
from qq.showroom.deps import Ctx, business
from qq.showroom_db.branding import PRESETS, ShowroomBranding, UploadedFile
from qq.storage import object_store
from qq.types import Text

router = APIRouter(prefix="/pdf-settings", tags=["pdf-settings"])

PRESET_COLOURS = {"STANDARD": "#1f4e79", "MINIMAL": "#333333", "BOLD": "#b22222", "PRICE_FIRST": "#0f6e56",
                  "PHONE": "#1f4e79", "DEALER": "#b3202a"}
BASIC = ("preset", "display_name", "accent_color", "logo_file_id", "show_logo", "contact_phone", "contact_email",
         "terms")
ADVANCED_DEFAULTS = {"footer_text": None, "show_signature": False, "signature_label": None, "banner_file_id": None,
                     "social_instagram": None, "social_facebook": None}
PAYMENT = ("bank_name", "bank_account_name", "bank_account_number", "bank_ifsc", "upi_id", "booking_amount")
MAX_LOGO_BYTES = 1_000_000
MAX_BANNER_BYTES = 5_000_000
MAX_LOGO_SIDE = 4000


class SettingsIn(BaseModel):
    preset: str = Field("STANDARD", pattern="^(" + "|".join(PRESETS) + ")$")
    display_name: str | None = Field(None, max_length=120)
    accent_color: str = Field("#1f4e79", pattern=r"^#[0-9a-fA-F]{6}$")
    logo_file_id: uuid.UUID | None = None
    show_logo: bool = True
    contact_phone: str | None = Field(None, pattern=r"^[0-9+()\- ]{6,30}$")
    contact_email: EmailStr | None = None
    terms: str | None = Field(None, max_length=1500)
    footer_text: str | None = Field(None, max_length=500)
    show_signature: bool = False
    signature_label: str | None = Field(None, max_length=80)
    banner_file_id: uuid.UUID | None = None
    social_instagram: str | None = Field(None, pattern=r"^@?[A-Za-z0-9._]{1,29}$")
    social_facebook: Text(60) | None = None

    @field_validator("accent_color")
    @classmethod
    def _lower(cls, v: str) -> str:
        return v.lower()


def defaults(preset: str = "STANDARD") -> dict:
    return {**SettingsIn(preset=preset, accent_color=PRESET_COLOURS[preset]).model_dump(), "logo_file_id": None}


def advanced_in_use(settings: dict) -> list[str]:
    return [k for k, default in ADVANCED_DEFAULTS.items() if settings.get(k) != default]


def effective(settings: dict, advanced_allowed: bool) -> tuple[dict, list[str]]:
    """The settings that will actually be applied, and the options left out because the plan lacks them."""
    not_applied = [] if advanced_allowed else advanced_in_use(settings)
    applied = {**settings, **({} if advanced_allowed else ADVANCED_DEFAULTS)}
    return applied, not_applied


def payment_dict(row: ShowroomBranding | None) -> dict:
    values = {f: getattr(row, f) if row else None for f in PAYMENT}
    return {**values, "booking_amount": None if values["booking_amount"] is None else str(values["booking_amount"])}


def settings_dict(row: ShowroomBranding | None) -> dict:
    if row is None:
        return defaults()
    return {f: getattr(row, f) for f in (*BASIC, *ADVANCED_DEFAULTS)}


async def _row(ctx: Ctx, lock: bool = False) -> ShowroomBranding | None:
    query = select(ShowroomBranding).where(ShowroomBranding.id == 1)
    if lock:
        query = query.with_for_update()
    return (await ctx.db.execute(query)).scalar_one_or_none()


async def presentation_for(ctx: Ctx, settings: dict | None = None) -> dict:
    """Everything the PDF shows about the showroom, as plain JSON (it is frozen into the document's snapshot)."""
    row = await _row(ctx)
    if settings is None:
        settings = settings_dict(row)
    allowed = ctx.plan.allows("pdf.advanced_branding")
    applied, not_applied = effective(settings, allowed)

    async def image(file_id) -> dict | None:
        f = await ctx.db.get(UploadedFile, file_id) if file_id else None
        return {"key": f.object_key, "sha256": f.sha256, "width": f.width, "height": f.height} if f else None

    logo = await image(applied.get("logo_file_id")) if applied.get("show_logo") else None
    extra = {}
    if applied["preset"] == "DEALER":  # the only design that shows a banner or payment details
        payment = {k: v for k, v in payment_dict(row).items() if v is not None}
        extra = {"banner": await image(applied.get("banner_file_id")), "payment": payment if allowed else {}}
        if payment and not allowed:
            not_applied = [*not_applied, "payment"]
    identity = await legal_identity_of(ctx.control, ctx.caller.tenant_id)
    if identity:
        identity = {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in identity.items()}
    branding = {k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in applied.items()}
    return {"showroom_name": applied.get("display_name") or ctx.tenant_name, "branding": branding, "logo": logo,
            "legal_identity": identity, "not_applied": not_applied, **extra}


# ---------- routes ----------

@router.get("")
async def get_settings(ctx: Ctx = Depends(business(*MANAGERS))):
    row = await _row(ctx)
    settings = settings_dict(row)
    allowed = ctx.plan.allows("pdf.advanced_branding")
    return ok({"settings": {k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in settings.items()},
               "presets": [{"key": p, "accent_color": c} for p, c in PRESET_COLOURS.items()],
               "advanced_branding_included": allowed, "payment": payment_dict(row),
               "can_edit_payment": ctx.role == OWNER,
               "not_applied": [] if allowed else advanced_in_use(settings)})


async def _check_images(ctx: Ctx, body: SettingsIn) -> None:
    for file_id, kind in ((body.logo_file_id, "LOGO"), (body.banner_file_id, "BANNER")):
        if file_id is not None:
            await _file(ctx, file_id, kind)


async def _file(ctx: Ctx, file_id: uuid.UUID, kind: str, lock: bool = False) -> UploadedFile:
    f = await ctx.db.get(UploadedFile, file_id, with_for_update=lock or None)
    if f is None or f.kind != kind:
        raise not_found(kind.capitalize())
    return f


async def _save(ctx: Ctx, values: dict, action: str = "PDF_SETTINGS_SAVED") -> dict:
    row = await _row(ctx, lock=True)
    if row is None:
        row = ShowroomBranding(id=1)
        ctx.db.add(row)
    before = {k: getattr(row, k) for k in values} if row.version else None
    for key, value in values.items():
        setattr(row, key, value)
    row.version = (row.version or 0) + 1
    row.updated_by_membership_id = ctx.mid
    ctx.log(action, "showroom_branding", 1, details={
        "changed": sorted(k for k in values if before is None or before.get(k) != values[k])})
    await ctx.db.commit()
    return settings_dict(row)


@router.put("")
async def put_settings(body: SettingsIn, ctx: Ctx = Depends(business(*MANAGERS, write=True))):
    values = body.model_dump()
    used = advanced_in_use(values)
    if used and not ctx.plan.allows("pdf.advanced_branding"):
        raise forbidden("Advanced branding isn't included in your plan.", "PLAN_FEATURE_NOT_INCLUDED",
                        {"feature": "pdf.advanced_branding", "fields": used})
    await _check_images(ctx, body)
    saved = await _save(ctx, values)
    return ok({k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in saved.items()})


class PaymentIn(BaseModel):
    bank_name: Text(80) | None = None
    bank_account_name: Text(120) | None = None
    bank_account_number: str | None = Field(None, pattern=r"^[0-9]{6,18}$")
    bank_ifsc: str | None = Field(None, pattern=r"^[A-Z]{4}0[A-Z0-9]{6}$")
    upi_id: str | None = Field(None, max_length=100, pattern=r"^[A-Za-z0-9._\-]{2,}@[A-Za-z][A-Za-z0-9]+$")
    booking_amount: Decimal | None = Field(None, ge=1, le=1_000_000, max_digits=12, decimal_places=2)

    @model_validator(mode="after")
    def _complete(self):
        bank = (self.bank_name, self.bank_account_name, self.bank_account_number, self.bank_ifsc)
        if any(bank) and not all(bank):
            raise ValueError("Fill in all four bank details, or leave all four empty.")
        if self.booking_amount is not None and not (self.upi_id or all(bank)):
            raise ValueError("Add a UPI ID or bank details for the booking amount.")
        return self


@router.put("/payment")
async def put_payment(body: PaymentIn, ctx: Ctx = Depends(business(OWNER, write=True))):
    """Where the Dealer design tells customers to pay. Only the Owner: a wrong account sends their money elsewhere.
    The activity log records which details changed, not the details."""
    values = body.model_dump()
    if any(v is not None for v in values.values()):  # clearing them is always allowed
        ctx.needs("pdf.advanced_branding")
    await _save(ctx, values, "PDF_PAYMENT_DETAILS_SAVED")
    return ok(payment_dict(await _row(ctx)))


class RestoreIn(BaseModel):
    preset: str = Field("STANDARD", pattern="^(" + "|".join(PRESETS) + ")$")


@router.post("/restore-default")
async def restore_default(body: RestoreIn, ctx: Ctx = Depends(business(*MANAGERS, write=True))):
    """Back to a preset's defaults. The uploaded logo and banner stay selected, and payment details don't change."""
    current = settings_dict(await _row(ctx))
    values = {**defaults(body.preset), "logo_file_id": current.get("logo_file_id"),
              "banner_file_id": current.get("banner_file_id")}
    saved = await _save(ctx, values)
    return ok({k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in saved.items()})


async def _upload(ctx: Ctx, file: UploadFile, kind: str) -> dict:
    """PNG or JPEG. The image is decoded, checked and re-encoded (metadata and anything else hidden in the file is
    dropped): logos as PNG, which keeps see-through backgrounds, and banners as JPEG, which keeps photos small. It
    isn't used until the settings select it."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    logo = kind == "LOGO"
    name, limit = kind.lower(), MAX_LOGO_BYTES if logo else MAX_BANNER_BYTES
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise AppError("FILE_TOO_LARGE", f"The {name} must be {limit // 1_000_000} MB or smaller.", 422)
    bad = AppError("INVALID_IMAGE", "Upload a PNG or JPEG image.", 422)
    Image.MAX_IMAGE_PIXELS = MAX_LOGO_SIDE * MAX_LOGO_SIDE
    try:
        with Image.open(io.BytesIO(data)) as probe:
            if probe.format not in ("PNG", "JPEG"):
                raise bad
            if probe.width > MAX_LOGO_SIDE or probe.height > MAX_LOGO_SIDE:
                raise AppError("INVALID_IMAGE", f"The {name} can be at most {MAX_LOGO_SIDE} pixels on each side.", 422)
            probe.verify()
        with Image.open(io.BytesIO(data)) as img:
            img = ImageOps.exif_transpose(img).convert("RGBA")
            out = io.BytesIO()
            if logo:
                img.thumbnail((1200, 600))
                img.save(out, format="PNG", optimize=True)
            else:
                img.thumbnail((1800, 1000))
                page = Image.new("RGB", img.size, "white")
                page.paste(img, mask=img.getchannel("A"))
                page.save(out, format="JPEG", quality=85, optimize=True)
    except AppError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise bad
    stored = out.getvalue()
    key = f"showrooms/{ctx.caller.tenant_id}/{name}s/{uuid.uuid4().hex}.{'png' if logo else 'jpg'}"
    object_store().put(key, stored)
    row = UploadedFile(kind=kind, content_type="image/png" if logo else "image/jpeg", size_bytes=len(stored),
                       sha256=hashlib.sha256(stored).hexdigest(), width=img.width, height=img.height, object_key=key,
                       uploaded_by_membership_id=ctx.mid)
    ctx.db.add(row)
    await ctx.db.flush()
    ctx.log(f"{kind}_UPLOADED", "uploaded_file", row.id)
    await ctx.db.commit()
    return ok({f"{name}_id": str(row.id), "width": row.width, "height": row.height})


async def _download(ctx: Ctx, file_id: uuid.UUID, kind: str) -> Response:
    f = await _file(ctx, file_id, kind)
    data = object_store().get(f.object_key, ctx.caller.tenant_id)
    if hashlib.sha256(data).hexdigest() != f.sha256:
        raise AppError("FILE_INTEGRITY_FAILED", "This file failed its integrity check.", 500)
    mime, ext = ("image/png", "png") if kind == "LOGO" else ("image/jpeg", "jpg")
    return Response(data, media_type=mime,
                    headers={"Content-Disposition": f"inline; filename={kind.lower()}.{ext}"})


async def _delete(ctx: Ctx, file_id: uuid.UUID, kind: str) -> dict:
    """Deletes an uploaded image for good. If the PDF settings use it, they stop. PDFs already stored keep the
    image they were made with."""
    f = await _file(ctx, file_id, kind, lock=True)
    row = await _row(ctx)
    column = f"{kind.lower()}_file_id"
    if row is not None and getattr(row, column) == file_id:
        await _save(ctx, {column: None, **({"show_logo": False} if kind == "LOGO" else {})})
        f = await _file(ctx, file_id, kind, lock=True)
    key = f.object_key
    await ctx.db.delete(f)
    ctx.log(f"{kind}_DELETED", "uploaded_file", file_id)
    await ctx.db.commit()
    object_store().delete(key, ctx.caller.tenant_id)
    return ok(settings_dict_out(await _row(ctx)))


@router.post("/logo", status_code=201)
async def upload_logo(file: UploadFile = File(...), ctx: Ctx = Depends(business(*MANAGERS, write=True))):
    return await _upload(ctx, file, "LOGO")


@router.get("/logo/{logo_id}")
async def get_logo(logo_id: uuid.UUID, ctx: Ctx = Depends(business(*MANAGERS))):
    return await _download(ctx, logo_id, "LOGO")


@router.delete("/logo/{logo_id}")
async def delete_logo(logo_id: uuid.UUID, ctx: Ctx = Depends(business(*MANAGERS, write=True))):
    return await _delete(ctx, logo_id, "LOGO")


@router.post("/banner", status_code=201)
async def upload_banner(file: UploadFile = File(...),
                        ctx: Ctx = Depends(business(*MANAGERS, write=True, feature="pdf.advanced_branding"))):
    return await _upload(ctx, file, "BANNER")


@router.get("/banner/{banner_id}")
async def get_banner(banner_id: uuid.UUID, ctx: Ctx = Depends(business(*MANAGERS))):
    return await _download(ctx, banner_id, "BANNER")


@router.delete("/banner/{banner_id}")
async def delete_banner(banner_id: uuid.UUID, ctx: Ctx = Depends(business(*MANAGERS, write=True))):
    return await _delete(ctx, banner_id, "BANNER")


def settings_dict_out(row) -> dict:
    return {k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in settings_dict(row).items()}


class PreviewIn(BaseModel):
    settings: SettingsIn
    kind: str = Field("single", pattern="^(single|comparison)$")


SAMPLE_OPTION = {"position": 1, "variant_id": "sample", "vehicle": "Sample Motors Cruiser 125 Standard",
                 "ex_showroom_price": "80000.00", "insurance_price": "6000.00", "rto_price": "7000.00",
                 "other_charges": "0.00", "accessories": [{"id": "a", "name": "Crash guard", "price": "1200.00"}],
                 "custom_items": [], "accessories_total": "1200.00", "custom_items_total": "0.00",
                 "on_road_price": "94200.00", "offer": None, "offer_discount": "0.00",
                 "government_discount": {"type": "AMOUNT", "value": "0.00", "amount": "0.00"},
                 "company_discount": {"type": "AMOUNT", "value": "1000.00", "amount": "1000.00"},
                 "total_discount": "1000.00", "final_price": "93200.00"}


@router.post("/preview")
async def preview(body: PreviewIn, ctx: Ctx = Depends(business(*MANAGERS))):
    """Renders a sample quotation with unsaved settings. Nothing is stored. Options the plan doesn't include are
    left out and listed in the X-Preview-Not-Applied header."""
    from qq.showroom.pdf import render_quotation

    await _check_images(ctx, body.settings)
    presentation = await presentation_for(ctx, body.settings.model_dump())
    options = [SAMPLE_OPTION]
    if body.kind == "comparison":
        options = [SAMPLE_OPTION, {**SAMPLE_OPTION, "position": 2, "vehicle": "Sample Motors Cruiser 125 Deluxe",
                                   "ex_showroom_price": "90000.00", "on_road_price": "104200.00",
                                   "final_price": "103200.00"}]
    state = {"quotation_number": "QQ-SAMPLE", "status": "ISSUED", "version": 1, "payment_mode": "CASH",
             "valid_until": None, "notes": "This is a preview with sample figures.", "options": options}
    pdf = render_quotation(state, {"name": "Sample Customer", "phone": "+91 98765 43210", "address": "Sample Road, Pune",
                                   "salesperson": "Sample Salesperson"}, presentation,
                           ctx.caller.tenant_id)
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": 'inline; filename="preview.pdf"',
                             "X-Preview-Not-Applied": ",".join(presentation["not_applied"])})
