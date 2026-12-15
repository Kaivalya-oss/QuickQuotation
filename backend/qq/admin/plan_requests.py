"""Platform Admin: Owners' requests to change plan. Approving switches the plan at once, exactly as assigning it on
the showroom's page does; taking the payment is a separate step."""
import uuid

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from qq.admin.auth import AdminContext, current_admin
from qq.admin.showrooms import change_plan, find_plan, find_tenant
from qq.control.audit import audit
from qq.control.billing_notices import queue_notice
from qq.control.db import control_session
from qq.control.models import PlanChangeRequest, Subscription, Tenant
from qq.errors import conflict, not_found, ok
from qq.security import now
from qq.showroom.plans import request_dict

router = APIRouter(dependencies=[Depends(current_admin)])


class RejectIn(BaseModel):
    reason: str = Field(min_length=3, max_length=1000)


@router.get("/plan-requests")
async def list_requests(status: str = Query("PENDING", pattern="^(PENDING|APPROVED|REJECTED|WITHDRAWN)$"),
                        session: AsyncSession = Depends(control_session)):
    rows = (await session.execute(
        select(PlanChangeRequest, Tenant.name, Subscription.status)
        .join(Tenant, Tenant.id == PlanChangeRequest.tenant_id)
        .outerjoin(Subscription, Subscription.tenant_id == Tenant.id)
        .where(PlanChangeRequest.status == status).order_by(PlanChangeRequest.created_at.desc()).limit(200)))\
        .tuples().all()
    return ok([{**request_dict(r), "tenant_id": str(r.tenant_id), "showroom": name, "subscription_status": sub}
               for r, name, sub in rows])


async def _pending(session: AsyncSession, request_id: uuid.UUID) -> tuple[PlanChangeRequest, Tenant]:
    req = await session.get(PlanChangeRequest, request_id)
    if req is None:
        raise not_found("Request")
    tenant = await find_tenant(session, req.tenant_id, lock=True)  # the showroom first, as everywhere else
    await session.refresh(req, with_for_update=True)
    if req.status != "PENDING":
        raise conflict(f"This request is already {req.status.lower()}.")
    return req, tenant


async def _decide(session: AsyncSession, req: PlanChangeRequest, tenant: Tenant, ctx: AdminContext, status: str,
                  reason: str | None) -> None:
    req.status, req.decided_by, req.decided_reason, req.decided_at = status, ctx.admin_id, reason, now()
    audit(session, actor_type="ADMIN", actor_id=ctx.admin_id, tenant_id=tenant.id, action=f"PLAN_REQUEST_{status}",
          target_type="plan_request", target_id=req.id, summary=f"{req.from_plan} -> {req.to_plan}", ip=ctx.ip)
    await queue_notice(session, tenant, f"PLAN_{status}", req.decided_at)


@router.post("/plan-requests/{request_id}/approve")
async def approve(request_id: uuid.UUID, ctx: AdminContext = Depends(current_admin),
                  session: AsyncSession = Depends(control_session)):
    req, tenant = await _pending(session, request_id)
    await change_plan(session, tenant, await find_plan(session, req.to_plan), ctx)
    await _decide(session, req, tenant, ctx, "APPROVED", None)
    await session.commit()
    return ok(request_dict(req))


@router.post("/plan-requests/{request_id}/reject")
async def reject(request_id: uuid.UUID, body: RejectIn, ctx: AdminContext = Depends(current_admin),
                 session: AsyncSession = Depends(control_session)):
    req, tenant = await _pending(session, request_id)
    await _decide(session, req, tenant, ctx, "REJECTED", body.reason)
    await session.commit()
    return ok(request_dict(req))
