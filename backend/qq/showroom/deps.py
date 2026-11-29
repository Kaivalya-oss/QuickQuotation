"""Shared plumbing for business routes: who is calling, their showroom database, the plan, pagination."""
import math
import uuid
from dataclasses import dataclass

from fastapi import Depends, Query
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from qq.control.db import control_session
from qq.control.entitlements import Entitlements, require, resolve
from qq.control.models import Tenant
from qq.errors import forbidden
from qq.showroom.context import ALL_ROLES, MANAGERS, OWNER, Caller, require_roles
from qq.showroom.tenant_db import showroom_db
from qq.showroom_db.models import ActivityLog, StaffProfile


@dataclass
class Ctx:
    caller: Caller
    db: AsyncSession
    plan: Entitlements
    tenant_name: str
    control: AsyncSession | None = None

    @property
    def mid(self) -> uuid.UUID:
        return self.caller.membership_id

    @property
    def role(self) -> str:
        return self.caller.role

    @property
    def is_owner(self) -> bool:
        return self.caller.role == OWNER

    @property
    def is_manager(self) -> bool:
        return self.caller.role in MANAGERS

    def needs(self, feature: str) -> None:
        require(self.plan, feature)

    def log(self, action: str, entity_type: str | None = None, entity_id=None, summary: str | None = None,
            details: dict | None = None) -> None:
        self.db.add(ActivityLog(actor_membership_id=self.mid, action=action, entity_type=entity_type,
                                entity_id=str(entity_id) if entity_id is not None else None, summary=summary,
                                details=details))

    async def staff_member(self, membership_id: uuid.UUID | None, roles: tuple[str, ...] = ALL_ROLES):
        """An ACTIVE member of the caller's own showroom, looked up in the control plane (the authority).
        A client-supplied employee id is only ever accepted after this check. Unknown ids, other showrooms'
        members and inactive members are all reported the same way."""
        from qq.control.models import TenantMembership, UserAccount
        from qq.errors import AppError

        if membership_id is None:
            return None
        row = (await self.control.execute(
            select(TenantMembership, UserAccount.full_name).outerjoin(UserAccount, UserAccount.id ==
                                                                      TenantMembership.user_id)
            .where(TenantMembership.id == membership_id, TenantMembership.tenant_id == self.caller.tenant_id,
                   TenantMembership.status == "ACTIVE", TenantMembership.role.in_(roles)))).first()
        if row is None:
            raise AppError("INVALID_ASSIGNEE", "Choose an active member of this showroom.", 422)
        member, name = row
        stmt = insert(StaffProfile).values(membership_id=member.id, user_id=member.user_id,
                                           display_name=name or member.email, email=member.email, role=member.role)
        await self.db.execute(stmt.on_conflict_do_update(
            index_elements=[StaffProfile.membership_id],
            set_={"display_name": stmt.excluded.display_name, "role": stmt.excluded.role, "is_active": True}))
        return member

    async def touch_profile(self) -> None:
        """Keeps the display mirror of the acting member current (names in lists and reports)."""
        c = self.caller
        stmt = insert(StaffProfile).values(membership_id=c.membership_id, user_id=c.user_id,
                                           display_name=c.full_name or c.email, email=c.email, role=c.role)
        await self.db.execute(stmt.on_conflict_do_update(
            index_elements=[StaffProfile.membership_id],
            set_={"display_name": stmt.excluded.display_name, "role": stmt.excluded.role, "is_active": True}))


def business(*roles: str, write: bool = False, feature: str | None = None):
    """Role first, then plan. Writes are refused while the showroom is read-only (cancelled subscription)."""
    async def dependency(caller: Caller = Depends(require_roles(*roles, open_only=True)),
                         db: AsyncSession = Depends(showroom_db),
                         control: AsyncSession = Depends(control_session)) -> Ctx:
        tenant = await control.get(Tenant, caller.tenant_id)
        plan = await resolve(control, tenant)
        if write and plan.standing == "READ_ONLY":
            raise forbidden("This showroom is read-only because its subscription has ended. You can still view "
                            "and export records.", "SHOWROOM_READ_ONLY")
        ctx = Ctx(caller=caller, db=db, plan=plan, tenant_name=tenant.name, control=control)
        if feature:
            ctx.needs(feature)
        return ctx

    return dependency


class Paging:
    def __init__(self, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100)):
        self.page, self.page_size = page, page_size

    async def run(self, db: AsyncSession, query, transform) -> dict:
        total = (await db.execute(select(func.count()).select_from(query.order_by(None).subquery()))).scalar_one()
        rows = (await db.execute(query.offset((self.page - 1) * self.page_size).limit(self.page_size))).scalars().all()
        return {"items": [transform(r) for r in rows], "total": total, "page": self.page,
                "page_size": self.page_size, "pages": math.ceil(total / self.page_size) if total else 0}


def like(term: str) -> str:
    return "%" + term.replace("\\", "").replace("%", "").replace("_", "").strip() + "%"
