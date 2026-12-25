"""Platform Admin: showrooms, plans, entitlements, subscriptions, activity. Never reads showroom business
data or any database credential."""
import math
import uuid
from typing import Literal
from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from qq import mail
from qq.types import Moment, Text
from qq.admin.auth import AdminContext, current_admin
from qq.control.audit import audit
from qq.control.billing import terms_of
from qq.control.db import control_session
from qq.control.entitlements import CATALOGUE, Kind, never_paid, resolve, validate_grants
from qq.control.models import (Plan, PlanEntitlement, PlanSwitch, PlatformAuditLog, Subscription, SubscriptionEvent, Tenant,
                               TenantDatabase, TenantMembership, UserAccount)
from qq.control.team import invite, member_dict, refresh_activation, slugify, staff_usage
from qq.errors import AppError, conflict, not_found, ok
from qq.provisioning.worker import names_for, retry
from qq.secrets_store import owner_secret_store, secret_store
from qq.settings import get_settings

router = APIRouter(dependencies=[Depends(current_admin)])


# ---------- schemas ----------

class ShowroomIn(BaseModel):
    name: Text(120, min_length=2)
    slug: str | None = Field(None, pattern=r"^[a-z0-9][a-z0-9-]{1,78}[a-z0-9]$")
    owner_email: EmailStr
    plan_code: str | None = Field(None, max_length=40)
    # CUSTOMER: on their own server. It waits until the details are entered with "sudo qq connect-database".
    database_held_by: Literal["PLATFORM", "CUSTOMER"] = "PLATFORM"


class ReasonIn(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class OwnerInviteIn(BaseModel):
    email: EmailStr | None = None


class PlanIn(BaseModel):
    code: str = Field(pattern=r"^[A-Z][A-Z0-9_]{1,39}$")
    name: Text(100, min_length=2)
    price: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    description: str | None = Field(None, max_length=1000)


class PlanPatch(BaseModel):
    name: Text(100, min_length=2) | None = None
    price: Decimal | None = Field(None, ge=0, max_digits=12, decimal_places=2)
    description: str | None = Field(None, max_length=1000)
    is_active: bool | None = None


class EntitlementsIn(BaseModel):
    features: dict[str, bool | int]


class AssignPlanIn(BaseModel):
    plan_code: str = Field(max_length=40)


class SubscriptionStatusIn(BaseModel):
    status: str = Field(pattern=r"^(PENDING|ACTIVE|PAST_DUE|GRACE|CANCELLED)$")
    current_period_end: Moment | None = None
    grace_until: Moment | None = None
    reason: str | None = Field(None, max_length=500)


# ---------- helpers ----------

def _page(items: list, total: int, page: int, page_size: int) -> dict:
    return {"items": items, "total": total, "page": page, "page_size": page_size,
            "pages": max(1, math.ceil(total / page_size)) if total else 0}


async def find_tenant(session: AsyncSession, tenant_id: uuid.UUID, lock: bool = False) -> Tenant:
    if lock:  # row-locked, as lock_tenant does, but a missing showroom is "not found" rather than a crash
        tenant = (await session.execute(select(Tenant).where(Tenant.id == tenant_id).with_for_update()))\
            .scalar_one_or_none()
    else:
        tenant = await session.get(Tenant, tenant_id)
    if tenant is None:
        raise not_found("Showroom")
    return tenant


async def find_plan(session: AsyncSession, code: str) -> Plan:
    plan = (await session.execute(select(Plan).where(Plan.code == code))).scalar_one_or_none()
    if plan is None:
        raise not_found("Plan")
    return plan


def _plan_dict(p: Plan) -> dict:
    return {"code": p.code, "name": p.name, "price": f"{p.price:.2f}", "terms": terms_of(p.price), "currency": p.currency,
            "description": p.description, "is_active": p.is_active}


async def _summary(session: AsyncSession, t: Tenant) -> dict:
    db = await session.get(TenantDatabase, t.id)
    sub = (await session.execute(select(Subscription).where(Subscription.tenant_id == t.id))).scalar_one_or_none()
    return {"id": str(t.id), "name": t.name, "slug": t.slug, "status": t.status, "created_at": t.created_at,
            "activated_at": t.activated_at, "trial_ends_at": t.trial_ends_at if never_paid(sub) else None,
            "suspended_reason": t.suspended_reason, "closed_at": t.closed_at, "closed_reason": t.closed_reason,
            "delete_after": t.delete_after, "deleted_at": t.deleted_at,
            "provisioning": None if db is None else {"state": db.state, "held_by": db.held_by, "host": db.host, "attempts": db.provisioning_attempts,
                                                     "last_error_code": db.last_error_code,
                                                     "failed_at_state": db.failed_at_state},
            "subscription": None if sub is None else {"plan_code": sub.plan_code, "status": sub.status}}


def _sub_event(session, tenant_id, kind, old, new, actor: AdminContext, reason=None):
    session.add(SubscriptionEvent(tenant_id=tenant_id, kind=kind, old_value=old, new_value=new,
                                  actor=f"admin:{actor.admin_id}", reason=reason))


# ---------- dashboard and activity ----------

NO_PLAN = "NO_PLAN"
_NO_PLAN = and_(Subscription.id.is_(None), Tenant.status != "CLOSED")


@router.get("/dashboard")
async def dashboard(session: AsyncSession = Depends(control_session)):
    by_status = dict((await session.execute(select(Tenant.status, func.count()).group_by(Tenant.status))).tuples().all())
    failed = (await session.execute(select(func.count()).select_from(TenantDatabase)
                                    .where(TenantDatabase.state == "FAILED"))).scalar_one()
    subs = dict((await session.execute(select(Subscription.status, func.count()).group_by(Subscription.status)))
                .tuples().all())
    plans = dict((await session.execute(select(Subscription.plan_code, func.count()).group_by(Subscription.plan_code)))
                 .tuples().all())
    # Showrooms created with "Choose later" have no subscription record until a plan is assigned.
    no_plan = (await session.execute(select(func.count()).select_from(Tenant).outerjoin(
        Subscription, Subscription.tenant_id == Tenant.id).where(_NO_PLAN))).scalar_one()
    if no_plan:
        subs[NO_PLAN] = no_plan
    return ok({"showrooms": {"total": sum(by_status.values()), "by_status": by_status, "provisioning_failed": failed},
               "subscriptions": {"by_status": subs, "by_plan": plans}})


@router.get("/activity")
async def activity(page: int = Query(1, ge=1, le=100_000), page_size: int = Query(20, ge=1, le=100),
                   session: AsyncSession = Depends(control_session)):
    total = (await session.execute(select(func.count()).select_from(PlatformAuditLog))).scalar_one()
    rows = (await session.execute(select(PlatformAuditLog, Tenant.name)
                                  .outerjoin(Tenant, Tenant.id == PlatformAuditLog.tenant_id)
                                  .order_by(PlatformAuditLog.created_at.desc())
                                  .offset((page - 1) * page_size).limit(page_size))).tuples().all()
    return ok(_page([{"id": str(r.id), "actor_type": r.actor_type, "action": r.action, "tenant_id":
                      str(r.tenant_id) if r.tenant_id else None, "showroom": name, "target_type": r.target_type,
                      "target_id": r.target_id, "summary": r.summary, "at": r.created_at} for r, name in rows],
                    total, page, page_size))


# ---------- showrooms ----------

@router.get("/showrooms")
async def list_showrooms(status: str | None = None, search: str | None = Query(None, max_length=100),
                         page: int = Query(1, ge=1, le=100_000), page_size: int = Query(20, ge=1, le=100),
                         session: AsyncSession = Depends(control_session)):
    query = select(Tenant)
    if status:
        query = query.where(Tenant.status == status)
    if search:
        like = f"%{search.replace('%', '').replace('_', '')}%"
        query = query.where(or_(Tenant.name.ilike(like), Tenant.slug.ilike(like)))
    total = (await session.execute(select(func.count()).select_from(query.subquery()))).scalar_one()
    rows = (await session.execute(query.order_by(Tenant.created_at.desc()).offset((page - 1) * page_size)
                                  .limit(page_size))).scalars().all()
    return ok(_page([await _summary(session, t) for t in rows], total, page, page_size))


@router.post("/showrooms", status_code=201)
async def create_showroom(body: ShowroomIn, ctx: AdminContext = Depends(current_admin),
                          session: AsyncSession = Depends(control_session)):
    plan = await find_plan(session, body.plan_code) if body.plan_code else None
    tenant = Tenant(name=body.name.strip(), slug=body.slug or f"{slugify(body.name)}-{uuid.uuid4().hex[:6]}",
                    status="PROVISIONING")
    session.add(tenant)
    try:
        await session.flush()
    except IntegrityError:
        raise conflict("That slug is already in use.", "DUPLICATE")
    session.add(TenantDatabase(tenant_id=tenant.id, cluster_ref=get_settings().cluster_ref,
                               held_by=body.database_held_by,
                               state="AWAITING_DETAILS" if body.database_held_by == "CUSTOMER" else "REQUESTED",
                               runtime_secret_ref=secret_store().new_ref(),
                               owner_secret_ref=owner_secret_store().new_ref(),
                               **names_for(tenant.id)))
    if plan is not None:
        session.add(Subscription(tenant_id=tenant.id, plan_code=plan.code, status="PENDING"))
        _sub_event(session, tenant.id, "PLAN_CHANGED", None, plan.code, ctx)
    membership, token = await invite(session, tenant, body.owner_email, "OWNER", None)
    audit(session, actor_type="ADMIN", actor_id=ctx.admin_id, action="SHOWROOM_CREATED", tenant_id=tenant.id,
          target_type="tenant", target_id=tenant.id, summary=tenant.name, ip=ctx.ip)
    await session.commit()
    sent = await mail.try_send(mail.invitation_mail(membership.email, tenant.name, "OWNER", token))
    data = {**await _summary(session, tenant), "email_sent": sent}
    if get_settings().expose_invitation_token and not get_settings().is_production:
        data["invitation_token"] = token
    return ok(data)


@router.get("/showrooms/{tenant_id}/overview")
async def overview(tenant_id: uuid.UUID, session: AsyncSession = Depends(control_session)):
    tenant = await find_tenant(session, tenant_id)
    rows = (await session.execute(select(TenantMembership, UserAccount.full_name)
                                  .outerjoin(UserAccount, UserAccount.id == TenantMembership.user_id)
                                  .where(TenantMembership.tenant_id == tenant.id, TenantMembership.role == "OWNER")
                                  )).tuples().all()
    return ok({**await _summary(session, tenant), "owners": [member_dict(m, n) for m, n in rows],
               "staff_usage": (await staff_usage(session, tenant)).as_dict(),
               "entitlements": (await resolve(session, tenant)).as_dict()})


@router.post("/showrooms/{tenant_id}/owner-invitation")
async def owner_invitation(tenant_id: uuid.UUID, body: OwnerInviteIn, ctx: AdminContext = Depends(current_admin),
                           session: AsyncSession = Depends(control_session)):
    """Sends a new Owner invitation (to a new address, or again to a pending one). Earlier links stop working."""
    tenant = await find_tenant(session, tenant_id, lock=True)
    if tenant.status == "CLOSED":
        raise conflict("This showroom is closed.")
    email = body.email
    if email is None:
        pending = (await session.execute(select(TenantMembership).where(
            TenantMembership.tenant_id == tenant.id, TenantMembership.role == "OWNER",
            TenantMembership.status == "INVITED").order_by(TenantMembership.created_at.desc()))).scalars().first()
        if pending is None:
            raise AppError("BAD_REQUEST", "No pending Owner invitation. Give an email address.", 400)
        email = pending.email
    membership, token = await invite(session, tenant, email, "OWNER", None)
    audit(session, actor_type="ADMIN", actor_id=ctx.admin_id, action="OWNER_INVITED", tenant_id=tenant.id,
          target_type="membership", target_id=membership.id, ip=ctx.ip)
    await session.commit()
    sent = await mail.try_send(mail.invitation_mail(membership.email, tenant.name, "OWNER", token))
    data = {**member_dict(membership), "email_sent": sent}
    if get_settings().expose_invitation_token and not get_settings().is_production:
        data["invitation_token"] = token
    return ok(data)


@router.post("/showrooms/{tenant_id}/suspend")
async def suspend(tenant_id: uuid.UUID, body: ReasonIn, ctx: AdminContext = Depends(current_admin),
                  session: AsyncSession = Depends(control_session)):
    tenant = await find_tenant(session, tenant_id, lock=True)
    if tenant.status == "CLOSED":
        raise conflict("This showroom is closed.")
    tenant.status, tenant.suspended_reason = "SUSPENDED", body.reason
    audit(session, actor_type="ADMIN", actor_id=ctx.admin_id, action="SHOWROOM_SUSPENDED", tenant_id=tenant.id,
          target_type="tenant", target_id=tenant.id, summary=body.reason, ip=ctx.ip)
    await session.commit()
    return ok(await _summary(session, tenant))


@router.post("/showrooms/{tenant_id}/reactivate")
async def reactivate(tenant_id: uuid.UUID, ctx: AdminContext = Depends(current_admin),
                     session: AsyncSession = Depends(control_session)):
    tenant = await find_tenant(session, tenant_id, lock=True)
    if tenant.status != "SUSPENDED":
        raise conflict("This showroom isn't suspended.")
    tenant.status, tenant.suspended_reason = "PROVISIONING", None
    await refresh_activation(session, tenant)
    audit(session, actor_type="ADMIN", actor_id=ctx.admin_id, action="SHOWROOM_REACTIVATED", tenant_id=tenant.id,
          target_type="tenant", target_id=tenant.id, ip=ctx.ip)
    await session.commit()
    return ok(await _summary(session, tenant))


@router.post("/showrooms/{tenant_id}/database/retry")
async def retry_database(tenant_id: uuid.UUID, ctx: AdminContext = Depends(current_admin),
                         session: AsyncSession = Depends(control_session)):
    tenant = await find_tenant(session, tenant_id)
    if not await retry(session, tenant.id):
        raise conflict("Provisioning hasn't failed, so there is nothing to retry.")
    audit(session, actor_type="ADMIN", actor_id=ctx.admin_id, action="PROVISIONING_RETRIED", tenant_id=tenant.id,
          target_type="tenant_database", target_id=tenant.id, ip=ctx.ip)
    await session.commit()
    return ok(await _summary(session, tenant))


# ---------- plans and entitlements ----------

@router.get("/plans")
async def list_plans(session: AsyncSession = Depends(control_session)):
    rows = (await session.execute(select(Plan).order_by(Plan.price, Plan.code))).scalars().all()
    return ok([_plan_dict(p) for p in rows])


@router.post("/plans", status_code=201)
async def create_plan(body: PlanIn, ctx: AdminContext = Depends(current_admin),
                      session: AsyncSession = Depends(control_session)):
    plan = Plan(code=body.code, name=body.name, price=body.price, description=body.description)
    session.add(plan)
    try:
        await session.flush()
    except IntegrityError:
        raise conflict("A plan with that code already exists.", "DUPLICATE")
    audit(session, actor_type="ADMIN", actor_id=ctx.admin_id, action="PLAN_CREATED", target_type="plan",
          target_id=plan.code, ip=ctx.ip)
    await session.commit()
    return ok(_plan_dict(plan))


@router.patch("/plans/{code}")
async def update_plan(code: str, body: PlanPatch, ctx: AdminContext = Depends(current_admin),
                      session: AsyncSession = Depends(control_session)):
    plan = await find_plan(session, code)
    for field, value in body.model_dump(exclude_unset=True).items():
        if value is not None or field == "description":
            setattr(plan, field, value)
    audit(session, actor_type="ADMIN", actor_id=ctx.admin_id, action="PLAN_UPDATED", target_type="plan",
          target_id=plan.code, details={k: str(v) for k, v in body.model_dump(exclude_unset=True).items()}, ip=ctx.ip)
    await session.commit()
    return ok(_plan_dict(plan))


@router.get("/plans/{code}/entitlements")
async def get_entitlements(code: str, session: AsyncSession = Depends(control_session)):
    plan = await find_plan(session, code)
    rows = (await session.execute(select(PlanEntitlement).where(PlanEntitlement.plan_code == plan.code))).scalars()
    return ok({"features": {r.feature_key: r.value for r in rows},
               "catalogue": [{"key": f.key, "kind": f.kind.value, "label": f.label, "available": f.available,
                              "default": f.base if f.kind != Kind.RESTRICTED else False}
                             for f in CATALOGUE.values()]})


@router.put("/plans/{code}/entitlements")
async def put_entitlements(code: str, body: EntitlementsIn, ctx: AdminContext = Depends(current_admin),
                           session: AsyncSession = Depends(control_session)):
    plan = await find_plan(session, code)
    clean = validate_grants(body.features)
    existing = {r.feature_key: r for r in (await session.execute(
        select(PlanEntitlement).where(PlanEntitlement.plan_code == plan.code))).scalars()}
    for key, row in existing.items():
        if key not in clean:
            await session.delete(row)
    for key, value in clean.items():
        if key in existing:
            existing[key].value = value
        else:
            session.add(PlanEntitlement(plan_code=plan.code, feature_key=key, value=value))
    audit(session, actor_type="ADMIN", actor_id=ctx.admin_id, action="PLAN_ENTITLEMENTS_SET", target_type="plan",
          target_id=plan.code, details={"features": clean}, ip=ctx.ip)
    await session.commit()
    return ok({"features": clean})


# ---------- subscriptions ----------

@router.get("/subscriptions")
async def list_subscriptions(status: str | None = None, page: int = Query(1, ge=1, le=100_000),
                             page_size: int = Query(20, ge=1, le=100), session: AsyncSession = Depends(control_session)):
    # Every subscription, plus open showrooms that have no plan yet (they're on the trial or about to be).
    query = (select(Tenant.id, Tenant.name, Tenant.trial_ends_at, Subscription)
             .outerjoin(Subscription, Subscription.tenant_id == Tenant.id)
             .where(or_(Subscription.id.is_not(None), _NO_PLAN)))
    if status == NO_PLAN:
        query = query.where(_NO_PLAN)
    elif status:
        query = query.where(Subscription.status == status)
    total = (await session.execute(select(func.count()).select_from(query.subquery()))).scalar_one()
    rows = (await session.execute(query.order_by(Tenant.name).offset((page - 1) * page_size).limit(page_size))).tuples()
    return ok(_page([{"tenant_id": str(tid), "showroom": n, "plan_code": s.plan_code if s else None,
                      "status": s.status if s else None,
                      "current_period_end": s.current_period_end if s else None, "grace_until": s.grace_until if s else None,
                      "trial_ends_at": t if never_paid(s) else None} for tid, n, t, s in rows],
                    total, page, page_size))


async def change_plan(session: AsyncSession, tenant: Tenant, plan: Plan, ctx: AdminContext) -> Subscription:
    """Puts a showroom on a plan, effective at once. Call with the showroom locked; the caller commits."""
    if not plan.is_active:
        raise conflict("That plan is no longer offered.")
    sub = (await session.execute(select(Subscription).where(Subscription.tenant_id == tenant.id))).scalar_one_or_none()
    old = sub.plan_code if sub else None
    if sub is None:
        sub = Subscription(tenant_id=tenant.id, plan_code=plan.code, status="PENDING")
        session.add(sub)
    sub.plan_code = plan.code
    await session.execute(delete(PlanSwitch).where(PlanSwitch.tenant_id == tenant.id))  # the Owner's waiting change
    _sub_event(session, tenant.id, "PLAN_CHANGED", old, plan.code, ctx)
    audit(session, actor_type="ADMIN", actor_id=ctx.admin_id, action="SUBSCRIPTION_PLAN_SET", tenant_id=tenant.id,
          target_type="subscription", target_id=tenant.id, summary=f"{old} -> {plan.code}", ip=ctx.ip)
    return sub


@router.put("/showrooms/{tenant_id}/subscription")
async def assign_plan(tenant_id: uuid.UUID, body: AssignPlanIn, ctx: AdminContext = Depends(current_admin),
                      session: AsyncSession = Depends(control_session)):
    tenant = await find_tenant(session, tenant_id, lock=True)
    plan = await find_plan(session, body.plan_code)
    sub = await change_plan(session, tenant, plan, ctx)
    await session.commit()
    return ok({"plan_code": sub.plan_code, "status": sub.status})


@router.put("/showrooms/{tenant_id}/subscription/status")
async def set_subscription_status(tenant_id: uuid.UUID, body: SubscriptionStatusIn,
                                  ctx: AdminContext = Depends(current_admin),
                                  session: AsyncSession = Depends(control_session)):
    tenant = await find_tenant(session, tenant_id, lock=True)
    sub = (await session.execute(select(Subscription).where(Subscription.tenant_id == tenant.id))).scalar_one_or_none()
    if sub is None:
        raise conflict("Assign a plan first.")
    old = sub.status
    sub.status = body.status
    if body.current_period_end is not None:
        sub.current_period_end = body.current_period_end
    if body.status == "GRACE":
        sub.grace_until = body.grace_until
    if body.status == "CANCELLED":
        from qq.security import now

        sub.cancelled_at = now()
    _sub_event(session, tenant.id, "STATUS_CHANGED", old, body.status, ctx, body.reason)
    audit(session, actor_type="ADMIN", actor_id=ctx.admin_id, action="SUBSCRIPTION_STATUS_SET", tenant_id=tenant.id,
          target_type="subscription", target_id=tenant.id, summary=f"{old} -> {body.status}", ip=ctx.ip)
    await session.commit()
    return ok({"plan_code": sub.plan_code, "status": sub.status, "grace_until": sub.grace_until})
