"""What an Owner can pay for online, and what a payment does once the provider confirms it.

    not paid up (trial, overdue, ended)   any plan, for 1, 3, 6 or 12 months (billing.TERMS); it starts straight away
    paid up, same plan                    more months, added to the end
    paid up, dearer plan                  the price difference for the days left; it changes straight away
    paid up, cheaper plan                 nothing to pay; it changes when the paid period ends (plan_switches)

With a cheaper plan waiting, more months are bought on that plan, and moving up means cancelling the change first.
Only the jobs service applies payments. If things changed between ordering and paying so that the order no longer
fits, nothing is guessed: the order is marked ATTENTION and the Platform Admin refunds it or sorts it out by hand.
"""
import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from qq.control.audit import audit
from qq.control.billing import _event, add_months, advance, ist_date, ist_midnight, record_payment
from qq.control.billing_notices import queue_notice
from qq.control.models import (CreditEntry, OnlineOrder, Plan, PlanChangeRequest, PlanSwitch, Subscription,
                               SubscriptionPayment, Tenant)

CENT = Decimal("0.01")
MAX_CREDITS = 100_000


def paid_up(sub: Subscription | None, at: datetime) -> bool:
    return (sub is not None and sub.status == "ACTIVE" and sub.current_period_end is not None
            and sub.current_period_end > at)


def upgrade_price(old: Decimal, new: Decimal, period_end: datetime, at: datetime) -> Decimal:
    """The monthly difference for the time left, today included. A part month is charged by its days."""
    today, months = ist_midnight(ist_date(at)), 0
    while add_months(period_end, -(months + 1)) >= today:
        months += 1
    end = add_months(period_end, -months)
    days, month_days = (end - today).days, (end - add_months(period_end, -(months + 1))).days
    return ((new - old) * (months + Decimal(days) / month_days)).quantize(CENT, ROUND_HALF_UP)


@dataclass(frozen=True)
class Choice:
    """What choosing a plan means today: PAY, RENEW, UPGRADE, SWITCH (at the paid
    period end), CURRENT (on it until then) or BLOCKED (cancel the waiting change first). `amount` is for one
    month, or in all for an upgrade."""
    action: str
    amount: Decimal | None = None


def choice(sub: Subscription | None, current: Plan | None, switch: PlanSwitch | None, target: Plan,
           at: datetime) -> Choice:
    if not paid_up(sub, at):
        return Choice("PAY", target.price)
    if switch is not None:
        if target.code == switch.plan_code:
            return Choice("RENEW", target.price)
        return Choice("CURRENT" if target.code == sub.plan_code else "BLOCKED")
    if target.code == sub.plan_code:
        return Choice("RENEW", target.price)
    if target.price > current.price:
        return Choice("UPGRADE", upgrade_price(current.price, target.price, sub.current_period_end, at))
    return Choice("SWITCH")


async def apply_switch(session: AsyncSession, sub: Subscription, at: datetime) -> bool:
    """Puts a waiting move to a cheaper plan into effect once its day has come. Call with the subscription locked."""
    switch = await session.get(PlanSwitch, sub.tenant_id, populate_existing=True)
    if switch is None or switch.effective_at > at:
        return False
    _event(session, sub, "PLAN_CHANGED", sub.plan_code, switch.plan_code, "system", "Chosen by the Owner")
    audit(session, actor_type="SYSTEM", action="SUBSCRIPTION_PLAN_SET", tenant_id=sub.tenant_id,
          target_type="subscription", target_id=sub.tenant_id, summary=f"{sub.plan_code} -> {switch.plan_code}")
    sub.plan_code = switch.plan_code
    await session.delete(switch)
    await session.flush()
    return True


async def apply(session: AsyncSession, order: OnlineOrder, payment_id: str, at: datetime) -> None:
    """Gives a showroom what it paid for. Call with the order locked and still CREATED; the caller commits."""
    order.provider_payment_id, order.paid_at = payment_id, at
    tenant = await session.get(Tenant, order.tenant_id)
    problem = "The showroom is closed." if tenant.status == "CLOSED" else (
        await _credits(session, order) if order.kind == "CREDITS" else await _plan(session, tenant, order, at))
    order.status, order.problem = ("ATTENTION" if problem else "DONE"), problem
    what = f"{order.credits} credits" if order.kind == "CREDITS" else f"{order.kind.lower()} {order.plan_code}"
    audit(session, actor_type="SYSTEM", action="ONLINE_PAYMENT_" + ("STUCK" if problem else "RECEIVED"),
          tenant_id=tenant.id, target_type="online_order", target_id=order.id,
          summary=f"{order.amount} {order.currency}: {what}")
    if problem:
        return
    if order.kind == "PLAN":
        sub = await _subscription(session, tenant.id)
        await queue_notice(session, tenant, "REACTIVATED", sub.current_period_end)
    else:
        await queue_notice(session, tenant, "CREDITS_ADDED" if order.kind == "CREDITS" else "PLAN_UPGRADED", at)


async def _credits(session: AsyncSession, order: OnlineOrder) -> None:
    session.add(CreditEntry(tenant_id=order.tenant_id, credits=order.credits, order_id=order.id))


async def _subscription(session: AsyncSession, tenant_id: uuid.UUID) -> Subscription | None:
    return (await session.execute(select(Subscription).where(Subscription.tenant_id == tenant_id)
                                  .with_for_update())).scalar_one_or_none()


async def _plan(session: AsyncSession, tenant: Tenant, order: OnlineOrder, at: datetime) -> str | None:
    """Applies a plan payment, or returns why it can't be."""
    plan = (await session.execute(select(Plan).where(Plan.code == order.plan_code))).scalar_one_or_none()
    if plan is None:
        return f"The plan {order.plan_code} no longer exists."
    sub = await _subscription(session, tenant.id)
    if sub is not None:
        await apply_switch(session, sub, at)
        advance(session, sub, at)
    switch = await session.get(PlanSwitch, tenant.id)
    if order.kind == "UPGRADE":
        if not paid_up(sub, at) or switch or sub.plan_code != order.from_plan \
                or sub.current_period_end != order.from_period_end:
            return "The subscription changed after this upgrade was ordered."
        session.add(SubscriptionPayment(
            tenant_id=tenant.id, plan_code=plan.code, amount=order.amount, currency=order.currency, months=0,
            method="ONLINE", reference=order.provider_payment_id, paid_at=at, period_start=ist_midnight(ist_date(at)),
            period_end=sub.current_period_end))
        _event(session, sub, "PAYMENT_RECORDED", None, f"{order.amount} upgrade", "online", order.provider_payment_id)
        _event(session, sub, "PLAN_CHANGED", sub.plan_code, plan.code, "online", "Upgrade paid online")
        sub.plan_code = plan.code
    else:
        if paid_up(sub, at):
            if plan.code != (switch.plan_code if switch else sub.plan_code):
                return "The showroom is paid up on another plan."
        else:
            if sub is None:
                sub = Subscription(tenant_id=tenant.id, plan_code=plan.code, status="PENDING")
                session.add(sub)
                await session.flush()
            if switch is not None:
                await session.delete(switch)
            if sub.plan_code != plan.code:
                _event(session, sub, "PLAN_CHANGED", sub.plan_code, plan.code, "online", "Chosen when paying online")
                sub.plan_code = plan.code
        record_payment(session, tenant, sub, plan, amount=order.amount, months=order.months, method="ONLINE",
                       reference=order.provider_payment_id, paid_at=at, override_reason=None, admin_id=None)
    # Asking for a plan is pointless once one has been paid for.
    await session.execute(update(PlanChangeRequest).where(
        PlanChangeRequest.tenant_id == tenant.id, PlanChangeRequest.status == "PENDING")
        .values(status="WITHDRAWN", decided_at=at))
    await session.flush()
    return None
