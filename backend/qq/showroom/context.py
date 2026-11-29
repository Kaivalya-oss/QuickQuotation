"""Who is calling, and for which showroom: resolved on every request from the server-side session.

The token names a session; the session names the showroom. The role comes from the live membership row,
not the token, so a role change or deactivation takes effect on the very next request. Nothing the client
sends (path, query, body or header) can choose the showroom.
"""
import uuid
from dataclasses import dataclass

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from qq.control.db import control_session
from qq.control.models import Tenant, TenantMembership, UserAccount, UserSession
from qq.errors import AppError, forbidden, unauthorized
from qq.security import SHOWROOM_AUDIENCE, now, read_jwt

OWNER, HEAD_OF_SALES, SALESPERSON = "OWNER", "HEAD_OF_SALES", "SALESPERSON"
ALL_ROLES = (OWNER, HEAD_OF_SALES, SALESPERSON)
MANAGERS = (OWNER, HEAD_OF_SALES)


@dataclass(frozen=True)
class Caller:
    user_id: uuid.UUID
    email: str
    full_name: str | None
    session_id: uuid.UUID
    tenant_id: uuid.UUID | None
    tenant_status: str | None
    membership_id: uuid.UUID | None
    role: str | None
    ip: str | None


_ENDED = "Your session has ended. Please sign in again."


async def current_caller(request: Request, session: AsyncSession = Depends(control_session)) -> Caller:
    """Any signed-in user, with or without a showroom selected."""
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        raise unauthorized()
    claims = read_jwt(header[7:].strip(), SHOWROOM_AUDIENCE)
    try:
        sid = uuid.UUID(claims["sid"])
    except (KeyError, ValueError):
        raise unauthorized()
    row = await session.get(UserSession, sid)
    if row is None or row.revoked_at or row.expires_at <= now() or str(row.user_id) != claims["sub"]:
        raise unauthorized(_ENDED, "SESSION_REVOKED")
    user = await session.get(UserAccount, row.user_id)
    if user is None or user.status != "ACTIVE":
        raise unauthorized(_ENDED, "SESSION_REVOKED")
    tenant_status = membership_id = role = None
    if row.tenant_id is not None:
        membership = await _active_membership(session, row.user_id, row.tenant_id)
        if membership is None:
            # Deactivated or removed: end this session now.
            row.revoked_at, row.revoked_reason = now(), "MEMBERSHIP_ENDED"
            await session.commit()
            raise unauthorized(_ENDED, "SESSION_REVOKED")
        tenant = await session.get(Tenant, row.tenant_id)
        tenant_status, membership_id, role = tenant.status, membership.id, membership.role
    return Caller(user_id=user.id, email=user.email, full_name=user.full_name, session_id=row.id,
                  tenant_id=row.tenant_id, tenant_status=tenant_status, membership_id=membership_id, role=role,
                  ip=request.client.host if request.client else None)


async def _active_membership(session: AsyncSession, user_id, tenant_id) -> TenantMembership | None:
    from sqlalchemy import select

    return (await session.execute(select(TenantMembership).where(
        TenantMembership.user_id == user_id, TenantMembership.tenant_id == tenant_id,
        TenantMembership.status == "ACTIVE"))).scalar_one_or_none()


def _check_tenant(caller: Caller) -> None:
    if caller.tenant_id is None:
        raise AppError("SHOWROOM_NOT_SELECTED", "Choose a showroom first.", 403)
    if caller.tenant_status == "SUSPENDED":
        raise forbidden("This showroom is suspended. Contact QuickQuotation support.", "SHOWROOM_SUSPENDED")
    if caller.tenant_status == "CLOSED":
        raise forbidden("This showroom is closed.", "SHOWROOM_SUSPENDED")


async def showroom_caller(caller: Caller = Depends(current_caller)) -> Caller:
    """A member of a selected showroom that isn't suspended (account and setup routes)."""
    _check_tenant(caller)
    return caller


async def open_showroom_caller(caller: Caller = Depends(current_caller)) -> Caller:
    """A member of a showroom that is open for business (database ready and an Owner joined)."""
    _check_tenant(caller)
    if caller.tenant_status != "ACTIVE":
        raise forbidden("This showroom isn't ready yet.", "SHOWROOM_NOT_READY")
    return caller


def require_roles(*roles: str, open_only: bool = False):
    base = open_showroom_caller if open_only else showroom_caller

    async def dependency(caller: Caller = Depends(base)) -> Caller:
        if caller.role not in roles:
            raise forbidden()
        return caller

    return dependency
