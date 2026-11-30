"""The Owner's view of the showroom's legal identity, and change requests for the Platform Admin to verify.

The verified identity is what quotations print. A request changes nothing until the Platform Admin approves it;
at most one request is pending at a time.
"""
import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from qq.control.audit import audit
from qq.control.db import control_session
from qq.control.legal_identity import LegalIdentityIn, legal_identity_of
from qq.control.models import LegalIdentityChangeRequest
from qq.errors import conflict, not_found, ok
from qq.security import now
from qq.showroom.context import OWNER, Caller, require_roles

router = APIRouter(prefix="/legal-identity", tags=["legal-identity"])


class ChangeRequestIn(BaseModel):
    proposed: LegalIdentityIn
    reason: str = Field(min_length=3, max_length=1000)


def request_dict(r: LegalIdentityChangeRequest) -> dict:
    return {"id": str(r.id), "proposed": r.proposed, "reason": r.reason, "status": r.status,
            "decided_reason": r.decided_reason, "created_at": r.created_at, "decided_at": r.decided_at}


@router.get("")
async def current(caller: Caller = Depends(require_roles(OWNER)), session: AsyncSession = Depends(control_session)):
    return ok(await legal_identity_of(session, caller.tenant_id))


@router.get("/change-requests")
async def requests(caller: Caller = Depends(require_roles(OWNER)), session: AsyncSession = Depends(control_session)):
    rows = (await session.execute(select(LegalIdentityChangeRequest).where(
        LegalIdentityChangeRequest.tenant_id == caller.tenant_id)
        .order_by(LegalIdentityChangeRequest.created_at.desc()))).scalars().all()
    return ok([request_dict(r) for r in rows])


@router.post("/change-requests", status_code=201)
async def request_change(body: ChangeRequestIn, caller: Caller = Depends(require_roles(OWNER)),
                         session: AsyncSession = Depends(control_session)):
    from qq.control.models import Tenant
    from qq.control.team import ensure_writable

    await ensure_writable(session, await session.get(Tenant, caller.tenant_id))
    req = LegalIdentityChangeRequest(tenant_id=caller.tenant_id, proposed=body.proposed.model_dump(),
                                     reason=body.reason, requested_by=caller.membership_id)
    session.add(req)
    try:
        await session.flush()
    except IntegrityError:
        raise conflict("A change request is already waiting for review. Withdraw it first.", "REQUEST_PENDING")
    audit(session, actor_type="USER", actor_id=caller.user_id, tenant_id=caller.tenant_id,
          action="LEGAL_IDENTITY_CHANGE_REQUESTED", target_type="legal_identity_request", target_id=req.id,
          ip=caller.ip)
    await session.commit()
    return ok(request_dict(req))


@router.post("/change-requests/{request_id}/withdraw")
async def withdraw(request_id: uuid.UUID, caller: Caller = Depends(require_roles(OWNER)),
                   session: AsyncSession = Depends(control_session)):
    req = await session.get(LegalIdentityChangeRequest, request_id, with_for_update=True)
    if req is None or req.tenant_id != caller.tenant_id:
        raise not_found("Change request")
    if req.status != "PENDING":
        raise conflict(f"This request is already {req.status.lower()}.")
    req.status, req.decided_at = "WITHDRAWN", now()
    await session.commit()
    return ok(request_dict(req))
