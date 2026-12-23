"""Quotation PDF branding: settings, logo upload, preview, and the presentation used when rendering.

Managed by Owners and Heads of Sales (ARCHITECTURE: both manage quotation templates).

PROVISIONAL split (needs product-owner approval; the specs don't list which options are basic):
- Basic plan (pdf.standard_templates, CORE): preset, display name, one accent colour, logo, contact phone and
  email, terms text.
- Advanced branding (pdf.advanced_branding, Intermediate+): footer text and a signature block.
Advanced options can't be saved without the feature, and if a plan later loses it they stop being applied when
rendering (they're kept, so they come back on upgrade). Saved settings only affect PDFs generated afterwards.
"""
import hashlib
import io
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, File, Response, UploadFile
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import select

from qq.control.legal_identity import legal_identity_of
from qq.errors import AppError, forbidden, not_found, ok
from qq.showroom.context import MANAGERS
from qq.showroom.deps import Ctx, business
from qq.showroom_db.branding import PRESETS, ShowroomBranding, UploadedFile
from qq.storage import object_store

router = APIRouter(prefix="/pdf-settings", tags=["pdf-settings"])

PRESET_COLOURS = {"STANDARD": "#1f4e79", "MINIMAL": "#333333", "BOLD": "#b22222", "PRICE_FIRST": "#0f6e56",
                  "PHONE": "#1f4e79"}
BASIC = ("preset", "display_name", "accent_color", "logo_file_id", "show_logo", "contact_phone", "contact_email",
         "terms")
ADVANCED_DEFAULTS = {"footer_text": None, "show_signature": False, "signature_label": None}
MAX_LOGO_BYTES = 1_000_000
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
    if settings is None:
        settings = settings_dict(await _row(ctx))
    applied, not_applied = effective(settings, ctx.plan.allows("pdf.advanced_branding"))
    logo = None
    if applied.get("show_logo") and applied.get("logo_file_id"):
        f = await ctx.db.get(UploadedFile, applied["logo_file_id"])
        if f is not None:
            logo = {"key": f.object_key, "sha256": f.sha256, "width": f.width, "height": f.height}
    identity = await legal_identity_of(ctx.control, ctx.caller.tenant_id)
    if identity:
        identity = {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in identity.items()}
    branding = {k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in applied.items()}
    return {"showroom_name": applied.get("display_name") or ctx.tenant_name, "branding": branding, "logo": logo,
            "legal_identity": identity, "not_applied": not_applied}


# ---------- routes ----------

@router.get("")
async def get_settings(ctx: Ctx = Depends(business(*MANAGERS))):
    settings = settings_dict(await _row(ctx))
    allowed = ctx.plan.allows("pdf.advanced_branding")
    return ok({"settings": {k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in settings.items()},
               "presets": [{"key": p, "accent_color": c} for p, c in PRESET_COLOURS.items()],
               "advanced_branding_included": allowed,
               "not_applied": [] if allowed else advanced_in_use(settings)})


async def _check_logo(ctx: Ctx, logo_id: uuid.UUID | None) -> None:
    if logo_id is not None:
        f = await ctx.db.get(UploadedFile, logo_id)
        if f is None or f.kind != "LOGO":
            raise not_found("Logo")


async def _save(ctx: Ctx, values: dict) -> dict:
    row = await _row(ctx, lock=True)
    if row is None:
        row = ShowroomBranding(id=1)
        ctx.db.add(row)
    before = settings_dict(row) if row.version else None
    for key, value in values.items():
        setattr(row, key, value)
    row.version = (row.version or 0) + 1
    row.updated_by_membership_id = ctx.mid
    ctx.log("PDF_SETTINGS_SAVED", "showroom_branding", 1, details={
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
    await _check_logo(ctx, body.logo_file_id)
    saved = await _save(ctx, values)
    return ok({k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in saved.items()})


class RestoreIn(BaseModel):
    preset: str = Field("STANDARD", pattern="^(" + "|".join(PRESETS) + ")$")


@router.post("/restore-default")
async def restore_default(body: RestoreIn, ctx: Ctx = Depends(business(*MANAGERS, write=True))):
    """Back to a preset's defaults. The uploaded logo stays selected."""
    current = settings_dict(await _row(ctx))
    values = {**defaults(body.preset), "logo_file_id": current.get("logo_file_id")}
    saved = await _save(ctx, values)
    return ok({k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in saved.items()})


@router.post("/logo", status_code=201)
async def upload_logo(file: UploadFile = File(...), ctx: Ctx = Depends(business(*MANAGERS, write=True))):
    """PNG or JPEG up to 1 MB. The image is decoded, checked and re-encoded as PNG (metadata and anything else
    hidden in the file is dropped). It isn't used until the settings select it."""
    from PIL import Image, UnidentifiedImageError

    data = await file.read(MAX_LOGO_BYTES + 1)
    if len(data) > MAX_LOGO_BYTES:
        raise AppError("FILE_TOO_LARGE", "The logo must be 1 MB or smaller.", 422)
    bad = AppError("INVALID_IMAGE", "Upload a PNG or JPEG image.", 422)
    Image.MAX_IMAGE_PIXELS = MAX_LOGO_SIDE * MAX_LOGO_SIDE
    try:
        with Image.open(io.BytesIO(data)) as probe:
            if probe.format not in ("PNG", "JPEG"):
                raise bad
            if probe.width > MAX_LOGO_SIDE or probe.height > MAX_LOGO_SIDE:
                raise AppError("INVALID_IMAGE", f"The logo can be at most {MAX_LOGO_SIDE} pixels on each side.", 422)
            probe.verify()
        with Image.open(io.BytesIO(data)) as img:
            img = img.convert("RGBA")
            img.thumbnail((1200, 600))
            out = io.BytesIO()
            img.save(out, format="PNG", optimize=True)
    except AppError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise bad
    png = out.getvalue()
    key = f"showrooms/{ctx.caller.tenant_id}/logos/{uuid.uuid4().hex}.png"
    object_store().put(key, png)
    row = UploadedFile(kind="LOGO", content_type="image/png", size_bytes=len(png),
                       sha256=hashlib.sha256(png).hexdigest(), width=img.width, height=img.height, object_key=key,
                       uploaded_by_membership_id=ctx.mid)
    ctx.db.add(row)
    await ctx.db.flush()
    ctx.log("LOGO_UPLOADED", "uploaded_file", row.id)
    await ctx.db.commit()
    return ok({"logo_id": str(row.id), "width": row.width, "height": row.height})


@router.get("/logo/{logo_id}")
async def get_logo(logo_id: uuid.UUID, ctx: Ctx = Depends(business(*MANAGERS))):
    f = await ctx.db.get(UploadedFile, logo_id)
    if f is None or f.kind != "LOGO":
        raise not_found("Logo")
    data = object_store().get(f.object_key, ctx.caller.tenant_id)
    if hashlib.sha256(data).hexdigest() != f.sha256:
        raise AppError("FILE_INTEGRITY_FAILED", "This file failed its integrity check.", 500)
    return Response(data, media_type="image/png", headers={"Content-Disposition": "inline; filename=logo.png"})


@router.delete("/logo/{logo_id}")
async def delete_logo(logo_id: uuid.UUID, ctx: Ctx = Depends(business(*MANAGERS, write=True))):
    """Deletes an uploaded logo for good. If the PDF settings use it, they stop showing a logo. PDFs already
    stored keep the logo they were made with."""
    f = await ctx.db.get(UploadedFile, logo_id, with_for_update=True)
    if f is None or f.kind != "LOGO":
        raise not_found("Logo")
    row = await _row(ctx)
    if row is not None and row.logo_file_id == logo_id:
        await _save(ctx, {"logo_file_id": None, "show_logo": False})
        f = await ctx.db.get(UploadedFile, logo_id, with_for_update=True)
    key = f.object_key
    await ctx.db.delete(f)
    ctx.log("LOGO_DELETED", "uploaded_file", logo_id)
    await ctx.db.commit()
    object_store().delete(key, ctx.caller.tenant_id)
    return ok(settings_dict_out(await _row(ctx)))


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

    await _check_logo(ctx, body.settings.logo_file_id)
    presentation = await presentation_for(ctx, body.settings.model_dump())
    options = [SAMPLE_OPTION]
    if body.kind == "comparison":
        options = [SAMPLE_OPTION, {**SAMPLE_OPTION, "position": 2, "vehicle": "Sample Motors Cruiser 125 Deluxe",
                                   "ex_showroom_price": "90000.00", "on_road_price": "104200.00",
                                   "final_price": "103200.00"}]
    state = {"quotation_number": "QQ-SAMPLE", "status": "ISSUED", "version": 1, "payment_mode": "CASH",
             "valid_until": None, "notes": "This is a preview with sample figures.", "options": options}
    pdf = render_quotation(state, {"name": "Sample Customer", "phone": "+91 98765 43210"}, presentation,
                           ctx.caller.tenant_id)
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": 'inline; filename="preview.pdf"',
                             "X-Preview-Not-Applied": ",".join(presentation["not_applied"])})
