"""Creates each showroom's database, step by step, resuming from the recorded state after a failure.

    REQUESTED -> SECRETS_STORED -> ROLES_CREATED -> DATABASE_CREATED -> PRIVILEGES_SET -> MIGRATED -> READY

Each showroom gets two roles: <db>_owner (owns the schema; used only here, for migrations) and <db>_app (the
runtime role the API uses: data access, no DDL, CONNECT on its own database only). Passwords are generated
once and stored in the secrets store; a retry reuses them, never rotates them.

A database the customer keeps starts as AWAITING_DETAILS. They make the database and both roles themselves; once the
details are entered (provisioning/customer_db.py) it joins at DATABASE_CREATED, so the steps that need our own
server's administrator never run for it. If theirs can't be reached, it is tried again every few minutes.

Run as its own process:

    python -m qq.provisioning.worker            # loop
    python -m qq.provisioning.worker --once     # one pass (tests, cron)
"""
import argparse
import asyncio
import logging
import re
import secrets
import uuid
import zlib
from contextlib import asynccontextmanager
from datetime import timedelta

import asyncpg
from sqlalchemy import func, select

from qq.control.audit import audit
from qq.control.db import control_engine, control_sessionmaker
from qq.control.models import Tenant, TenantDatabase
from qq.control.team import lock_tenant, refresh_activation
from qq.secrets_store import owner_secret_store, secret_store
from qq.security import now
from qq.settings import get_settings, required
from qq.showroom_db import place

log = logging.getLogger("qq.provisioning")

STEPS = ("REQUESTED", "SECRETS_STORED", "ROLES_CREATED", "DATABASE_CREATED", "PRIVILEGES_SET", "MIGRATED", "READY")
TRY_AGAIN = timedelta(minutes=5)
_NAME = re.compile(r"^[a-z][a-z0-9_]{2,62}$")


class ProvisioningError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def names_for(tenant_id: uuid.UUID) -> dict:
    db = f"{get_settings().showroom_db_prefix}{tenant_id.hex[:16]}"
    return {"database_name": db, "owner_role_name": f"{db}_owner", "runtime_role_name": f"{db}_app"}


def label_for(tenant_id: uuid.UUID) -> str:
    """Written on the database itself, so it can always be told whose it is."""
    return f"QuickQuotation showroom {tenant_id}"


def _ident(name: str) -> str:
    """Quotes a generated identifier after checking it: no user input ever reaches DDL."""
    if not _NAME.match(name):
        raise ProvisioningError("INVALID_IDENTIFIER")
    return f'"{name}"'


def _dsn(user: str, password: str, database: str) -> dict:
    s = get_settings()
    return {"host": s.db_host, "port": s.db_port, "user": user, "password": password, "database": database,
            "ssl": None if s.db_sslmode == "disable" else s.db_sslmode}


def _admin_dsn(database: str = "postgres") -> dict:
    s = get_settings()
    return _dsn(s.provisioner_db_user, required(s.provisioner_db_password, "PROVISIONER_DB_PASSWORD"), database)


async def _connect(dsn: dict) -> asyncpg.Connection:
    return await asyncpg.connect(**dsn)


# ---------- the steps ----------

async def _store_secrets(row: TenantDatabase) -> None:
    for store, ref in ((owner_secret_store(), row.owner_secret_ref), (secret_store(), row.runtime_secret_ref)):
        if not store.exists(ref):
            store.put(ref, secrets.token_urlsafe(32))


def ours(row: TenantDatabase) -> None:
    """Call before anything done as our own server's administrator."""
    if place.customer_held(row):
        raise ProvisioningError("CUSTOMER_HELD")


async def _create_roles(row: TenantDatabase) -> None:
    ours(row)
    conn = await _connect(_admin_dsn())
    try:
        for role, store, ref in ((row.owner_role_name, owner_secret_store(), row.owner_secret_ref),
                                 (row.runtime_role_name, secret_store(), row.runtime_secret_ref)):
            exists = await conn.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", role)
            # Same stored password whether creating or resuming: retries never rotate credentials.
            password = store.get(ref).replace("'", "''")
            verb = "ALTER" if exists else "CREATE"
            await conn.execute(f"{verb} ROLE {_ident(role)} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
                               f"NOINHERIT CONNECTION LIMIT 50 PASSWORD '{password}'")
        # Lets the provisioner create the database owned by the owner role (SET, without inheriting its rights).
        await conn.execute(f"GRANT {_ident(row.owner_role_name)} TO CURRENT_USER WITH INHERIT FALSE, SET TRUE")
    finally:
        await conn.close()


async def _create_database(row: TenantDatabase, tenant: Tenant) -> None:
    ours(row)
    conn = await _connect(_admin_dsn())
    try:
        db = _ident(row.database_name)
        if not await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", row.database_name):
            await conn.execute(f"CREATE DATABASE {db} OWNER {_ident(row.owner_role_name)} ENCODING 'UTF8' TEMPLATE template0")
        # Database privileges must be changed by the owner: a REVOKE from anyone else is silently a no-op.
        await conn.execute(f"SET ROLE {_ident(row.owner_role_name)}")
        await conn.execute(f"REVOKE ALL ON DATABASE {db} FROM PUBLIC")
        await conn.execute(f"GRANT CONNECT, TEMPORARY ON DATABASE {db} TO {_ident(row.owner_role_name)}")
        await conn.execute(f"GRANT CONNECT ON DATABASE {db} TO {_ident(row.runtime_role_name)}")
        await conn.execute(f"COMMENT ON DATABASE {db} IS '{label_for(tenant.id)}'")
        await conn.execute("RESET ROLE")
        # Check it took: PUBLIC must have no CONNECT.
        if await conn.fetchval("SELECT has_database_privilege('public', $1, 'CONNECT')", row.database_name):
            raise ProvisioningError("PUBLIC_CONNECT_NOT_REVOKED")
    finally:
        await conn.close()


async def _set_privileges(row: TenantDatabase) -> None:
    conn = await _connect(place.dsn(row, row.owner_role_name, owner_secret_store().get(row.owner_secret_ref)))
    try:
        owner, app = _ident(row.owner_role_name), _ident(row.runtime_role_name)
        if place.customer_held(row):  # on our own server this is done when the database is created
            db = _ident(row.database_name)
            await conn.execute(f"REVOKE ALL ON DATABASE {db} FROM PUBLIC")
            await conn.execute(f"GRANT CONNECT ON DATABASE {db} TO {app}")
            await conn.execute(f"COMMENT ON DATABASE {db} IS '{label_for(row.tenant_id)}'")
        for ext in ("citext", "pgcrypto"):
            await conn.execute(f"CREATE EXTENSION IF NOT EXISTS {ext}")
        await conn.execute(f"REVOKE ALL ON SCHEMA public FROM PUBLIC")
        await conn.execute(f"GRANT USAGE ON SCHEMA public TO {app}")
        await conn.execute(f"ALTER DEFAULT PRIVILEGES FOR ROLE {owner} IN SCHEMA public "
                           f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {app}")
        await conn.execute(f"ALTER DEFAULT PRIVILEGES FOR ROLE {owner} IN SCHEMA public "
                           f"GRANT USAGE, SELECT ON SEQUENCES TO {app}")
        await conn.execute(f"ALTER DEFAULT PRIVILEGES FOR ROLE {owner} IN SCHEMA public "
                           f"GRANT EXECUTE ON FUNCTIONS TO {app}")
    finally:
        await conn.close()


async def _migrate(row: TenantDatabase) -> str:
    from qq.showroom_db.migrate import upgrade_showroom

    return await upgrade_showroom(row, owner_secret_store().get(row.owner_secret_ref))


async def _verify(row: TenantDatabase) -> None:
    """The runtime role can sign in, read the schema, and can't create objects."""
    store = secret_store()
    conn = await _connect(place.dsn(row, row.runtime_role_name, store.get(row.runtime_secret_ref)))
    try:
        can_create = await conn.fetchval("SELECT has_schema_privilege(current_user, 'public', 'CREATE')")
        can_read = await conn.fetchval("SELECT has_table_privilege(current_user, 'staff_profiles', 'SELECT')")
        if can_create or not can_read:
            raise ProvisioningError("PRIVILEGE_CHECK_FAILED")
    finally:
        await conn.close()


# ---------- driver ----------

@asynccontextmanager
async def only_one(tenant_id: uuid.UUID):
    """Yields True to one caller at a time per showroom, False to the others."""
    lock_key = zlib.crc32(f"qq-provision:{tenant_id}".encode())
    # The lock lives on its own connection, held for the whole run (session-level advisory lock).
    async with control_engine().connect() as lock_conn:
        got = (await lock_conn.execute(select(func.pg_try_advisory_lock(lock_key)))).scalar()
        await lock_conn.commit()
        if not got:
            yield False
            return
        try:
            yield True
        finally:
            await lock_conn.execute(select(func.pg_advisory_unlock(lock_key)))
            await lock_conn.commit()


async def provision(tenant_id: uuid.UUID) -> str:
    """Advances one showroom as far as it will go. Returns the final state. Safe to call concurrently."""
    async with only_one(tenant_id) as mine:
        if not mine:
            return "BUSY"
        async with control_sessionmaker()() as session:
            return await _run(session, tenant_id)


async def _run(session, tenant_id: uuid.UUID) -> str:
    row = await session.get(TenantDatabase, tenant_id)
    tenant = await session.get(Tenant, tenant_id)
    if row is None:
        return "MISSING"
    if row.state not in STEPS or row.state == "READY" or tenant.status == "CLOSED":
        return row.state
    row.provisioning_attempts += 1
    await session.commit()
    actions = {"REQUESTED": lambda: _store_secrets(row), "SECRETS_STORED": lambda: _create_roles(row),
               "ROLES_CREATED": lambda: _create_database(row, tenant), "DATABASE_CREATED": lambda: _set_privileges(row)}
    while row.state != "READY":
        state = row.state
        try:
            if state == "PRIVILEGES_SET":
                row.schema_version = await _migrate(row)
            elif state == "MIGRATED":
                await _verify(row)
            else:
                await actions[state]()
        except Exception as exc:
            code = exc.code if isinstance(exc, ProvisioningError) else f"STEP_{state}_FAILED"
            if place.customer_held(row):
                code = place.problem_code(exc) or code
            again = row.last_error_code == code  # already in the activity log
            log.error("Provisioning %s failed at %s: %s", tenant_id, state, type(exc).__name__)
            row.state, row.failed_at_state, row.last_error_code, row.updated_at = "FAILED", state, code, now()
            if not again:
                audit(session, actor_type="SYSTEM", action="PROVISIONING_FAILED", tenant_id=tenant_id,
                      target_type="tenant_database", target_id=tenant_id, details={"state": state, "error": code})
            await session.commit()
            return "FAILED"
        row.state = STEPS[STEPS.index(state) + 1]
        if row.state == "READY" or not place.customer_held(row):
            row.last_error_code = None
        await session.commit()
    tenant = await lock_tenant(session, tenant_id)
    await refresh_activation(session, tenant)
    audit(session, actor_type="SYSTEM", action="PROVISIONING_READY", tenant_id=tenant_id,
          target_type="tenant_database", target_id=tenant_id)
    await session.commit()
    return "READY"


async def retry(session, tenant_id: uuid.UUID) -> bool:
    """Puts a FAILED showroom back at the step that failed. The worker then resumes from there."""
    row = await session.get(TenantDatabase, tenant_id, with_for_update=True)
    if row is None or row.state != "FAILED":
        return False
    row.state, row.failed_at_state = row.failed_at_state or "REQUESTED", None
    await session.flush()
    return True


async def _retry_unreachable() -> None:
    """Customers' databases that couldn't be reached: nobody should have to press a button when they're back."""
    async with control_sessionmaker()() as session:
        waiting = (await session.execute(select(TenantDatabase.tenant_id).where(
            TenantDatabase.held_by == "CUSTOMER", TenantDatabase.state == "FAILED",
            TenantDatabase.last_error_code.in_(place.PROBLEMS),
            TenantDatabase.updated_at < now() - TRY_AGAIN))).scalars().all()
        for tenant_id in waiting:
            await retry(session, tenant_id)
        await session.commit()


async def run_once() -> int:
    await _retry_unreachable()
    async with control_sessionmaker()() as session:
        pending = (await session.execute(select(TenantDatabase.tenant_id).where(
            TenantDatabase.state.in_(STEPS[:-1]), TenantDatabase.tenant_id.in_(
                select(Tenant.id).where(Tenant.status != "CLOSED"))))).scalars().all()
    for tenant_id in pending:
        await provision(tenant_id)
    return len(pending)


async def run_forever(interval: float = 2.0) -> None:
    from qq.provisioning import removal

    while True:
        try:
            await run_once()
            await removal.run_once()
        except Exception:
            log.exception("Provisioning pass failed")
        await asyncio.sleep(interval)


if __name__ == "__main__":
    from qq.process import start_worker

    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    once = parser.parse_args().once

    async def main() -> None:
        await start_worker("provisioning")
        if not once:
            await run_forever()
        from qq.provisioning import removal

        await run_once()
        await removal.run_once()

    asyncio.run(main())
