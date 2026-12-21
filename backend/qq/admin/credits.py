"""Platform Admin: messages and credits across every showroom, the price of a credit, and online payments that need a
decision. Counts come from the control plane's own copies; no showroom's records are read."""
import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from qq.admin.auth import AdminContext, current_admin
from qq.admin.showrooms import find_tenant
from qq.control.audit import audit
from qq.control.billing_notices import queue_notice
from qq.control.credits import credit_price, forecast
from qq.control.db import control_session
from qq.control.entitlements import resolve
from qq.control.models import (BillingSettings, CreditEntry, OnlineOrder, Tenant, TenantCreditUsage,
                               TenantMessageUsage)
from qq.control.orders import MAX_CREDITS
from qq.errors import conflict, not_found, ok
from qq.messaging.policy import FEATURE_KEYS, LIMIT_KEYS, period_bounds, period_key
from qq.security import now

router = APIRouter(dependencies=[Depends(current_admin)])


class PriceIn(BaseModel):
    credit_price: Decimal | None = Field(gt=0, le=1000, max_digits=6, decimal_places=2)  # null: stop selling


class GiveIn(BaseModel):
    credits: int = Field(ge=1, le=MAX_CREDITS)
    reason: str = Field(min_length=3, max_length=500)


class ResolveIn(BaseModel):
    note: str = Field(min_length=3, max_length=500)


async def _by_tenant(session: AsyncSession, column, value) -> dict:
    return dict((await session.execute(select(column, func.sum(value)).group_by(column))).tuples().all())


@router.get("/credits")
async def overview(session: AsyncSession = Depends(control_session)):
    at, month = now(), period_key()
    usage = {(u.tenant_id, u.channel): u for u in (await session.execute(select(TenantMessageUsage).where(
        TenantMessageUsage.period_key == month))).scalars()}
    added = await _by_tenant(session, CreditEntry.tenant_id, CreditEntry.credits)
    used = await _by_tenant(session, TenantCreditUsage.tenant_id, TenantCreditUsage.credits_used)
    sold, given = (await session.execute(select(
        func.coalesce(func.sum(CreditEntry.credits).filter(CreditEntry.order_id.is_not(None)), 0),
        func.coalesce(func.sum(CreditEntry.credits).filter(CreditEntry.order_id.is_(None)), 0)))).one()
    income = (await session.execute(select(func.coalesce(func.sum(OnlineOrder.amount), 0)).where(
        OnlineOrder.kind == "CREDITS", OnlineOrder.status == "DONE",
        OnlineOrder.paid_at >= period_bounds(month)[0]))).scalar_one()
    totals = {c: {"limit": 0, "used": 0, "on_credit": 0, "left": 0, "failed": 0} for c in FEATURE_KEYS}
    rooms = []
    for tenant in (await session.execute(select(Tenant).where(Tenant.status == "ACTIVE").order_by(Tenant.name)))\
            .scalars().all():
        plan, room, over = await resolve(session, tenant), {}, 0
        for channel, key in FEATURE_KEYS.items():
            u = usage.get((tenant.id, channel))
            limit = plan.limit(LIMIT_KEYS[channel]) if plan.allows(key) else 0
            sent = u.messages_reserved + u.messages_consumed if u else 0
            on_credit = u.messages_on_credit if u else 0
            one = {"limit": limit, "used": sent, "on_credit": on_credit, "left": max(0, limit - (sent - on_credit)),
                   "failed": u.messages_failed if u else 0}
            for k, v in one.items():
                totals[channel][k] += v
            expected = forecast(sent, at)
            over += max(0, (expected or 0) - limit - on_credit)
            room[channel.lower()] = {**one, "forecast": expected}
        credits = max(0, added.get(tenant.id, 0) - used.get(tenant.id, 0))
        # short_by: messages it would want to send by month end, at this pace, that nothing covers.
        rooms.append({"id": str(tenant.id), "name": tenant.name, **room, "credits_left": credits,
                      "short_by": max(0, over - credits)})
    rooms.sort(key=lambda r: (-r["short_by"], -(r["email"]["used"] + r["whatsapp"]["used"]), r["name"]))
    price = await credit_price(session)
    attention = (await session.execute(select(func.count()).select_from(OnlineOrder)
                                       .where(OnlineOrder.status == "ATTENTION"))).scalar_one()
    return ok({"period": month, "price": f"{price:.2f}" if price is not None else None,
               "channels": {c.lower(): {**t, "forecast": forecast(t["used"], at)} for c, t in totals.items()},
               "credits": {"sold": sold, "given": given, "used": sum(used.values()),
                           "left": max(0, sold + given - sum(used.values())), "income_this_month": f"{income:.2f}"},
               "showrooms": rooms, "payments_needing_attention": attention})


@router.put("/credits/price")
async def set_price(body: PriceIn, ctx: AdminContext = Depends(current_admin),
                    session: AsyncSession = Depends(control_session)):
    """Takes effect for the next purchase. Credits already bought keep their full value: one message each."""
    old = await credit_price(session)
    await session.execute(insert(BillingSettings).values(id=1, credit_price=body.credit_price).on_conflict_do_update(
        index_elements=["id"], set_={"credit_price": body.credit_price, "updated_at": now()}))
    audit(session, actor_type="ADMIN", actor_id=ctx.admin_id, action="CREDIT_PRICE_SET", target_type="billing_settings",
          target_id="1", summary=f"{old} -> {body.credit_price}", ip=ctx.ip)
    await session.commit()
    return ok({"price": f"{body.credit_price:.2f}" if body.credit_price is not None else None})


@router.post("/showrooms/{tenant_id}/credits", status_code=201)
async def give(tenant_id: uuid.UUID, body: GiveIn, ctx: AdminContext = Depends(current_admin),
               session: AsyncSession = Depends(control_session)):
    """Adds credits without an online payment: a gift, a correction, or paid for some other way."""
    tenant = await find_tenant(session, tenant_id, lock=True)
    if tenant.status == "CLOSED":
        raise conflict("This showroom is closed.")
    reason = body.reason.strip()
    session.add(CreditEntry(tenant_id=tenant.id, credits=body.credits, added_by=ctx.admin_id, reason=reason))
    audit(session, actor_type="ADMIN", actor_id=ctx.admin_id, tenant_id=tenant.id, action="CREDITS_GIVEN",
          target_type="tenant", target_id=tenant.id, summary=f"{body.credits}: {reason}", ip=ctx.ip)
    await queue_notice(session, tenant, "CREDITS_GIVEN", now())
    await session.commit()
    return ok({"credits": body.credits})


def _order_dict(o: OnlineOrder, showroom: str) -> dict:
    return {"id": str(o.id), "tenant_id": str(o.tenant_id), "showroom": showroom, "kind": o.kind,
            "plan_code": o.plan_code, "months": o.months, "credits": o.credits, "amount": f"{o.amount:.2f}",
            "currency": o.currency, "status": o.status, "provider": o.provider,
            "provider_payment_id": o.provider_payment_id, "paid_at": o.paid_at, "problem": o.problem,
            "resolution": o.resolution, "created_at": o.created_at}


@router.get("/online-payments")
async def online_payments(status: str = Query("ATTENTION", pattern="^(CREATED|DONE|EXPIRED|ATTENTION|RESOLVED)$"),
                          session: AsyncSession = Depends(control_session)):
    rows = (await session.execute(select(OnlineOrder, Tenant.name).join(Tenant, Tenant.id == OnlineOrder.tenant_id)
                                  .where(OnlineOrder.status == status)
                                  .order_by(OnlineOrder.created_at.desc()).limit(200))).tuples().all()
    return ok([_order_dict(o, name) for o, name in rows])


@router.post("/online-payments/{order_id}/resolve")
async def resolve_payment(order_id: uuid.UUID, body: ResolveIn, ctx: AdminContext = Depends(current_admin),
                          session: AsyncSession = Depends(control_session)):
    """Notes what was done about a payment that couldn't be applied: refunded with the provider, or put right by hand
    on the showroom's page. This moves no money itself."""
    order = await session.get(OnlineOrder, order_id, with_for_update=True)
    if order is None:
        raise not_found("Payment")
    if order.status != "ATTENTION":
        raise conflict("This payment doesn't need a decision.")
    order.status, order.resolution = "RESOLVED", body.note.strip()
    audit(session, actor_type="ADMIN", actor_id=ctx.admin_id, tenant_id=order.tenant_id,
          action="ONLINE_PAYMENT_RESOLVED", target_type="online_order", target_id=order.id, summary=order.resolution,
          ip=ctx.ip)
    await session.commit()
    return ok(_order_dict(order, (await session.get(Tenant, order.tenant_id)).name))
