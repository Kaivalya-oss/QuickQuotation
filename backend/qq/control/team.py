"""Membership rules shared by the admin and showroom APIs: invitations, the staff limit, activation."""
import re
import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from qq.control.entitlements import resolve, trial_end
from qq.control.models import Tenant, TenantDatabase, TenantMembership
from qq.errors import forbidden
from qq.security import new_token, now, sha256
from qq.settings import get_settings

STAFF_ROLES = ("HEAD_OF_SALES", "SALESPERSON")


async def lock_tenant(session: AsyncSession, tenant_id: uuid.UUID) -> Tenant:
    """Row-locks the showroom so membership changes are counted one after another."""
    return (await session.execute(select(Tenant).where(Tenant.id == tenant_id).with_for_update())).scalar_one()


@dataclass(frozen=True)
class StaffUsage:
    count: int
    limit: int

    @property
    def over_limit(self) -> bool:
        return self.count > self.limit

    def as_dict(self) -> dict:
        return {"count": self.count, "limit": self.limit, "over_limit": self.over_limit}


async def staff_usage(session: AsyncSession, tenant: Tenant, exclude: uuid.UUID | None = None) -> StaffUsage:
    """Heads of Sales and Salespersons who are active, or invited with an unexpired invitation. Owners never count."""
    query = select(func.count(TenantMembership.id)).where(
        TenantMembership.tenant_id == tenant.id,
        TenantMembership.role.in_(STAFF_ROLES),
        or_(TenantMembership.status == "ACTIVE",
            and_(TenantMembership.status == "INVITED", TenantMembership.invitation_expires_at > now())))
    if exclude is not None:
        query = query.where(TenantMembership.id != exclude)
    count = (await session.execute(query)).scalar_one()
    return StaffUsage(count=count, limit=(await resolve(session, tenant)).limit("team.max_staff"))


async def ensure_room_for_staff(session: AsyncSession, tenant: Tenant, exclude: uuid.UUID | None = None) -> None:
    """Call with the tenant row locked. Refuses one more staff member at or over the plan's limit."""
    usage = await staff_usage(session, tenant, exclude)
    if usage.count >= usage.limit:
        raise forbidden(f"Your plan allows {usage.limit} staff (Heads of Sales and Salespersons) and you have "
                        f"{usage.count}. Deactivate someone or move to a larger plan.", "PLAN_STAFF_LIMIT",
                        {"limit": usage.limit, "count": usage.count})


async def invite(session: AsyncSession, tenant: Tenant, email: str, role: str,
                 invited_by: uuid.UUID | None) -> tuple[TenantMembership, str]:
    """Creates or renews an invitation. Renewing replaces the old token. Returns (membership, raw token)."""
    email = email.strip().lower()
    existing = (await session.execute(select(TenantMembership).where(
        TenantMembership.tenant_id == tenant.id, TenantMembership.email == email))).scalar_one_or_none()
    if existing is not None and existing.status != "INVITED":
        from qq.errors import conflict

        raise conflict("This person is already a member of the showroom.", "ALREADY_MEMBER")
    if role in STAFF_ROLES:
        await ensure_room_for_staff(session, tenant, exclude=existing.id if existing else None)
    token = new_token("inv_")
    expires = now() + timedelta(hours=get_settings().invitation_ttl_hours)
    if existing is None:
        existing = TenantMembership(tenant_id=tenant.id, email=email, role=role, status="INVITED",
                                    invited_by=invited_by)
        session.add(existing)
    existing.role, existing.invited_by = role, invited_by
    existing.invitation_token_hash, existing.invitation_expires_at = sha256(token), expires
    await session.flush()
    return existing, token


async def ensure_writable(session: AsyncSession, tenant: Tenant) -> None:
    """Read-only showrooms (trial or subscription ended) can't add or restore access or change records. Removing access
    (deactivating someone) stays possible."""
    plan = await resolve(session, tenant)
    if plan.standing == "READ_ONLY":
        raise plan.read_only_error()


async def refresh_activation(session: AsyncSession, tenant: Tenant) -> None:
    """A showroom opens only when its database is READY and an Owner has accepted. Call with the row locked."""
    if tenant.status in ("SUSPENDED", "CLOSED"):
        return
    db = await session.get(TenantDatabase, tenant.id)
    if db is None or db.state != "READY":
        tenant.status = "PROVISIONING"
        return
    owner = (await session.execute(select(TenantMembership.id).where(
        TenantMembership.tenant_id == tenant.id, TenantMembership.role == "OWNER",
        TenantMembership.status == "ACTIVE").limit(1))).first()
    if owner is None:
        tenant.status = "AWAITING_OWNER"
        return
    tenant.status = "ACTIVE"
    if tenant.activated_at is None:
        tenant.activated_at = now()
        tenant.trial_ends_at = trial_end(tenant.activated_at)


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60]
    return slug or "showroom"


def member_dict(m: TenantMembership, full_name: str | None = None) -> dict:
    return {"id": str(m.id), "user_id": str(m.user_id) if m.user_id else None, "email": m.email,
            "full_name": full_name, "role": m.role, "status": m.status, "invited_at": m.created_at,
            "invitation_expires_at": m.invitation_expires_at if m.status == "INVITED" else None,
            "joined_at": m.joined_at, "deactivated_at": m.deactivated_at}
