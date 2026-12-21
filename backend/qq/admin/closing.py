"""Platform Admin: closing a showroom that has left, and reopening it before its data is deleted.

Closing locks everyone out at once and sets the date its data is deleted for good. Until then it can be reopened as it
was. The provisioning service does the deleting (provisioning/removal.py).
"""
import logging
import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from qq import mail
from qq.admin.auth import AdminContext, current_admin
from qq.admin.showrooms import _summary, find_tenant
from qq.control.audit import audit
from qq.control.billing import ist_date
from qq.control.db import control_session
from qq.control.models import TenantDatabase, TenantMembership, UserAccount
from qq.control.team import refresh_activation
from qq.errors import AppError, conflict, ok
from qq.security import now

router = APIRouter(dependencies=[Depends(current_admin)])
log = logging.getLogger("qq.admin.closing")
MIN_DAYS, DEFAULT_DAYS, MAX_DAYS = 7, 90, 365
GONE = ("DELETING", "DELETED")


class CloseIn(BaseModel):
    reason: str = Field(min_length=3, max_length=500)
    confirm_name: str = Field(max_length=200)
    delete_after_days: int = Field(DEFAULT_DAYS, ge=MIN_DAYS, le=MAX_DAYS)


@router.post("/showrooms/{tenant_id}/close")
async def close(tenant_id: uuid.UUID, body: CloseIn, ctx: AdminContext = Depends(current_admin),
                session: AsyncSession = Depends(control_session)):
    tenant = await find_tenant(session, tenant_id, lock=True)
    if tenant.status == "CLOSED":
        raise conflict("This showroom is already closed.")
    if body.confirm_name.strip() != tenant.name.strip():
        raise AppError("NAME_MISMATCH", "That isn't this showroom's name. Type it exactly.", 422)
    tenant.status, tenant.suspended_reason = "CLOSED", None
    tenant.closed_at, tenant.closed_reason = now(), body.reason
    tenant.delete_after = tenant.closed_at + timedelta(days=body.delete_after_days)
    audit(session, actor_type="ADMIN", actor_id=ctx.admin_id, action="SHOWROOM_CLOSED", tenant_id=tenant.id,
          target_type="tenant", target_id=tenant.id, summary=body.reason,
          details={"delete_after": tenant.delete_after.isoformat()}, ip=ctx.ip)
    owners = (await session.execute(select(UserAccount.email).join(
        TenantMembership, TenantMembership.user_id == UserAccount.id).where(
        TenantMembership.tenant_id == tenant.id, TenantMembership.role == "OWNER",
        TenantMembership.status == "ACTIVE"))).scalars().all()
    db = await session.get(TenantDatabase, tenant.id)
    keeps_own = db is not None and db.held_by == "CUSTOMER"
    await session.commit()
    told = 0
    for email in owners:
        try:
            await mail.send(mail.showroom_closed_mail(email, tenant.name, ist_date(tenant.delete_after),
                                                      keeps_own))
            told += 1
        except Exception:
            log.exception("Couldn't email an Owner that showroom %s was closed", tenant.id)
    return ok({**await _summary(session, tenant), "owners": len(owners), "owners_told": told})


@router.post("/showrooms/{tenant_id}/reopen")
async def reopen(tenant_id: uuid.UUID, ctx: AdminContext = Depends(current_admin),
                 session: AsyncSession = Depends(control_session)):
    tenant = await find_tenant(session, tenant_id, lock=True)
    if tenant.status != "CLOSED":
        raise conflict("This showroom isn't closed.")
    db = await session.get(TenantDatabase, tenant.id, with_for_update=True)
    if tenant.deleted_at is not None or (db is not None and db.state in GONE):
        raise conflict("This showroom's data has been deleted, so it can't be reopened.", "SHOWROOM_DELETED")
    tenant.closed_at = tenant.closed_reason = tenant.delete_after = None
    tenant.status = "PROVISIONING"
    await refresh_activation(session, tenant)
    audit(session, actor_type="ADMIN", actor_id=ctx.admin_id, action="SHOWROOM_REOPENED", tenant_id=tenant.id,
          target_type="tenant", target_id=tenant.id, ip=ctx.ip)
    await session.commit()
    return ok(await _summary(session, tenant))
