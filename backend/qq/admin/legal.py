"""Platform Admin: set a showroom's legal identity directly, or approve/reject an Owner's change request.
Either way the identity becomes verified by the Platform Admin."""
import uuid

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from qq.admin.auth import AdminContext, current_admin
from qq.control.audit import audit
from qq.control.db import control_session
from qq.control.legal_identity import LegalIdentityIn, apply, identity_dict
from qq.control.models import LegalIdentityChangeRequest, Tenant, TenantLegalIdentity
from qq.errors import conflict, not_found, ok
from qq.security import now
from qq.showroom.legal import request_dict

router = APIRouter(dependencies=[Depends(current_admin)])


class DecisionIn(BaseModel):
    reason: str | None = Field(None, max_length=1000)


class RejectIn(BaseModel):
    reason: str = Field(min_length=3, max_length=1000)


async def _set(session: AsyncSession, tenant_id: uuid.UUID, data: LegalIdentityIn, admin_id: uuid.UUID) -> dict:
    row = await session.get(TenantLegalIdentity, tenant_id, with_for_update=True)
    if row is None:
        row = TenantLegalIdentity(tenant_id=tenant_id, verified_at=now())
        session.add(row)
    apply(row, data)
    row.verified_at, row.verified_by = now(), admin_id
    await session.flush()
    return identity_dict(row)


@router.get("/showrooms/{tenant_id}/legal-identity")
async def get_identity(tenant_id: uuid.UUID, session: AsyncSession = Depends(control_session)):
    if await session.get(Tenant, tenant_id) is None:
        raise not_found("Showroom")
    return ok(identity_dict(await session.get(TenantLegalIdentity, tenant_id)))


@router.put("/showrooms/{tenant_id}/legal-identity")
async def set_identity(tenant_id: uuid.UUID, body: LegalIdentityIn, ctx: AdminContext = Depends(current_admin),
                       session: AsyncSession = Depends(control_session)):
    if await session.get(Tenant, tenant_id) is None:
        raise not_found("Showroom")
    data = await _set(session, tenant_id, body, ctx.admin_id)
    audit(session, actor_type="ADMIN", actor_id=ctx.admin_id, tenant_id=tenant_id, action="LEGAL_IDENTITY_SET",
          target_type="legal_identity", target_id=tenant_id, ip=ctx.ip)
    await session.commit()
    return ok(data)


@router.get("/legal-identity-requests")
async def list_requests(status: str | None = Query("PENDING", pattern="^(PENDING|APPROVED|REJECTED|WITHDRAWN)$"),
                        session: AsyncSession = Depends(control_session)):
    query = select(LegalIdentityChangeRequest, Tenant.name).join(Tenant, Tenant.id == LegalIdentityChangeRequest.tenant_id)
    if status:
        query = query.where(LegalIdentityChangeRequest.status == status)
    rows = (await session.execute(query.order_by(LegalIdentityChangeRequest.created_at))).tuples().all()
    return ok([{**request_dict(r), "tenant_id": str(r.tenant_id), "showroom": name} for r, name in rows])


async def _pending(session: AsyncSession, request_id: uuid.UUID) -> LegalIdentityChangeRequest:
    req = await session.get(LegalIdentityChangeRequest, request_id, with_for_update=True)
    if req is None:
        raise not_found("Change request")
    if req.status != "PENDING":
        raise conflict(f"This request is already {req.status.lower()}.")
    return req


@router.post("/legal-identity-requests/{request_id}/approve")
async def approve(request_id: uuid.UUID, body: DecisionIn, ctx: AdminContext = Depends(current_admin),
                  session: AsyncSession = Depends(control_session)):
    req = await _pending(session, request_id)
    identity = await _set(session, req.tenant_id, LegalIdentityIn(**req.proposed), ctx.admin_id)
    req.status, req.decided_by, req.decided_reason, req.decided_at = "APPROVED", ctx.admin_id, body.reason, now()
    audit(session, actor_type="ADMIN", actor_id=ctx.admin_id, tenant_id=req.tenant_id,
          action="LEGAL_IDENTITY_APPROVED", target_type="legal_identity_request", target_id=req.id, ip=ctx.ip)
    await session.commit()
    return ok({"request": request_dict(req), "legal_identity": identity})


@router.post("/legal-identity-requests/{request_id}/reject")
async def reject(request_id: uuid.UUID, body: RejectIn, ctx: AdminContext = Depends(current_admin),
                 session: AsyncSession = Depends(control_session)):
    req = await _pending(session, request_id)
    req.status, req.decided_by, req.decided_reason, req.decided_at = "REJECTED", ctx.admin_id, body.reason, now()
    audit(session, actor_type="ADMIN", actor_id=ctx.admin_id, tenant_id=req.tenant_id,
          action="LEGAL_IDENTITY_REJECTED", target_type="legal_identity_request", target_id=req.id, ip=ctx.ip)
    await session.commit()
    return ok(request_dict(req))
