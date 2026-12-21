"""Platform Admin billing: record payments, list them, and schedule or undo a cancellation at period end."""
import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from qq.types import Moment
from qq.admin.auth import AdminContext, current_admin
from qq.control.audit import audit
from qq.control.billing import billing_view, payment_dict, record_payment
from qq.control.billing_notices import queue_notice
from qq.control.db import control_session
from qq.control.entitlements import standing_of
from qq.control.models import Plan, PlanSwitch, Subscription, SubscriptionEvent, SubscriptionPayment, Tenant
from qq.control.orders import paid_up
from qq.errors import AppError, conflict, not_found, ok
from qq.security import now

router = APIRouter(dependencies=[Depends(current_admin)])


class PaymentIn(BaseModel):
    amount: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    months: int = Field(1, ge=1, le=12)
    method: str = Field(pattern="^(UPI|BANK_TRANSFER|CASH|CHEQUE|CARD|OTHER)$")
    reference: str = Field(min_length=3, max_length=100)
    paid_at: Moment | None = None
    price_override_reason: str | None = Field(None, max_length=500)


class CancelIn(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


async def _locked(session: AsyncSession, tenant_id: uuid.UUID) -> tuple[Tenant, Subscription]:
    tenant = await session.get(Tenant, tenant_id)
    if tenant is None:
        raise not_found("Showroom")
    sub = (await session.execute(select(Subscription).where(Subscription.tenant_id == tenant_id)
                                 .with_for_update())).scalar_one_or_none()
    if sub is None:
        raise conflict("Assign a plan before recording payments.")
    return tenant, sub


@router.post("/showrooms/{tenant_id}/payments", status_code=201)
async def add_payment(tenant_id: uuid.UUID, body: PaymentIn, ctx: AdminContext = Depends(current_admin),
                      session: AsyncSession = Depends(control_session)):
    tenant, sub = await _locked(session, tenant_id)
    if tenant.status == "CLOSED":
        raise conflict("This showroom is closed. Reopen it before recording a payment.")
    # Months added while a cheaper plan is waiting for the period end are months on that plan.
    switch = await session.get(PlanSwitch, tenant_id) if paid_up(sub, now()) else None
    plan = (await session.execute(select(Plan).where(Plan.code == (switch.plan_code if switch else sub.plan_code))))\
        .scalar_one()
    paid_at = body.paid_at or now()
    if paid_at.tzinfo is None:
        raise AppError("VALIDATION_ERROR", "paid_at must include a timezone offset.", 422)
    if paid_at > now():
        raise AppError("VALIDATION_ERROR", "A payment can't be dated in the future.", 422)
    was_read_only = standing_of(tenant, sub) == "READ_ONLY"
    payment, previous = record_payment(session, tenant, sub, plan, amount=body.amount, months=body.months,
                                       method=body.method, reference=body.reference, paid_at=paid_at,
                                       override_reason=body.price_override_reason, admin_id=ctx.admin_id)
    try:
        await session.flush()
    except IntegrityError:
        raise conflict("A payment with this reference is already recorded for this showroom.", "DUPLICATE")
    audit(session, actor_type="ADMIN", actor_id=ctx.admin_id, tenant_id=tenant.id, action="PAYMENT_RECORDED",
          target_type="subscription_payment", target_id=payment.id,
          summary=f"{payment.amount} for {payment.months} month(s), {previous} -> ACTIVE", ip=ctx.ip)
    if was_read_only or previous in ("PAST_DUE", "GRACE", "CANCELLED"):
        await queue_notice(session, tenant, "REACTIVATED", sub.current_period_end)
    await session.commit()
    return ok({"payment": payment_dict(payment), "subscription": billing_view(sub, now(), tenant)})


@router.get("/showrooms/{tenant_id}/payments")
async def payments(tenant_id: uuid.UUID, session: AsyncSession = Depends(control_session)):
    tenant = await session.get(Tenant, tenant_id)
    if tenant is None:
        raise not_found("Showroom")
    rows = (await session.execute(select(SubscriptionPayment).where(SubscriptionPayment.tenant_id == tenant_id)
                                  .order_by(SubscriptionPayment.paid_at.desc()))).scalars().all()
    sub = (await session.execute(select(Subscription).where(Subscription.tenant_id == tenant_id))).scalar_one_or_none()
    return ok({"subscription": billing_view(sub, now(), tenant), "payments": [payment_dict(p) for p in rows]})


@router.post("/showrooms/{tenant_id}/subscription/cancel")
async def cancel_at_period_end(tenant_id: uuid.UUID, body: CancelIn, ctx: AdminContext = Depends(current_admin),
                               session: AsyncSession = Depends(control_session)):
    """The subscription ends when the paid period does (then read-only), with no overdue or grace stages."""
    tenant, sub = await _locked(session, tenant_id)
    if sub.status != "ACTIVE":
        raise conflict("Only an active subscription can be scheduled to end.")
    sub.cancel_at_period_end = True
    session.add(SubscriptionEvent(tenant_id=tenant.id, kind="CANCELLATION_SCHEDULED", new_value="period_end",
                                  actor=f"admin:{ctx.admin_id}", reason=body.reason))
    audit(session, actor_type="ADMIN", actor_id=ctx.admin_id, tenant_id=tenant.id,
          action="SUBSCRIPTION_CANCELLATION_SCHEDULED", target_type="subscription", target_id=tenant.id,
          summary=body.reason, ip=ctx.ip)
    await session.commit()
    return ok(billing_view(sub, now(), tenant))


@router.post("/showrooms/{tenant_id}/subscription/resume")
async def resume(tenant_id: uuid.UUID, ctx: AdminContext = Depends(current_admin),
                 session: AsyncSession = Depends(control_session)):
    tenant, sub = await _locked(session, tenant_id)
    if not sub.cancel_at_period_end:
        raise conflict("No cancellation is scheduled.")
    sub.cancel_at_period_end = False
    session.add(SubscriptionEvent(tenant_id=tenant.id, kind="CANCELLATION_UNDONE", actor=f"admin:{ctx.admin_id}"))
    audit(session, actor_type="ADMIN", actor_id=ctx.admin_id, tenant_id=tenant.id, action="SUBSCRIPTION_RESUMED",
          target_type="subscription", target_id=tenant.id, ip=ctx.ip)
    await session.commit()
    return ok(billing_view(sub, now(), tenant))
