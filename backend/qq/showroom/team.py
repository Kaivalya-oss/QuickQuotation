"""Showroom team management, invitation acceptance, and the showroom's view of its plan.

Owner: invites any role, deactivates/reactivates anyone (except the last Owner), changes roles.
Head of Sales: invites, deactivates and reactivates Salespersons only.
"""
import uuid

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from qq import mail
from qq.control import throttle
from qq.control.audit import audit
from qq.control.db import control_session
from qq.control.entitlements import resolve
from qq.control.models import Subscription, Tenant, TenantMembership, UserAccount, UserSession
from qq.control.team import (STAFF_ROLES, ensure_room_for_staff, ensure_writable, invite, lock_tenant, member_dict,
                             refresh_activation, staff_usage)
from qq.errors import AppError, conflict, forbidden, not_found, ok
from qq.passwords import check_new_password
from qq.security import hash_password, now, sha256, verify_password
from qq.settings import get_settings
from qq.showroom.auth import open_session
from qq.showroom.context import ALL_ROLES, HEAD_OF_SALES, MANAGERS, OWNER, Caller, require_roles

router = APIRouter(tags=["showroom-team"])


class InviteIn(BaseModel):
    email: EmailStr
    role: str = Field(pattern=r"^(OWNER|HEAD_OF_SALES|SALESPERSON)$")


class RoleIn(BaseModel):
    role: str = Field(pattern=r"^(OWNER|HEAD_OF_SALES|SALESPERSON)$")


class AcceptIn(BaseModel):
    token: str = Field(min_length=10, max_length=200)
    password: str = Field(min_length=1, max_length=256)
    full_name: str | None = Field(None, min_length=1, max_length=120)


def _may_manage(caller: Caller, target_role: str) -> None:
    if caller.role == OWNER:
        return
    if caller.role == HEAD_OF_SALES and target_role == "SALESPERSON":
        return
    raise forbidden("You can only manage Salespersons." if caller.role == HEAD_OF_SALES
                    else "You don't have permission to do that.")


async def _member(session: AsyncSession, caller: Caller, member_id: uuid.UUID) -> TenantMembership:
    m = await session.get(TenantMembership, member_id, with_for_update=True)
    if m is None or m.tenant_id != caller.tenant_id:
        raise not_found("Member")
    return m


async def _active_owner_count(session: AsyncSession, tenant_id) -> int:
    return (await session.execute(select(func.count()).select_from(TenantMembership).where(
        TenantMembership.tenant_id == tenant_id, TenantMembership.role == OWNER,
        TenantMembership.status == "ACTIVE"))).scalar_one()


async def _end_sessions(session: AsyncSession, m: TenantMembership, reason: str) -> None:
    if m.user_id:
        await session.execute(update(UserSession).where(UserSession.user_id == m.user_id,
                                                        UserSession.tenant_id == m.tenant_id,
                                                        UserSession.revoked_at.is_(None))
                              .values(revoked_at=now(), revoked_reason=reason))


@router.get("/tenants/current/members")
async def members(caller: Caller = Depends(require_roles(*MANAGERS)), session: AsyncSession = Depends(control_session)):
    rows = (await session.execute(select(TenantMembership, UserAccount.full_name)
                                  .outerjoin(UserAccount, UserAccount.id == TenantMembership.user_id)
                                  .where(TenantMembership.tenant_id == caller.tenant_id)
                                  .order_by(TenantMembership.role, TenantMembership.email))).tuples().all()
    return ok([member_dict(m, n) for m, n in rows])


@router.post("/tenants/current/invitations", status_code=201)
async def create_invitation(body: InviteIn, caller: Caller = Depends(require_roles(*MANAGERS)),
                            session: AsyncSession = Depends(control_session)):
    _may_manage(caller, body.role)
    tenant = await lock_tenant(session, caller.tenant_id)
    await ensure_writable(session, tenant)
    membership, token = await invite(session, tenant, body.email, body.role, caller.user_id)
    audit(session, actor_type="USER", actor_id=caller.user_id, tenant_id=tenant.id, action="MEMBER_INVITED",
          target_type="membership", target_id=membership.id, details={"role": body.role}, ip=caller.ip)
    await session.commit()
    sent = await mail.try_send(mail.invitation_mail(membership.email, tenant.name, body.role, token))
    data = {**member_dict(membership), "email_sent": sent}
    if get_settings().expose_invitation_token and not get_settings().is_production:
        data["invitation_token"] = token
    return ok(data)


@router.post("/tenants/current/members/{member_id}/deactivate")
async def deactivate(member_id: uuid.UUID, caller: Caller = Depends(require_roles(*MANAGERS)),
                     session: AsyncSession = Depends(control_session)):
    await lock_tenant(session, caller.tenant_id)
    m = await _member(session, caller, member_id)
    _may_manage(caller, m.role)
    if m.id == caller.membership_id:
        raise conflict("You can't deactivate yourself.")
    if m.status == "DEACTIVATED":
        return ok(member_dict(m))
    if m.role == OWNER and m.status == "ACTIVE" and await _active_owner_count(session, m.tenant_id) <= 1:
        raise conflict("A showroom needs at least one active Owner.", "LAST_OWNER")
    m.status, m.deactivated_at, m.deactivated_by = "DEACTIVATED", now(), caller.user_id
    m.invitation_token_hash = None
    await _end_sessions(session, m, "DEACTIVATED")
    audit(session, actor_type="USER", actor_id=caller.user_id, tenant_id=m.tenant_id, action="MEMBER_DEACTIVATED",
          target_type="membership", target_id=m.id, ip=caller.ip)
    await session.commit()
    released = await _release_work(session, m, caller)
    return ok({**member_dict(m), "released": released})


async def _release_work(session: AsyncSession, m: TenantMembership, caller: Caller) -> dict | None:
    """Approved 2026-11-30: a deactivated member's open leads, follow-ups and test rides become unassigned.
    This runs in the showroom's own database after the membership change has committed; there is no
    cross-database transaction, so if it fails here the reminder job's repair pass finishes it later."""
    import logging

    from qq.showroom.ownership import release_and_tell_managers
    from qq.showroom.tenant_db import session_for

    managers = set((await session.execute(select(TenantMembership.id).where(
        TenantMembership.tenant_id == m.tenant_id, TenantMembership.status == "ACTIVE",
        TenantMembership.role.in_(MANAGERS)))).scalars().all())
    try:
        async with await session_for(m.tenant_id) as db:
            counts = await release_and_tell_managers(db, m.id, caller.membership_id, managers,
                                                     m.deactivated_at.isoformat())
            await db.commit()
            return counts
    except Exception:
        logging.getLogger("qq.team").exception("Releasing work of membership %s failed; the job will retry", m.id)
        return None


@router.post("/tenants/current/members/{member_id}/reactivate")
async def reactivate(member_id: uuid.UUID, caller: Caller = Depends(require_roles(*MANAGERS)),
                     session: AsyncSession = Depends(control_session)):
    tenant = await lock_tenant(session, caller.tenant_id)
    await ensure_writable(session, tenant)
    m = await _member(session, caller, member_id)
    _may_manage(caller, m.role)
    if m.status != "DEACTIVATED":
        raise conflict("Only deactivated members can be reactivated.")
    if m.user_id is None:
        raise conflict("This person never accepted their invitation. Invite them again instead.")
    if m.role in STAFF_ROLES:
        await ensure_room_for_staff(session, tenant, exclude=m.id)
    m.status, m.deactivated_at, m.deactivated_by = "ACTIVE", None, None
    audit(session, actor_type="USER", actor_id=caller.user_id, tenant_id=m.tenant_id, action="MEMBER_REACTIVATED",
          target_type="membership", target_id=m.id, ip=caller.ip)
    await session.commit()
    return ok(member_dict(m))


@router.put("/tenants/current/members/{member_id}/role")
async def change_role(member_id: uuid.UUID, body: RoleIn, caller: Caller = Depends(require_roles(OWNER)),
                      session: AsyncSession = Depends(control_session)):
    tenant = await lock_tenant(session, caller.tenant_id)
    await ensure_writable(session, tenant)
    m = await _member(session, caller, member_id)
    if m.id == caller.membership_id:
        raise conflict("You can't change your own role.")
    if m.role == body.role:
        return ok(member_dict(m))
    if m.role == OWNER and m.status == "ACTIVE" and await _active_owner_count(session, m.tenant_id) <= 1:
        raise conflict("A showroom needs at least one active Owner.", "LAST_OWNER")
    if body.role in STAFF_ROLES and m.role not in STAFF_ROLES and m.status != "DEACTIVATED":
        await ensure_room_for_staff(session, tenant, exclude=m.id)
    old, m.role = m.role, body.role
    audit(session, actor_type="USER", actor_id=caller.user_id, tenant_id=m.tenant_id, action="MEMBER_ROLE_CHANGED",
          target_type="membership", target_id=m.id, summary=f"{old} -> {body.role}", ip=caller.ip)
    await session.commit()
    return ok(member_dict(m))


@router.get("/staff-usage")
async def get_staff_usage(caller: Caller = Depends(require_roles(*MANAGERS)),
                          session: AsyncSession = Depends(control_session)):
    tenant = await session.get(Tenant, caller.tenant_id)
    return ok((await staff_usage(session, tenant)).as_dict())


@router.get("/entitlements")
async def entitlements(caller: Caller = Depends(require_roles(*ALL_ROLES)),
                       session: AsyncSession = Depends(control_session)):
    tenant = await session.get(Tenant, caller.tenant_id)
    return ok((await resolve(session, tenant)).as_dict())


@router.get("/subscription")
async def subscription(caller: Caller = Depends(require_roles(OWNER)), session: AsyncSession = Depends(control_session)):
    from qq.control.models import Plan

    row = (await session.execute(select(Subscription, Plan).join(Plan, Plan.code == Subscription.plan_code)
                                 .where(Subscription.tenant_id == caller.tenant_id))).first()
    from qq.control.billing import billing_view, payment_dict
    from qq.control.models import SubscriptionPayment

    tenant = await session.get(Tenant, caller.tenant_id)
    if row is None:  # no plan chosen yet; there may still be a free trial
        return ok({"plan_code": None, "plan_name": None, "price": None, "currency": None, "status": None,
                   "current_period_end": None, "grace_until": None, "billing": billing_view(None, now(), tenant),
                   "payments": []})
    sub, plan = row

    payments = (await session.execute(select(SubscriptionPayment).where(
        SubscriptionPayment.tenant_id == caller.tenant_id).order_by(SubscriptionPayment.paid_at.desc())
        .limit(12))).scalars().all()
    return ok({"plan_code": plan.code, "plan_name": plan.name, "price": f"{plan.price:.2f}", "currency": plan.currency,
               "status": sub.status, "current_period_end": sub.current_period_end, "grace_until": sub.grace_until,
               "billing": billing_view(sub, now(), tenant), "payments": [payment_dict(p) for p in payments]})


@router.get("/tenants/current/setup-status")
async def setup_status(caller: Caller = Depends(require_roles(*ALL_ROLES)),
                       session: AsyncSession = Depends(control_session)):
    from qq.control.models import TenantDatabase

    tenant = await session.get(Tenant, caller.tenant_id)
    db = await session.get(TenantDatabase, tenant.id)
    owner_joined = await _active_owner_count(session, tenant.id) > 0
    ready = db is not None and db.state == "READY"
    return ok({"showroom_status": tenant.status, "database_ready": ready, "owner_accepted": owner_joined,
               "steps": [{"key": "database", "done": ready}, {"key": "owner", "done": owner_joined}]})


@router.get("/tenants/current/database/health")
async def database_health(caller: Caller = Depends(require_roles(*MANAGERS)),
                          session: AsyncSession = Depends(control_session)):
    from qq.control.models import TenantDatabase

    db = await session.get(TenantDatabase, caller.tenant_id)
    status = "READY" if db and db.state == "READY" else "FAILED" if db and db.state == "FAILED" else "PROVISIONING"
    return ok({"status": status, "checked_at": now()})


# ---------- accepting an invitation (public) ----------

@router.post("/invitations/accept")
async def accept(body: AcceptIn, request: Request, session: AsyncSession = Depends(control_session)):
    invalid = AppError("INVITATION_INVALID", "This invitation link is invalid or has expired. Ask for a new one.", 400)
    m = (await session.execute(select(TenantMembership).where(
        TenantMembership.invitation_token_hash == sha256(body.token)).with_for_update())).scalar_one_or_none()
    if m is None or m.status != "INVITED" or m.invitation_expires_at is None or m.invitation_expires_at <= now():
        raise invalid
    tenant = await lock_tenant(session, m.tenant_id)
    if tenant.status in ("SUSPENDED", "CLOSED"):
        raise invalid
    user = (await session.execute(select(UserAccount).where(UserAccount.email == m.email))).scalar_one_or_none()
    # Guessing an existing account's password here counts towards the same limit as guessing at sign-in. The
    # invitation's row is locked, so simultaneous guesses are counted one at a time.
    keys = [f"acct:{m.email.lower()}", f"ip:{request.client.host if request.client else '-'}"]
    if user is None:
        await check_new_password(body.password)
        user = UserAccount(email=m.email, full_name=body.full_name, password_hash=hash_password(body.password))
        session.add(user)
        await session.flush()
    else:
        # An existing account joins another showroom with its current password; the link can't reset it.
        await throttle.ensure_not_locked(session, keys)
        if not verify_password(user.password_hash, body.password) or user.status != "ACTIVE":
            await throttle.record_failure(session, keys)
            raise AppError("INVITATION_PASSWORD_MISMATCH",
                           "You already have a QuickQuotation account. Enter its password to join.", 401)
        await throttle.clear(session, keys)
    if m.role in STAFF_ROLES:
        await ensure_room_for_staff(session, tenant, exclude=m.id)
    m.user_id, m.status, m.joined_at, m.invitation_token_hash = user.id, "ACTIVE", now(), None
    await session.flush()
    await refresh_activation(session, tenant)
    audit(session, actor_type="USER", actor_id=user.id, tenant_id=tenant.id, action="INVITATION_ACCEPTED",
          target_type="membership", target_id=m.id, details={"role": m.role},
          ip=request.client.host if request.client else None)
    data = await open_session(session, user, request, tenant_id=tenant.id)
    await session.commit()
    return ok(data)
