"""The Owner's view of the plans on offer, and requests to change plan. Open even when the showroom is read-only:
that is when someone most needs it. Nothing changes until the Platform Admin approves a request."""
import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from qq.control.audit import audit
from qq.control.db import control_session
from qq.control.entitlements import CATALOGUE, Kind, never_paid
from qq.control.models import Plan, PlanChangeRequest, PlanEntitlement, Subscription, Tenant
from qq.errors import conflict, not_found, ok
from qq.security import now
from qq.showroom.context import OWNER, Caller, require_roles

router = APIRouter(prefix="/plans", tags=["plans"])


class PlanRequestIn(BaseModel):
    plan_code: str = Field(max_length=40)
    note: str | None = Field(None, max_length=1000)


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
    offered = (await session.execute(select(Plan).where(Plan.is_active).order_by(Plan.price, Plan.code)))\
        .scalars().all()
    grants: dict[str, dict] = {p.code: {} for p in offered}
    for g in (await session.execute(select(PlanEntitlement).where(PlanEntitlement.plan_code.in_(list(grants)))))\
            .scalars():
        grants[g.plan_code][g.feature_key] = g.value
    latest = (await session.execute(select(PlanChangeRequest).where(PlanChangeRequest.tenant_id == caller.tenant_id)
                                    .order_by(PlanChangeRequest.created_at.desc()).limit(1))).scalar_one_or_none()
    return ok({
        "current_plan": sub.plan_code if sub else None, "paid": not never_paid(sub),
        "trial_ends_at": tenant.trial_ends_at if never_paid(sub) else None,
        "request": request_dict(latest) if latest else None,
        "features": [{"key": f.key, "label": f.label, "kind": f.kind.value, "available": f.available}
                     for f in CATALOGUE.values()],
        "plans": [{"code": p.code, "name": p.name, "price": f"{p.price:.2f}", "currency": p.currency,
                   "description": p.description,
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
    req = PlanChangeRequest(tenant_id=caller.tenant_id, from_plan=sub.plan_code if sub else None, to_plan=plan.code,
                            note=(body.note or "").strip() or None, requested_by=caller.membership_id)
    session.add(req)
    try:
        await session.flush()
    except IntegrityError:
        raise conflict("You already have a request waiting. Withdraw it first.", "REQUEST_PENDING")
    audit(session, actor_type="USER", actor_id=caller.user_id, tenant_id=caller.tenant_id, action="PLAN_REQUESTED",
          target_type="plan_request", target_id=req.id, summary=f"{req.from_plan} -> {req.to_plan}", ip=caller.ip)
    await session.commit()
    return ok(request_dict(req))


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
