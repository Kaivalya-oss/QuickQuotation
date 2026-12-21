"""Settings for automatic reminders to customers (managers), and the link in every reminder that stops them."""
import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from qq.control.db import control_sessionmaker
from qq.control.entitlements import cheapest_plan_with
from qq.control.models import Tenant
from qq.errors import AppError, DatabaseUnavailable, not_found, ok
from qq.messaging.reminders import FEATURE, compose, expiring
from qq.security import now
from qq.showroom.context import MANAGERS
from qq.showroom.deps import Ctx, business
from qq.showroom.tenant_db import session_for
from qq.showroom_db.branding import ShowroomBranding
from qq.showroom_db.catalogue import Customer
from qq.showroom_db.messaging import CustomerReminderSettings, OutboundMessage
from qq.showroom_db.models import ActivityLog
from qq.showroom_db.quotations import Quotation

router = APIRouter(prefix="/customer-reminders", tags=["customer-reminders"])
public_router = APIRouter(prefix="/public/reminders", tags=["public"])


class SettingsIn(BaseModel):
    quotations: bool
    quotation_days: int = Field(2, ge=1, le=7)
    test_rides: bool


def settings_dict(row: CustomerReminderSettings | None) -> dict:
    if row is None:
        return {"quotations": False, "quotation_days": 2, "test_rides": False}
    return {"quotations": row.quotations, "quotation_days": row.quotation_days, "test_rides": row.test_rides}


async def _sent(ctx: Ctx) -> dict:
    m = OutboundMessage
    counts = dict((await ctx.db.execute(select(m.kind, func.count()).where(
        m.kind != "QUOTATION", m.status == "COMPLETED").group_by(m.kind))).tuples().all())
    accepted = (await ctx.db.execute(select(func.count(func.distinct(Quotation.id))).join(
        m, m.quotation_id == Quotation.id).where(m.kind == "QUOTATION_EXPIRING", m.status == "COMPLETED",
                                                 Quotation.accepted_at > m.dispatched_at))).scalar_one()
    return {"quotations": counts.get("QUOTATION_EXPIRING", 0), "test_rides": counts.get("TEST_RIDE", 0),
            "accepted_after": accepted}


def _examples(sender: str, branding: ShowroomBranding | None) -> dict:
    link = "(a link)"
    texts = {"quotations": ("QUOTATION_EXPIRING", {"quotation_number": "QQ-2027-000123", "vehicle": "Classic 350",
                                                   "valid_until": "Sunday, 17 January 2027"}),
             "test_rides": ("TEST_RIDE", {"vehicle": "Classic 350", "day": "Sunday, 17 January 2027",
                                          "time": "11:00 AM"})}
    return {k: dict(zip(("subject", "text"), compose(kind, p, "Ravi Kumar", sender, branding, link)))
            for k, (kind, p) in texts.items()}


async def _view(ctx: Ctx) -> dict:
    included = ctx.plan.allows(FEATURE)
    data = {"included": included, "settings": settings_dict(await ctx.db.get(CustomerReminderSettings, 1)),
            "expiring_this_week": len(await expiring(ctx.db, now(), 7))}
    if not included:
        return {**data, "unlocked_by": await cheapest_plan_with(ctx.control, FEATURE)}
    branding = await ctx.db.get(ShowroomBranding, 1)
    sender = (branding.display_name if branding else None) or ctx.tenant_name
    return {**data, "sent": await _sent(ctx), "examples": _examples(sender, branding),
            "has_contact": bool(branding and (branding.contact_email or branding.contact_phone))}


@router.get("")
async def get_reminders(ctx: Ctx = Depends(business(*MANAGERS))):
    return ok(await _view(ctx))


@router.put("")
async def put_reminders(body: SettingsIn, ctx: Ctx = Depends(business(*MANAGERS, write=True, feature=FEATURE))):
    row = await ctx.db.get(CustomerReminderSettings, 1, with_for_update=True)
    if row is None:
        row = CustomerReminderSettings(id=1)
        ctx.db.add(row)
    for key, value in body.model_dump().items():
        setattr(row, key, value)
    row.updated_by_membership_id = ctx.mid
    ctx.log("CUSTOMER_REMINDERS_SAVED", "customer_reminder_settings", 1, details=body.model_dump())
    await ctx.db.commit()
    return ok(await _view(ctx))


# ---------- the customer's own link (no sign-in; the token is random and only ever sent to that customer) ----------

async def _find(tenant_id: uuid.UUID, token: uuid.UUID):
    async with control_sessionmaker()() as control:
        tenant = await control.get(Tenant, tenant_id)
    try:
        db = await session_for(tenant_id)
    except DatabaseUnavailable:
        raise
    except AppError:
        raise not_found("Link")
    customer = (await db.execute(select(Customer).where(Customer.reminders_token == token,
                                                        Customer.deleted_at.is_(None)))).scalar_one_or_none()
    if tenant is None or customer is None:
        await db.close()
        raise not_found("Link")
    return db, tenant, customer


@public_router.get("/{tenant_id}/{token}")
async def see_reminders(tenant_id: uuid.UUID, token: uuid.UUID):
    db, tenant, customer = await _find(tenant_id, token)
    async with db:
        branding = await db.get(ShowroomBranding, 1)
        return ok({"showroom": (branding.display_name if branding else None) or tenant.name,
                   "stopped": customer.reminders_off_at is not None})


@public_router.post("/{tenant_id}/{token}/stop")
async def stop_reminders(tenant_id: uuid.UUID, token: uuid.UUID):
    """A button press, not the link itself: mail scanners open links."""
    db, _, customer = await _find(tenant_id, token)
    async with db:
        if customer.reminders_off_at is None:
            customer.reminders_off_at, customer.reminders_off_by = now(), "CUSTOMER"
            db.add(ActivityLog(action="CUSTOMER_STOPPED_REMINDERS", entity_type="customer",
                               entity_id=str(customer.id)))
            await db.commit()
    return ok({"stopped": True})
