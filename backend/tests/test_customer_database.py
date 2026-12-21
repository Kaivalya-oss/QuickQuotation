"""Showrooms whose database the customer keeps on their own server. In these tests that server is the test database
server under its IP address, with the certificate check off; the check itself is tested in test_only_a_proven_server."""
import socket
import ssl
import uuid
from types import SimpleNamespace

import asyncpg
import pytest

from qq import mail
from qq.control.db import control_sessionmaker
from qq.control.models import TenantDatabase
from qq.errors import DatabaseUnavailable
from qq.provisioning import customer_db, removal, upgrade, worker
from qq.provisioning.customer_db import CantConnect, Details
from qq.secrets_store import owner_secret_store, secret_store
from qq.settings import get_settings
from qq.showroom import tenant_db
from qq.showroom_db import place
from qq.storage import object_store
from tests import test_quotations
from tests.conftest import H, admin_token, as_role, unique
from tests.test_deletion import close, make_due, postgres
from tests.test_onboarding import A, accept, create_showroom, db_row
from tests.test_quotations import B, quote, setup

connect = as_role("qq_provisioning", customer_db.connect)
upgrade_all = as_role("qq_provisioning", upgrade.upgrade_all)


@pytest.fixture(autouse=True)
def customer_server(monkeypatch):
    monkeypatch.setattr(get_settings(), "customer_db_tls", "disable")
    place._customer_tls.cache_clear()
    monkeypatch.setattr(tenant_db, "RECHECK", 0)
    monkeypatch.setattr(tenant_db, "LEAVE_ALONE", 0)
    yield
    place._customer_tls.cache_clear()


async def new_database() -> Details:
    """What the customer does in Part A of the guide."""
    db, s = f"qq_srt_{uuid.uuid4().hex[:12]}", get_settings()
    d = Details(socket.gethostbyname(s.db_host), s.db_port, db, f"{db}_owner", unique("pw-owner-"), f"{db}_app",
                unique("pw-app-"))
    conn = await asyncpg.connect(**worker._admin_dsn())
    try:
        await conn.execute(f"CREATE ROLE {d.owner} LOGIN PASSWORD '{d.owner_password}'")
        await conn.execute(f"CREATE ROLE {d.app} LOGIN PASSWORD '{d.app_password}'")
        await conn.execute(f"GRANT {d.owner} TO CURRENT_USER")
        await conn.execute(f"CREATE DATABASE {db} OWNER {d.owner} TEMPLATE template0")
    finally:
        await conn.close()
    return d


async def held(admin, showroom, tok) -> tuple[dict, dict, Details]:
    created = await create_showroom(admin, tok, database_held_by="CUSTOMER")
    d = await new_database()
    assert await connect(uuid.UUID(created["id"]), d) == "READY"
    owner = (await accept(showroom, created["invitation_token"])).json()["data"]
    return created, owner, d


@pytest.fixture
def held_setup(monkeypatch):
    """test_quotations.setup, but the showroom keeps its own database."""
    async def run(admin, showroom, tok=None):
        kept = SimpleNamespace()

        async def open_held(admin, showroom, tok):
            created, owner, kept.details = await held(admin, showroom, tok)
            return created, owner

        with monkeypatch.context() as m:
            m.setattr(test_quotations, "open_showroom", open_held)
            s = await setup(admin, showroom, tok)
        s.details, s.tid = kept.details, uuid.UUID(s.tenant["id"])
        return s
    return run


async def set_row(tenant_id, **values) -> None:
    async with control_sessionmaker()() as c:
        row = await c.get(TenantDatabase, tenant_id)
        for key, value in values.items():
            setattr(row, key, value)
        await c.commit()


async def in_database(d: Details, query: str, *args):
    conn = await asyncpg.connect(host=d.host, port=d.port, user=d.owner, password=d.owner_password, database=d.database)
    try:
        return await conn.fetchval(query, *args)
    finally:
        await conn.close()


async def test_waits_for_details_then_works_like_any_showroom(admin, showroom):
    tok = await admin_token(admin)
    created = await create_showroom(admin, tok, database_held_by="CUSTOMER")
    tid = uuid.UUID(created["id"])
    assert created["provisioning"]["state"] == "AWAITING_DETAILS" and created["provisioning"]["held_by"] == "CUSTOMER"
    assert await worker.run_once() == 0  # nothing is ever made on our server
    row = await db_row(created["id"])
    assert await postgres("SELECT count(*) FROM pg_database WHERE datname = $1", row.database_name) == 0
    owner = (await accept(showroom, created["invitation_token"])).json()["data"]
    r = await showroom.get(f"{B}/customers", headers=H(owner["access_token"]))
    assert r.status_code == 403

    d = await new_database()
    assert await connect(tid, d) == "READY"
    r = await showroom.post(f"{B}/customers", headers=H(owner["access_token"]),
                            json={"name": "Asha Rao", "phone": "9876543210"})
    assert r.status_code == 201, r.text
    assert await in_database(d, "SELECT name FROM customers") == "Asha Rao"  # it really is in theirs
    seen = await admin.get(f"{A}/showrooms/{tid}/overview", headers=H(tok))
    for secret in (d.owner_password, d.app_password, "local:", "owner:"):
        assert secret not in seen.text


async def test_only_a_safe_empty_database_is_accepted(admin, showroom):
    tok = await admin_token(admin)
    first, _, used = await held(admin, showroom, tok)
    tid = uuid.UUID((await create_showroom(admin, tok, database_held_by="CUSTOMER"))["id"])
    d = await new_database()

    async def refused(words, **change):
        with pytest.raises(CantConnect, match=words):
            await connect(tid, Details(**{**d.__dict__, **change}))
        assert (await db_row(str(tid))).state == "AWAITING_DETAILS"

    await refused("Another showroom", **used.__dict__)
    await refused("own database server", host=get_settings().db_host)
    await refused("isn't valid", host="https://db.example.com/")
    await refused("refused a user name or password", app_password="wrong")
    await refused("no database with that name", database="qq_nothing_here")
    await refused("didn't answer", port=1)
    await refused("isn't allowed", app='x"; DROP')
    await refused("must be different", app=d.owner)
    s = get_settings()
    await refused("administrator", owner=s.provisioner_db_user,
                  owner_password=s.provisioner_db_password.get_secret_value())
    await in_database(d, "CREATE TABLE something (id int)")
    await refused("already has tables")
    await in_database(d, "DROP TABLE something")
    assert await connect(tid, d) == "READY"

    # One of our own showrooms can't be pointed elsewhere, and a connected one can't be swapped for an empty database.
    ours = await create_showroom(admin, tok)
    with pytest.raises(CantConnect, match="isn't set to keep"):
        await connect(uuid.UUID(ours["id"]), await new_database())
    with pytest.raises(CantConnect, match="already has records"):
        await connect(uuid.UUID(first["id"]), await new_database())


async def test_an_outage_is_clear_and_touches_nobody_else(admin, showroom, held_setup, monkeypatch):
    s = await held_setup(admin, showroom)
    other = await setup(admin, showroom, s.tok)
    good = await db_row(s.tenant["id"])
    await set_row(s.tid, port=1)
    monkeypatch.setattr(tenant_db, "LEAVE_ALONE", 30)
    r = await showroom.get(f"{B}/customers", headers=H(s.owner))
    assert r.status_code == 503 and r.json()["error"]["code"] == "SHOWROOM_DATABASE_UNAVAILABLE"
    assert (await showroom.get(f"{B}/customers", headers=H(other.owner))).status_code == 200

    # While it is left alone it isn't even tried, so nobody waits for it.
    async def boom(*a, **k):
        raise AssertionError("tried again too soon")
    with monkeypatch.context() as m:
        m.setattr(tenant_db, "_row", boom)
        with pytest.raises(DatabaseUnavailable):
            await tenant_db.session_for(s.tid)
    from qq.jobs import cleanup, messaging, reminders

    done = await messaging.run_once()
    assert (done.showrooms, done.failed_showrooms) == (2, 1)
    await reminders.run_once()
    await cleanup.run_once()

    await set_row(s.tid, port=good.port)
    tenant_db._down.clear()  # the wait is over
    assert (await showroom.get(f"{B}/customers", headers=H(s.owner))).status_code == 200


async def test_new_password_is_picked_up_without_a_restart(admin, showroom, held_setup):
    s = await held_setup(admin, showroom)
    before = await db_row(s.tenant["id"])
    d = s.details
    new = unique("pw-new-")
    conn = await asyncpg.connect(**worker._admin_dsn())
    await conn.execute(f"ALTER ROLE {d.app} PASSWORD '{new}'")
    await conn.close()
    assert (await showroom.get(f"{B}/customers", headers=H(s.owner))).status_code == 503
    d.app_password = new
    assert await connect(s.tid, d) == "READY"
    r = await showroom.get(f"{B}/customers", headers=H(s.owner))
    assert r.status_code == 200 and r.json()["data"]["items"][0]["name"] == "Asha Rao"  # nothing was lost
    assert not secret_store().exists(before.runtime_secret_ref)
    assert not owner_secret_store().exists(before.owner_secret_ref)


async def test_an_update_pauses_only_the_showroom_it_cant_reach(admin, showroom, held_setup):
    s = await held_setup(admin, showroom)
    other = await setup(admin, showroom, s.tok)
    good = await db_row(s.tenant["id"])
    await set_row(s.tid, port=1, schema_version="older")
    await set_row(uuid.UUID(other.tenant["id"]), schema_version="older")
    assert await upgrade_all() == (1, 0, 1)
    row = await db_row(s.tenant["id"])
    assert (row.state, row.last_error_code) == ("FAILED", "DATABASE_UNREACHABLE")
    assert (await showroom.get(f"{B}/customers", headers=H(s.owner))).status_code == 503
    assert (await showroom.get(f"{B}/customers", headers=H(other.owner))).status_code == 200

    await set_row(s.tid, port=good.port)
    assert await worker.run_once() == 0  # not yet: it is tried every few minutes
    from sqlalchemy import text

    async with control_sessionmaker()() as c:
        await c.execute(text("UPDATE tenant_databases SET updated_at = now() - interval '1 hour' WHERE tenant_id = :t"),
                        {"t": s.tid})
        await c.commit()
    assert await worker.run_once() == 1  # back by itself
    row = await db_row(s.tenant["id"])
    assert row.state == "READY" and row.last_error_code is None and row.schema_version != "older"
    assert (await showroom.get(f"{B}/customers", headers=H(s.owner))).status_code == 200


async def test_a_customer_who_breaks_their_tables_cant_block_everyones_update(admin, showroom, held_setup):
    s = await held_setup(admin, showroom)
    other = await setup(admin, showroom, s.tok)
    for tid in (s.tid, uuid.UUID(other.tenant["id"])):
        await set_row(tid, schema_version="older")
    await in_database(s.details, "UPDATE alembic_version SET version_num = 'broken'")
    assert await upgrade_all() == (1, 0, 1)
    assert (await db_row(s.tenant["id"])).last_error_code == "UPDATE_FAILED"
    assert (await showroom.get(f"{B}/customers", headers=H(other.owner))).status_code == 200


async def test_closing_never_touches_the_customers_database(admin, showroom, held_setup):
    s = await held_setup(admin, showroom)
    q = await quote(showroom, s.owner, s)
    await showroom.put(f"{B}/quotations/{q['id']}/status", headers=H(s.owner), json={"status": "ISSUED"})
    assert (await showroom.get(f"{B}/quotations/{q['id']}/pdf", headers=H(s.owner))).content[:4] == b"%PDF"
    row = await db_row(s.tenant["id"])
    mail.SENT.clear()
    assert (await close(admin, s)).status_code == 200
    assert "your records stay with you" in mail.SENT[0].text
    await make_due(s)
    assert await removal.run_once() == 1
    assert await in_database(s.details, "SELECT count(*) FROM quotations") == 1
    assert (await db_row(s.tenant["id"])).state == "DELETED"
    assert not (object_store().root / "showrooms" / s.tenant["id"]).exists()
    assert not owner_secret_store().exists(row.owner_secret_ref) and not secret_store().exists(row.runtime_secret_ref)
    with pytest.raises(worker.ProvisioningError):
        await removal._drop_database(row)


async def test_a_changed_record_cant_open_another_showrooms_file(admin, showroom, held_setup):
    """The customer can edit their own database, so what it says about files isn't trusted."""
    s = await held_setup(admin, showroom)
    victim = await setup(admin, showroom, s.tok)
    urls = []
    for room in (s, victim):
        q = await quote(showroom, room.owner, room)
        url = f"{B}/quotations/{q['id']}"
        await showroom.put(f"{url}/status", headers=H(room.owner), json={"status": "ISSUED"})
        assert (await showroom.get(f"{url}/pdf", headers=H(room.owner))).status_code == 200
        urls.append(url)
    import hashlib

    path = next((object_store().root / "showrooms" / victim.tenant["id"] / "quotations").iterdir())
    key = path.relative_to(object_store().root).as_posix()
    # The document history can't be edited by the app, but the database's owner can switch that off.
    conn = await asyncpg.connect(host=s.details.host, port=s.details.port, user=s.details.owner,
                                 password=s.details.owner_password, database=s.details.database)
    await conn.execute("ALTER TABLE quotation_documents DISABLE TRIGGER USER")
    await conn.execute("UPDATE quotation_documents SET pdf_object_key = $1, content_hash = $2", key,
                       hashlib.sha256(path.read_bytes()).hexdigest())
    await conn.close()
    r = await showroom.get(f"{urls[0]}/pdf", headers=H(s.owner))  # the history's own checks notice it first
    assert r.status_code >= 400 and b"%PDF" not in r.content
    with pytest.raises(PermissionError):  # and a careful forger would still be stopped here
        object_store().get(key, s.tid)
    with pytest.raises(PermissionError):
        object_store().delete(key, s.tid)
    assert (await showroom.get(f"{urls[1]}/pdf", headers=H(victim.owner))).status_code == 200


async def test_only_a_proven_server(monkeypatch):
    """Outside tests the certificate and the name are always checked, and that can't be switched off."""
    s = get_settings()
    monkeypatch.setattr(s, "customer_db_tls", "verify-full")
    place._customer_tls.cache_clear()
    tls = place._customer_tls()
    assert tls.verify_mode == ssl.CERT_REQUIRED and tls.check_hostname
    monkeypatch.setattr(s, "customer_db_tls", "disable")
    monkeypatch.setattr(s, "app_env", "development")
    place._customer_tls.cache_clear()
    with pytest.raises(RuntimeError):
        place._customer_tls()
