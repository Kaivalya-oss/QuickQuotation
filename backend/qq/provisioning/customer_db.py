"""Connects a showroom to the database its owner keeps on their own server. On the server: sudo qq connect-database

    python -m qq.provisioning.customer_db

Also used when the customer changes a password or moves the database. Everything is checked before anything is saved,
and the passwords are typed here, never shown, and stored encrypted. It isn't in the admin app on purpose: that
service is not given the keys for showroom passwords.
"""
import asyncio
import getpass
import re
import uuid
from dataclasses import dataclass

import asyncpg
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from qq.control.audit import audit
from qq.control.db import control_sessionmaker
from qq.control.models import Tenant, TenantDatabase
from qq.provisioning import worker
from qq.secrets_store import owner_secret_store, secret_store
from qq.settings import get_settings
from qq.showroom_db import place

_HOST = re.compile(r"^(?=.{1,253}$)[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*$")
OLDEST = 16
USED = "Another showroom already uses that database."


class CantConnect(Exception):
    """Carries a message for the person at the keyboard."""


@dataclass(repr=False)
class Details:
    host: str
    port: int
    database: str
    owner: str
    owner_password: str
    app: str
    app_password: str


def _refuse_bad_values(d: Details) -> None:
    if not _HOST.match(d.host):
        raise CantConnect("That address isn't valid. Give only the name, without https:// or a port.")
    if d.host == get_settings().db_host.lower():
        raise CantConnect("That is QuickQuotation's own database server.")
    if not 1 <= d.port <= 65535:
        raise CantConnect("The port must be a number from 1 to 65535.")
    for name in (d.database, d.owner, d.app):
        if not worker._NAME.match(name):
            raise CantConnect(f"'{name}' isn't allowed. Use small letters, numbers and _, starting with a letter.")
    if d.owner == d.app or d.owner_password == d.app_password:
        raise CantConnect("The two users must be different, with different passwords.")
    if not d.owner_password or not d.app_password:
        raise CantConnect("Both passwords are needed.")


async def _open(row: TenantDatabase, user: str, password: str) -> asyncpg.Connection:
    try:
        return await asyncpg.connect(**place.dsn(row, user, password), command_timeout=place.QUERY_SECONDS)
    except Exception as exc:
        code = place.problem_code(exc)
        if code is None:
            raise
        raise CantConnect(f"Signing in as {user}: {place.PROBLEMS[code]}") from None


_ROLE = ("SELECT rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls FROM pg_roles "
         "WHERE rolname = current_user")


async def check(tenant_id: uuid.UUID, d: Details, has_data: bool) -> None:
    """Raises CantConnect unless this database can safely be this showroom's. Changes nothing."""
    _refuse_bad_values(d)
    row = TenantDatabase(tenant_id=tenant_id, held_by="CUSTOMER", host=d.host, port=d.port, database_name=d.database,
                         owner_role_name=d.owner, runtime_role_name=d.app)
    conn = await _open(row, d.owner, d.owner_password)
    try:
        if conn.get_server_version().major < OLDEST:
            raise CantConnect(f"The database is PostgreSQL {conn.get_server_version().major}. It must be {OLDEST} or newer.")
        if await conn.fetchval(_ROLE):
            raise CantConnect(f"{d.owner} is an administrator of the server. Use the separate owner user from the "
                              "guide, and don't keep the customer's master password.")
        if not await conn.fetchval("SELECT datdba = (SELECT oid FROM pg_roles WHERE rolname = current_user) "
                                   "FROM pg_database WHERE datname = current_database()"):
            raise CantConnect(f"{d.owner} must be the owner of the database {d.database}.")
        label = await conn.fetchval("SELECT shobj_description(oid, 'pg_database') FROM pg_database "
                                    "WHERE datname = current_database()")
        mine = label == worker.label_for(tenant_id)
        if label and not mine and label.startswith(worker.label_for("")):
            raise CantConnect(USED)
        if has_data and not mine:
            raise CantConnect("This showroom already has records, and that database isn't a copy of its own one. "
                              "Connecting it would look as if everything was lost, so nothing was changed.")
        if not mine and await conn.fetchval(
                "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'public' AND c.relkind IN ('r','p','v','m','f')"):
            raise CantConnect("That database already has tables in it. It must be new and empty.")
    finally:
        await conn.close()
    conn = await _open(row, d.app, d.app_password)
    try:
        if await conn.fetchval(_ROLE) or await conn.fetchval("SELECT pg_has_role(current_user, $1, 'MEMBER')", d.owner):
            raise CantConnect(f"{d.app} has too many rights. It must be a plain user, not linked to {d.owner}.")
    finally:
        await conn.close()


async def connect(tenant_id: uuid.UUID, d: Details) -> str:
    """Checks, saves and sets up. Returns the state the showroom's database ends in (READY when all is well)."""
    async with worker.only_one(tenant_id) as mine:
        if not mine:
            raise CantConnect("This showroom's database is being set up right now. Try again in a minute.")
        async with control_sessionmaker()() as session:
            tenant = await session.get(Tenant, tenant_id)
            row = await session.get(TenantDatabase, tenant_id)
            if tenant is None or row is None or not place.customer_held(row):
                raise CantConnect("That showroom isn't set to keep its own database.")
            if tenant.status == "CLOSED" or row.state in ("DELETING", "DELETED"):
                raise CantConnect("That showroom is closed.")
            await check(tenant_id, d, has_data=row.schema_version is not None)
            old = row.owner_secret_ref, row.runtime_secret_ref
            row.owner_secret_ref, row.runtime_secret_ref = owner_secret_store().new_ref(), secret_store().new_ref()
            owner_secret_store().put(row.owner_secret_ref, d.owner_password)
            secret_store().put(row.runtime_secret_ref, d.app_password)
            new = row.owner_secret_ref, row.runtime_secret_ref
            row.host, row.port, row.database_name = d.host, d.port, d.database
            row.owner_role_name, row.runtime_role_name = d.owner, d.app
            row.state, row.failed_at_state, row.last_error_code = "DATABASE_CREATED", None, None
            audit(session, actor_type="SYSTEM", action="CUSTOMER_DATABASE_CONNECTED", tenant_id=tenant_id,
                  target_type="tenant_database", target_id=tenant_id)
            try:
                await session.commit()
            except Exception as exc:
                _delete_passwords(*new)
                if isinstance(exc, IntegrityError):
                    raise CantConnect(USED) from None
                raise
            _delete_passwords(*old)
    for _ in range(60):  # the running service may have taken it over; either way, wait for the result
        state = await worker.provision(tenant_id)
        if state in ("READY", "FAILED"):
            return state
        await asyncio.sleep(1)
    return state


def _delete_passwords(owner_ref: str, runtime_ref: str) -> None:
    owner_secret_store().delete(owner_ref)
    secret_store().delete(runtime_ref)


# ---------- at the keyboard ----------

def _ask(question: str, now: str | None = None) -> str:
    while True:
        answer = input(f"{question}{f' [{now}]' if now else ''}: ").strip() or (now or "")
        if answer:
            return answer


def _ask_password(user: str, keep: str | None) -> str:
    while True:
        answer = getpass.getpass(f"Password of {user}{' [press Enter to keep the current one]' if keep else ''}: ")
        if answer or keep:
            return answer or keep


async def main() -> int:
    async with control_sessionmaker()() as session:
        found = (await session.execute(select(Tenant, TenantDatabase).join(
            TenantDatabase, TenantDatabase.tenant_id == Tenant.id).where(
            TenantDatabase.held_by == "CUSTOMER", Tenant.status != "CLOSED").order_by(Tenant.name))).tuples().all()
    if not found:
        print("No showroom is set to keep its own database. Create it in the admin app first, and choose "
              "\"On the customer's own server\" there.")
        return 1
    print("\nShowrooms that keep their own database:")
    for n, (tenant, row) in enumerate(found, 1):
        what = {"AWAITING_DETAILS": "waiting for its details", "READY": "connected"}.get(row.state, row.state.lower())
        print(f"  {n}. {tenant.name} ({what})")
    pick = _ask("Which one (number)")
    if not pick.isdigit() or not 1 <= int(pick) <= len(found):
        print("That isn't one of the numbers. Nothing was changed.")
        return 1
    tenant, row = found[int(pick) - 1]
    known = row.host is not None
    host = _ask("Database address", row.host).lower()
    port = _ask("Port", str(row.port or 5432))
    if not port.isdigit():
        print("The port must be a number. Nothing was changed.")
        return 1
    database = _ask("Database name", row.database_name if known else None)
    owner = _ask("Owner user (the name ends in _owner)", row.owner_role_name if known else None)
    app = _ask("App user (the name ends in _app)", row.runtime_role_name if known else None)
    same = known and host == row.host  # a saved password is never sent to a new address without being typed again
    owner_password = _ask_password(owner, owner_secret_store().get(row.owner_secret_ref)
                                   if same and owner == row.owner_role_name else None)
    app_password = _ask_password(app, secret_store().get(row.runtime_secret_ref)
                                 if same and app == row.runtime_role_name else None)
    print("\nChecking...")
    try:
        state = await connect(tenant.id, Details(host, int(port), database, owner, owner_password, app, app_password))
    except CantConnect as exc:
        print(f"\nNOT CONNECTED: {exc}\nNothing was changed.")
        return 1
    if state != "READY":
        async with control_sessionmaker()() as session:
            code = (await session.get(TenantDatabase, tenant.id)).last_error_code or state
        print(f"\nThe details were saved, but setting up the tables didn't finish ({code}). "
              f"{place.PROBLEMS.get(code, 'Look at: sudo qq logs provisioning')}")
        return 1
    print(f"\nConnected. {tenant.name}'s records are now kept in the customer's own database.\n"
          "Its backups are the customer's job: ours don't include it.")
    return 0


if __name__ == "__main__":
    from qq.process import start_worker

    async def run() -> int:
        await start_worker("provisioning")
        return await main()

    try:
        raise SystemExit(asyncio.run(run()))
    except (KeyboardInterrupt, EOFError):
        print("\nStopped.")
        raise SystemExit(1)
