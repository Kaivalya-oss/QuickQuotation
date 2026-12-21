"""Deletes a closed showroom's data once its waiting time is over. Runs inside the provisioning worker.

A database the customer keeps on their own server is never touched: only our passwords for it are deleted.

Goes for good: its database (customers, leads, quotations, everything), its files, its database roles and passwords,
its staff list and the accounts of people who belong to no other showroom. Stays: the showroom's name, legal details,
payments and plan history, which are the platform's own business records, and the activity log (ids, no names).

Every step can be repeated, so a failure part-way is picked up again (after RETRY_AFTER). Once it has started there is
no way back: the state is DELETING and the admin can't reopen the showroom.
"""
import logging
import uuid
from datetime import timedelta

from sqlalchemy import delete, or_, select

from qq.control.audit import audit
from qq.control.db import control_sessionmaker
from qq.control.models import (LegalIdentityChangeRequest, PlanChangeRequest, PlanSwitch, Tenant, TenantCreditUsage,
                               TenantDatabase, TenantMembership, TenantMessageUsage, UserAccount, UserSession)
from qq.control.team import lock_tenant
from qq.provisioning import worker
from qq.secrets_store import owner_secret_store, secret_store
from qq.security import now
from qq.showroom_db.place import customer_held
from qq.storage import object_store, showroom_prefix

log = logging.getLogger("qq.provisioning.removal")
RETRY_AFTER = timedelta(minutes=10)


def _due():
    return (select(Tenant.id).join(TenantDatabase, TenantDatabase.tenant_id == Tenant.id)
            .where(Tenant.status == "CLOSED", Tenant.delete_after <= now(), Tenant.deleted_at.is_(None),
                   or_(TenantDatabase.state != "DELETING", TenantDatabase.last_error_code.is_(None),
                       TenantDatabase.updated_at < now() - RETRY_AFTER)))


async def run_once() -> int:
    async with control_sessionmaker()() as session:
        due = (await session.execute(_due())).scalars().all()
    return sum([await remove(tenant_id) for tenant_id in due])


async def remove(tenant_id: uuid.UUID) -> bool:
    async with worker.only_one(tenant_id) as mine:
        if not mine:
            return False
        async with control_sessionmaker()() as session:
            tenant = await lock_tenant(session, tenant_id)
            if (await session.execute(_due().where(Tenant.id == tenant_id))).first() is None:
                return False  # reopened, or given more time, since the list was made
            row = await session.get(TenantDatabase, tenant_id)
            row.state, row.last_error_code, row.updated_at = "DELETING", None, now()
            await session.commit()
            try:
                if not customer_held(row):
                    await _drop_database(row)
                object_store().delete_prefix(showroom_prefix(tenant_id))
                owner_secret_store().delete(row.owner_secret_ref)
                secret_store().delete(row.runtime_secret_ref)
                await _forget_people(session, tenant_id)
                tenant = await lock_tenant(session, tenant_id)
                tenant.deleted_at, row.state = now(), "DELETED"
                audit(session, actor_type="SYSTEM", action="SHOWROOM_DATA_DELETED", tenant_id=tenant_id,
                      target_type="tenant", target_id=tenant_id)
                await session.commit()
                return True
            except Exception as exc:
                await session.rollback()
                log.error("Deleting showroom %s failed: %s", tenant_id, type(exc).__name__)
                row = await session.get(TenantDatabase, tenant_id, populate_existing=True)
                row.last_error_code, row.updated_at = f"DELETE_{type(exc).__name__}"[:60], now()
                await session.commit()
                return False


async def _drop_database(row: TenantDatabase) -> None:
    worker.ours(row)
    conn = await worker._connect(worker._admin_dsn())
    try:
        db = worker._ident(row.database_name)
        roles = [r for r in (row.owner_role_name, row.runtime_role_name)
                 if await conn.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", r)]
        for role in roles:
            # Ownership of the database, and the right to end connections that are still open.
            await conn.execute(f"GRANT {worker._ident(role)} TO CURRENT_USER WITH INHERIT TRUE")
        await conn.execute(f"DROP DATABASE IF EXISTS {db} WITH (FORCE)")
        for role in roles:
            await conn.execute(f"DROP ROLE {worker._ident(role)}")
    finally:
        await conn.close()


async def _forget_people(session, tenant_id: uuid.UUID) -> None:
    users = [u for u in (await session.execute(select(TenantMembership.user_id).where(
        TenantMembership.tenant_id == tenant_id))).scalars() if u is not None]
    for model in (TenantMembership, UserSession, LegalIdentityChangeRequest, PlanChangeRequest, TenantMessageUsage,
                  TenantCreditUsage, PlanSwitch):
        await session.execute(delete(model).where(model.tenant_id == tenant_id))
    elsewhere = select(TenantMembership.id).where(TenantMembership.user_id == UserAccount.id).exists()
    await session.execute(delete(UserAccount).where(UserAccount.id.in_(users), ~elsewhere)
                          .execution_options(synchronize_session=False))
