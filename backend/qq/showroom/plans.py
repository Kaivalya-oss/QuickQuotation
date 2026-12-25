"""The Owner's view of the plans on offer. With online payments on, choosing one is paid for in showroom/payments.py,
or for a cheaper plan waits for the period end (control/orders.py). With them off, the Owner asks and the Platform
Admin decides. Open even when the showroom is read-only: that is when someone most needs it."""
import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from qq.control.audit import audit
from qq.control.billing import TERMS, term_price, terms_of
from qq.control.db import control_session
from qq.control.entitlements import CATALOGUE, Kind, never_paid
from qq.control.models import Plan, PlanChangeRequest, PlanEntitlement, PlanSwitch, Subscription, Tenant
from qq.control.orders import choice, paid_up
from qq.errors import conflict, not_found, ok
from qq.payments import provider
from qq.security import now
from qq.showroom.context import OWNER, Caller, require_roles

router = APIRouter(prefix="/plans", tags=["plans"])


class PlanRequestIn(BaseModel):
    plan_code: str = Field(max_length=40)
    months: int = 1
    note: str | None = Field(None, max_length=1000)

    @field_validator("months")
    @classmethod
    def on_offer(cls, months: int) -> int:
        if months not in TERMS:
            raise ValueError("Plans are sold for 1, 3, 6 or 12 months")
        return months


class SwitchIn(BaseModel):
    plan_code: str = Field(max_length=40)


def request_dict(r: PlanChangeRequest) -> dict:
    return {"id": str(r.id), "from_plan": r.from_plan, "to_plan": r.to_plan, "note": r.note, "status": r.status,
            "decided_reason": r.decided_reason, "created_at": r.created_at, "decided_at": r.decided_at}


async def _subscription(session: AsyncSession, tenant_id: uuid.UUID) -> Subscription | None:
    return (await session.execute(select(Subscription).where(Subscription.tenant_id == tenant_id)))\
        .scalar_one_or_none()


@router.get("")
async def plans(caller: Caller = Depends(require_roles(OWNER)), session: AsyncSession = Depends(control_session)):
    sub = await _subscription(session, caller.tenant_id)
    tenant = await session.get(Tenant, caller.tenant_id)
    # A plan that is no longer offered still shows for a showroom that is paid up on it, so it can add months.
    keeps = sub.plan_code if provider() is not None and paid_up(sub, now()) else None
    offered = (await session.execute(select(Plan).where(or_(Plan.is_active, Plan.code == keeps))
                                     .order_by(Plan.price, Plan.code))).scalars().all()
    grants: dict[str, dict] = {p.code: {} for p in offered}
    for g in (await session.execute(select(PlanEntitlement).where(PlanEntitlement.plan_code.in_(list(grants)))))\
            .scalars():
        grants[g.plan_code][g.feature_key] = g.value
    latest = (await session.execute(select(PlanChangeRequest).where(PlanChangeRequest.tenant_id == caller.tenant_id)
                                    .order_by(PlanChangeRequest.created_at.desc()).limit(1))).scalar_one_or_none()
    current = (await session.execute(select(Plan).where(Plan.code == sub.plan_code))).scalar_one() if sub else None
    switch, at, online = await session.get(PlanSwitch, caller.tenant_id), now(), provider() is not None

    def action(p: Plan) -> dict:
        c = choice(sub, current, switch, p, at)
        return {"action": c.action, "amount": f"{c.amount:.2f}" if c.amount is not None else None}

    return ok({
        "online_payments": online,
        "paid_until": sub.current_period_end if paid_up(sub, at) else None,
        "switch": {"plan_code": switch.plan_code, "effective_at": switch.effective_at,
                   "can_cancel": sub.current_period_end <= switch.effective_at} if switch else None,
        "current_plan": sub.plan_code if sub else None, "paid": not never_paid(sub),
        "trial_ends_at": tenant.trial_ends_at if never_paid(sub) else None,
        "request": request_dict(latest) if latest else None,
        "features": [{"key": f.key, "label": f.label, "kind": f.kind.value, "available": f.available}
                     for f in CATALOGUE.values()],
        "plans": [{"code": p.code, "name": p.name, "price": f"{p.price:.2f}", "currency": p.currency,
                   "description": p.description, "terms": terms_of(p.price), **(action(p) if online else {}),
                   "values": {f.key: True if f.kind == Kind.CORE else grants[p.code].get(f.key, f.base)
                              for f in CATALOGUE.values()}} for p in offered]})


@router.post("/requests", status_code=201)
async def ask(body: PlanRequestIn, caller: Caller = Depends(require_roles(OWNER)),
              session: AsyncSession = Depends(control_session)):
    plan = (await session.execute(select(Plan).where(Plan.code == body.plan_code, Plan.is_active)))\
        .scalar_one_or_none()
    if plan is None:
        raise not_found("Plan")
    sub = await _subscription(session, caller.tenant_id)
    # Asking for the plan one is already down for makes sense before paying, or after the subscription ended.
    if sub is not None and sub.plan_code == plan.code and sub.status in ("ACTIVE", "PAST_DUE", "GRACE"):
        raise conflict(f"You're already on the {plan.name} plan.", "SAME_PLAN")
    note = (body.note or "").strip()
    if body.months > 1:  # the Platform Admin sees this first, with the price the Owner was shown
        note = f"For {body.months} months: Rs {term_price(plan.price, body.months):.2f}. {note}".strip()
    req = PlanChangeRequest(tenant_id=caller.tenant_id, from_plan=sub.plan_code if sub else None, to_plan=plan.code,
                            note=note or None, requested_by=caller.membership_id)
    session.add(req)
    try:
        await session.flush()
    except IntegrityError:
        raise conflict("You already have a request waiting. Withdraw it first.", "REQUEST_PENDING")
    audit(session, actor_type="USER", actor_id=caller.user_id, tenant_id=caller.tenant_id, action="PLAN_REQUESTED",
          target_type="plan_request", target_id=req.id, summary=f"{req.from_plan} -> {req.to_plan}", ip=caller.ip)
    await session.commit()
    return ok(request_dict(req))


@router.post("/switch", status_code=201)
async def switch_later(body: SwitchIn, caller: Caller = Depends(require_roles(OWNER)),
                       session: AsyncSession = Depends(control_session)):
    """Moves to a cheaper plan when the paid period ends. Nothing to pay and nothing lost until then."""
    if provider() is None:
        raise conflict("Online plan changes aren't available yet. Please ask for the plan instead.", "ONLINE_PAYMENTS_OFF")
    plan = (await session.execute(select(Plan).where(Plan.code == body.plan_code, Plan.is_active)))\
        .scalar_one_or_none()
    if plan is None:
        raise not_found("Plan")
    sub = await _subscription(session, caller.tenant_id)
    current = (await session.execute(select(Plan).where(Plan.code == sub.plan_code))).scalar_one() if sub else None
    waiting = await session.get(PlanSwitch, caller.tenant_id)
    if choice(sub, current, waiting, plan, now()).action != "SWITCH":
        raise conflict("This change can't be put off to the end of the paid period. Refresh the page to see your "
                       "choices.", "NOT_A_LATER_CHANGE")
    old, ends = sub.plan_code, sub.current_period_end
    session.add(PlanSwitch(tenant_id=caller.tenant_id, plan_code=plan.code, effective_at=ends,
                           requested_by=caller.membership_id))
    audit(session, actor_type="USER", actor_id=caller.user_id, tenant_id=caller.tenant_id,
          action="PLAN_CHANGE_SCHEDULED", target_type="subscription", target_id=caller.tenant_id,
          summary=f"{old} -> {plan.code} at the end of the paid period", ip=caller.ip)
    try:
        await session.commit()
    except IntegrityError:
        raise conflict("A change of plan is already waiting.", "SWITCH_WAITING")
    return ok({"plan_code": body.plan_code, "effective_at": ends})


@router.delete("/switch")
async def cancel_switch(caller: Caller = Depends(require_roles(OWNER)),
                        session: AsyncSession = Depends(control_session)):
    waiting = await session.get(PlanSwitch, caller.tenant_id)
    if waiting is None:
        raise not_found("Change of plan")
    sub = await _subscription(session, caller.tenant_id)
    if sub.current_period_end > waiting.effective_at:
        raise conflict("You've already paid for months on the new plan, so this change can't be cancelled here. "
                       "Please contact us.", "SWITCH_PAID")
    await session.delete(waiting)
    audit(session, actor_type="USER", actor_id=caller.user_id, tenant_id=caller.tenant_id,
          action="PLAN_CHANGE_CANCELLED", target_type="subscription", target_id=caller.tenant_id, ip=caller.ip)
    await session.commit()
    return ok({"cancelled": True})


@router.post("/requests/{request_id}/withdraw")
async def withdraw(request_id: uuid.UUID, caller: Caller = Depends(require_roles(OWNER)),
                   session: AsyncSession = Depends(control_session)):
    req = await session.get(PlanChangeRequest, request_id, with_for_update=True)
    if req is None or req.tenant_id != caller.tenant_id:
        raise not_found("Request")
    if req.status != "PENDING":
        raise conflict(f"This request is already {req.status.lower()}.")
    req.status, req.decided_at = "WITHDRAWN", now()
    await session.commit()
    return ok(request_dict(req))
