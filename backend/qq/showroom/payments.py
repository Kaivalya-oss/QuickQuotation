"""Paying online for a plan (Owner) or message credits (Owner and Head of Sales).

These routes only start an order and report on it. Whether it was paid is asked of the provider by the jobs service
(jobs/payments.py), which is also the only one that can change a subscription or add credits. Plans can be paid for
while the showroom is read-only; credits can't, since nothing can be sent then.
"""
import uuid
from datetime import timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from qq.control.audit import audit
from qq.control.billing import TERMS, term_price
from qq.control.credits import credit_price, forecast
from qq.control.db import control_session
from qq.control.entitlements import resolve
from qq.control.models import (CreditEntry, OnlineOrder, Plan, PlanSwitch, Subscription, Tenant, TenantMembership,
                               UserAccount)
from qq.control.orders import MAX_CREDITS, choice, paid_up
from qq.errors import AppError, conflict, forbidden, not_found, ok
from qq.messaging.policy import FEATURE_KEYS
from qq.payments import ProviderError, provider
from qq.security import now
from qq.showroom.context import MANAGERS, OWNER, Caller, require_roles
from qq.showroom.deps import Ctx, business
from qq.showroom.messaging_routes import credits_left, month_usage

router = APIRouter(tags=["payments"])
ORDERS_AN_HOUR = 20
MAX_AMOUNT = Decimal(500_000)


class OrderIn(BaseModel):
    """Either a plan and months, or credits. `amount` is what the page showed: a different price is refused."""
    plan_code: str | None = Field(None, max_length=40)
    months: int = Field(1, ge=1, le=12)
    credits: int | None = Field(None, ge=1, le=MAX_CREDITS)
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)

    @model_validator(mode="after")
    def one_thing(self):
        if (self.plan_code is None) == (self.credits is None):
            raise ValueError("Choose a plan or a number of credits")
        if self.months not in TERMS:
            raise ValueError("Plans are sold for 1, 3, 6 or 12 months")
        return self


def order_dict(o: OnlineOrder) -> dict:
    return {"id": str(o.id), "kind": o.kind, "plan_code": o.plan_code, "months": o.months, "credits": o.credits,
            "amount": f"{o.amount:.2f}", "currency": o.currency, "status": o.status, "created_at": o.created_at,
            "paid_at": o.paid_at}


async def _plan_order(session: AsyncSession, caller: Caller, body: OrderIn) -> dict:
    sub = (await session.execute(select(Subscription).where(Subscription.tenant_id == caller.tenant_id)))\
        .scalar_one_or_none()
    plan = (await session.execute(select(Plan).where(Plan.code == body.plan_code))).scalar_one_or_none()
    # A plan that is no longer offered can still be renewed by a showroom that is on it.
    if plan is None or not (plan.is_active or (paid_up(sub, now()) and sub.plan_code == plan.code)):
        raise not_found("Plan")
    current = (await session.execute(select(Plan).where(Plan.code == sub.plan_code))).scalar_one() if sub else None
    c = choice(sub, current, await session.get(PlanSwitch, caller.tenant_id), plan, now())
    if c.action in ("PAY", "RENEW"):
        return {"kind": "PLAN", "plan_code": plan.code, "months": body.months, "currency": plan.currency,
                "amount": term_price(plan.price, body.months)}
    if c.action == "UPGRADE":
        return {"kind": "UPGRADE", "plan_code": plan.code, "from_plan": sub.plan_code, "currency": plan.currency,
                "from_period_end": sub.current_period_end, "amount": c.amount}
    raise conflict("There's nothing to pay for this change. Refresh the page to see your choices.", "NOTHING_TO_PAY")


async def _credit_order(session: AsyncSession, caller: Caller, body: OrderIn) -> dict:
    price = await credit_price(session)
    if price is None:
        raise conflict("Message credits aren't on sale yet.", "CREDITS_NOT_ON_SALE")
    plan = await resolve(session, await session.get(Tenant, caller.tenant_id))
    if plan.standing not in ("TRIAL", "ACTIVE", "GRACE"):
        raise plan.read_only_error(" Pay for a plan first.")
    if not any(plan.allows(key) for key in FEATURE_KEYS.values()):
        raise conflict("Your plan doesn't include sending messages, so credits couldn't be used.", "NO_MESSAGING")
    return {"kind": "CREDITS", "credits": body.credits, "currency": "INR", "amount": price * body.credits}


@router.post("/payments/orders", status_code=201)
async def start(body: OrderIn, caller: Caller = Depends(require_roles(*MANAGERS)),
                session: AsyncSession = Depends(control_session)):
    p = provider()
    if p is None:
        raise conflict("Online payment isn't available yet.", "ONLINE_PAYMENTS_OFF")
    if body.plan_code and caller.role != OWNER:
        raise forbidden("Only an Owner can pay for a plan.")
    recent = (await session.execute(select(func.count()).select_from(OnlineOrder).where(
        OnlineOrder.tenant_id == caller.tenant_id, OnlineOrder.created_at > now() - timedelta(hours=1)))).scalar_one()
    if recent >= ORDERS_AN_HOUR:
        raise AppError("TOO_MANY_REQUESTS", "Too many payments were started. Please try again in an hour.", 429)
    what = await (_plan_order if body.plan_code else _credit_order)(session, caller, body)
    if what["amount"] != body.amount:
        raise conflict("The price has changed. Refresh the page to see the new one.", "PRICE_CHANGED",
                       {"amount": f"{what['amount']:.2f}"})
    if not 1 <= what["amount"] <= MAX_AMOUNT:
        raise conflict(f"One online payment must be between ₹1 and ₹{MAX_AMOUNT:,}.", "AMOUNT_NOT_ALLOWED")
    order_id = uuid.uuid4()
    try:
        provider_order_id = await p.create(str(order_id), what["amount"], what["currency"])
    except ProviderError:
        raise AppError("PAYMENT_PROVIDER_DOWN", "The payment service isn't answering. Nothing was charged; please try "
                                                "again in a few minutes.", 503)
    order = OnlineOrder(id=order_id, tenant_id=caller.tenant_id, provider=p.name, provider_order_id=provider_order_id,
                        requested_by=caller.membership_id, next_check_at=now() + timedelta(seconds=20), **what)
    session.add(order)
    audit(session, actor_type="USER", actor_id=caller.user_id, tenant_id=caller.tenant_id,
          action="ONLINE_PAYMENT_STARTED", target_type="online_order", target_id=order_id,
          summary=f"{what['amount']:.2f} {what['currency']}: {what['kind'].lower()}", ip=caller.ip)
    await session.commit()
    return ok({**order_dict(order), "provider": p.name, "key_id": p.key_id, "provider_order_id": provider_order_id})


async def _order(session: AsyncSession, caller: Caller, order_id: uuid.UUID) -> OnlineOrder:
    order = await session.get(OnlineOrder, order_id)
    if order is None or order.tenant_id != caller.tenant_id or (order.kind != "CREDITS" and caller.role != OWNER):
        raise not_found("Payment")
    return order


@router.get("/payments/orders/{order_id}")
async def look(order_id: uuid.UUID, caller: Caller = Depends(require_roles(*MANAGERS)),
               session: AsyncSession = Depends(control_session)):
    return ok(order_dict(await _order(session, caller, order_id)))


@router.post("/payments/orders/{order_id}/check")
async def check(order_id: uuid.UUID, caller: Caller = Depends(require_roles(*MANAGERS)),
                session: AsyncSession = Depends(control_session)):
    """After the payment page closes: asks for this order to be looked at next, instead of in its turn."""
    order = await _order(session, caller, order_id)
    if order.status == "CREATED" and order.next_check_at > now():
        order.next_check_at = now()
        await session.commit()
    return ok(order_dict(order))


@router.post("/payments/orders/{order_id}/pretend")
async def pretend(order_id: uuid.UUID, caller: Caller = Depends(require_roles(*MANAGERS)),
                  session: AsyncSession = Depends(control_session)):
    """Development only: "pays" an order made with PAYMENTS_BACKEND=test, which production refuses to start with."""
    p = provider()
    order = await _order(session, caller, order_id)
    if p is None or p.name != "test" or order.provider != "test":
        raise not_found("Payment")
    if order.status != "CREATED":
        raise conflict("This payment is already settled.")
    order.provider_payment_id, order.next_check_at = f"test_pay_{order.id}", now()
    await session.commit()
    return ok(order_dict(order))


@router.get("/credits")
async def credits(ctx: Ctx = Depends(business(*MANAGERS))):
    """This month's allowance, where it is heading, the credits left, and what was bought."""
    usage, price = await month_usage(ctx), await credit_price(ctx.control)
    for u in usage.values():
        u["forecast"] = forecast(u["consumed"] + u["reserved"], now()) if u["included"] else None
    entries = (await ctx.control.execute(
        select(CreditEntry, OnlineOrder.amount, UserAccount.full_name)
        .outerjoin(OnlineOrder, OnlineOrder.id == CreditEntry.order_id)
        .outerjoin(TenantMembership, TenantMembership.id == OnlineOrder.requested_by)
        .outerjoin(UserAccount, UserAccount.id == TenantMembership.user_id)
        .where(CreditEntry.tenant_id == ctx.caller.tenant_id).order_by(CreditEntry.created_at.desc()).limit(50)))\
        .tuples().all()
    return ok({"channels": usage, "credits_left": await credits_left(ctx),
               "price": f"{price:.2f}" if price is not None else None, "online_payments": provider() is not None,
               "history": [{"id": str(e.id), "credits": e.credits, "at": e.created_at, "by": name,
                            "amount": f"{amount:.2f}" if amount is not None else None, "reason": e.reason}
                           for e, amount, name in entries]})
