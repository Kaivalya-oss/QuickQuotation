"""Customers. A Salesperson sees customers they created, have quoted, or hold a lead for; managers see all. Deleting is Owner-only
and permanent (customer_deletion.py). Out-of-scope customers are reported as not found."""
import logging
import re
import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import or_, select

from qq.types import Text
from qq.errors import not_found, ok
from qq.security import now
from qq.messaging.policy import refresh_cache, refresh_credits
from qq.showroom.context import ALL_ROLES, OWNER
from qq.showroom.customer_deletion import erase, erase_files, what_goes
from qq.showroom.deps import Ctx, Paging, business, like
from qq.showroom_db.catalogue import Customer
from qq.showroom_db.quotations import Quotation

router = APIRouter(tags=["customers"])
log = logging.getLogger("qq.customers")


def normalise_phone(raw: str) -> str:
    """Indian mobile numbers to E.164 (+91XXXXXXXXXX); other numbers must already start with +."""
    digits = re.sub(r"[^\d+]", "", raw or "")
    if digits.startswith("+"):
        if not re.fullmatch(r"\+\d{8,15}", digits):
            raise ValueError("Enter a valid phone number")
        return digits
    digits = digits.lstrip("0")
    if digits.startswith("91") and len(digits) == 12:
        digits = digits[2:]
    if not re.fullmatch(r"[6-9]\d{9}", digits):
        raise ValueError("Enter a valid 10-digit mobile number")
    return "+91" + digits


class CustomerIn(BaseModel):
    name: Text(150)
    phone: str = Field(min_length=6, max_length=30)
    email: EmailStr | None = None
    address: str | None = Field(None, max_length=1000)
    city: str | None = Field(None, max_length=100)
    notes: str | None = Field(None, max_length=2000)
    whatsapp_consent: bool = False
    reminders: bool | None = None  # automatic reminders by email; left as it is when not given

    @field_validator("phone")
    @classmethod
    def _phone(cls, v: str) -> str:
        return normalise_phone(v)


def customer_dict(c: Customer) -> dict:
    return {"id": str(c.id), "name": c.name, "phone": c.phone, "email": c.email, "address": c.address,
            "city": c.city, "notes": c.notes, "whatsapp_consent": c.whatsapp_consent and c.opted_out_at is None,
            "opted_out": c.opted_out_at is not None,
            "reminders": c.reminders_off_at is None, "reminders_off_by": c.reminders_off_by, "created_by": str(c.created_by_membership_id),
            "created_at": c.created_at, "updated_at": c.updated_at}


def visible(ctx: Ctx, query):
    """Limits a Customer query to what the caller may see."""
    query = query.where(Customer.deleted_at.is_(None))
    if ctx.is_manager:
        return query
    from qq.showroom_db.crm import Lead

    quoted = select(Quotation.customer_id).where(Quotation.created_by_membership_id == ctx.mid)
    leads = select(Lead.customer_id).where(Lead.assigned_to_membership_id == ctx.mid)
    return query.where(or_(Customer.created_by_membership_id == ctx.mid, Customer.id.in_(quoted),
                           Customer.id.in_(leads)))


async def get_visible(ctx: Ctx, customer_id: uuid.UUID, lock: bool = False, attach: bool = False) -> Customer:
    """attach=True when adding something to the customer: they can't be deleted until that is saved."""
    query = visible(ctx, select(Customer).where(Customer.id == customer_id))
    if lock:
        query = query.with_for_update()
    elif attach:
        query = query.with_for_update(read=True, key_share=True)
    c = (await ctx.db.execute(query)).scalar_one_or_none()
    if c is None:
        raise not_found("Customer")
    return c


def _apply_consent(c: Customer, consent: bool, source: str) -> None:
    if consent and not c.whatsapp_consent:
        c.whatsapp_consent, c.consent_at, c.consent_source, c.opted_out_at = True, now(), source, None
    elif not consent:
        c.whatsapp_consent = False


def _apply_reminders(c: Customer, wanted: bool | None) -> None:
    if wanted is False and c.reminders_off_at is None:
        c.reminders_off_at, c.reminders_off_by = now(), "STAFF"
    elif wanted and c.reminders_off_at is not None:
        c.reminders_off_at = c.reminders_off_by = None


@router.get("/customers")
async def list_customers(search: str | None = None, paging: Paging = Depends(),
                         ctx: Ctx = Depends(business(*ALL_ROLES))):
    query = visible(ctx, select(Customer)).order_by(Customer.created_at.desc())
    if search:
        term = like(search)
        query = query.where(or_(Customer.name.ilike(term), Customer.phone.ilike(term), Customer.email.ilike(term)))
    return ok(await paging.run(ctx.db, query, customer_dict))


@router.get("/customers/{customer_id}")
async def get_customer(customer_id: uuid.UUID, ctx: Ctx = Depends(business(*ALL_ROLES))):
    return ok(customer_dict(await get_visible(ctx, customer_id)))


@router.post("/customers", status_code=201)
async def create_customer(body: CustomerIn, ctx: Ctx = Depends(business(*ALL_ROLES, write=True))):
    c = Customer(**body.model_dump(exclude={"whatsapp_consent", "reminders"}), created_by_membership_id=ctx.mid)
    _apply_consent(c, body.whatsapp_consent, "STAFF_RECORDED")
    _apply_reminders(c, body.reminders)
    ctx.db.add(c)
    await ctx.touch_profile()
    await ctx.db.flush()
    ctx.log("CUSTOMER_CREATED", "customer", c.id)
    await ctx.db.commit()
    return ok(customer_dict(c))


@router.put("/customers/{customer_id}")
async def update_customer(customer_id: uuid.UUID, body: CustomerIn,
                          ctx: Ctx = Depends(business(*ALL_ROLES, write=True))):
    c = await get_visible(ctx, customer_id, lock=True)
    for key, value in body.model_dump(exclude={"whatsapp_consent", "reminders"}).items():
        setattr(c, key, value)
    _apply_consent(c, body.whatsapp_consent, "STAFF_RECORDED")
    _apply_reminders(c, body.reminders)
    ctx.log("CUSTOMER_UPDATED", "customer", c.id)
    await ctx.db.commit()
    return ok(customer_dict(c))


@router.get("/customers/{customer_id}/deletion")
async def deletion_preview(customer_id: uuid.UUID, ctx: Ctx = Depends(business(OWNER))):
    await get_visible(ctx, customer_id)
    return ok(await what_goes(ctx, customer_id))


@router.delete("/customers/{customer_id}")
async def delete_customer(customer_id: uuid.UUID, ctx: Ctx = Depends(business(OWNER))):
    """Permanent. Allowed while the showroom is read-only too: an unpaid bill is no reason to keep someone's details."""
    await get_visible(ctx, customer_id)
    touched = await erase(ctx, customer_id)
    for channel, month in touched:
        await refresh_cache(ctx.control, ctx.db, ctx.caller.tenant_id, channel, month)
    if touched:
        await refresh_credits(ctx.control, ctx.db, ctx.caller.tenant_id)
    await ctx.control.commit()
    try:
        await erase_files(ctx.db, ctx.caller.tenant_id, customer_id)
    except Exception:
        log.exception("Couldn't delete the PDFs of customer %s; the clean-up job will", customer_id)
    return ok(None)
