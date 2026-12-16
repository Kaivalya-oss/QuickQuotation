"""Showroom onboarding: admin creates, the worker provisions, the Owner accepts, the showroom opens.
Plus database isolation between showrooms and resumable provisioning."""
import asyncio

import asyncpg
import pytest

from qq import mail
from qq.control.db import control_sessionmaker
from qq.control.models import TenantDatabase
from qq.provisioning import worker
from qq.secrets_store import owner_secret_store, secret_store
from tests.conftest import PASSWORD, H, admin_token, unique

A, S = "/api/v1/admin", "/api/v1/showroom"


async def create_showroom(admin, token, name=None, **extra) -> dict:
    r = await admin.post(f"{A}/showrooms", headers=H(token),
                         json={"name": name or unique("Showroom "), "owner_email": f"{unique('owner')}@example.com",
                               **extra})
    assert r.status_code == 201, r.text
    return r.json()["data"]


async def accept(showroom, invitation_token, password=PASSWORD):
    return await showroom.post(f"{S}/invitations/accept",
                               json={"token": invitation_token, "password": password, "full_name": "Owner Person"})


async def open_showroom(admin, showroom, token) -> tuple[dict, dict]:
    """Creates, provisions and opens a showroom. Returns (showroom summary, Owner's tokens)."""
    created = await create_showroom(admin, token)
    assert await worker.provision(__import__("uuid").UUID(created["id"])) == "READY"
    r = await accept(showroom, created["invitation_token"])
    assert r.status_code == 200, r.text
    return created, r.json()["data"]


async def db_row(tenant_id) -> TenantDatabase:
    import uuid

    async with control_sessionmaker()() as s:
        return await s.get(TenantDatabase, uuid.UUID(tenant_id))


async def test_create_provision_accept_opens_the_showroom(admin, showroom):
    token = await admin_token(admin)
    created = await create_showroom(admin, token)
    assert created["status"] == "PROVISIONING" and created["provisioning"]["state"] == "REQUESTED"
    assert len(mail.SENT) == 1 and "invite?token=" in mail.SENT[0].text
    assert created["invitation_token"] in mail.SENT[0].text

    assert await worker.run_once() == 1
    r = await admin.get(f"{A}/showrooms/{created['id']}/overview", headers=H(token))
    overview = r.json()["data"]
    assert overview["status"] == "AWAITING_OWNER" and overview["provisioning"]["state"] == "READY"
    # No credentials or secret references ever leave the control plane.
    assert "local:" not in r.text and "password" not in r.text.lower()

    owner = await accept(showroom, created["invitation_token"])
    data = owner.json()["data"]
    assert data["active_tenant"]["status"] == "ACTIVE" and data["active_tenant"]["role"] == "OWNER"
    setup = (await showroom.get(f"{S}/tenants/current/setup-status", headers=H(data["access_token"]))).json()["data"]
    assert setup["database_ready"] and setup["owner_accepted"] and setup["showroom_status"] == "ACTIVE"


async def test_owner_accepting_first_waits_for_the_database(admin, showroom):
    token = await admin_token(admin)
    created = await create_showroom(admin, token)
    data = (await accept(showroom, created["invitation_token"])).json()["data"]
    assert data["active_tenant"]["status"] == "PROVISIONING"
    await worker.run_once()
    me = (await showroom.get(f"{S}/me", headers=H(data["access_token"]))).json()["data"]
    assert me["active_tenant"]["status"] == "ACTIVE"


async def test_invitation_links_are_single_use_and_replaced_by_reinvites(admin, showroom):
    token = await admin_token(admin)
    created = await create_showroom(admin, token)
    r = await admin.post(f"{A}/showrooms/{created['id']}/owner-invitation", headers=H(token), json={})
    newer = r.json()["data"]["invitation_token"]
    old = await accept(showroom, created["invitation_token"])
    assert old.status_code == 400 and old.json()["error"]["code"] == "INVITATION_INVALID"
    assert (await accept(showroom, newer)).status_code == 200
    assert (await accept(showroom, newer)).status_code == 400


async def test_existing_account_must_use_its_own_password(admin, showroom):
    token = await admin_token(admin)
    first = await create_showroom(admin, token)
    owner = (await accept(showroom, first["invitation_token"])).json()["data"]["user"]["email"]
    second = (await admin.post(f"{A}/showrooms", headers=H(token),
                               json={"name": unique("Second "), "owner_email": owner})).json()["data"]
    wrong = await accept(showroom, second["invitation_token"], password="a-different-password-1")
    assert wrong.status_code == 401 and wrong.json()["error"]["code"] == "INVITATION_PASSWORD_MISMATCH"
    right = await accept(showroom, second["invitation_token"])
    assert right.status_code == 200 and len(right.json()["data"]["tenants"]) == 2


async def test_weak_passwords_are_refused(admin, showroom):
    token = await admin_token(admin)
    created = await create_showroom(admin, token)
    r = await accept(showroom, created["invitation_token"], password="short")
    assert r.status_code == 422 and r.json()["error"]["code"] == "WEAK_PASSWORD"


async def test_suspension_blocks_members_and_reactivation_restores(admin, showroom):
    token = await admin_token(admin)
    created, owner = await open_showroom(admin, showroom, token)
    r = await admin.post(f"{A}/showrooms/{created['id']}/suspend", headers=H(token), json={"reason": "Unpaid"})
    assert r.json()["data"]["status"] == "SUSPENDED"
    r = await showroom.get(f"{S}/tenants/current/members", headers=H(owner["access_token"]))
    assert r.status_code == 403 and r.json()["error"]["code"] == "SHOWROOM_SUSPENDED"
    r = await admin.post(f"{A}/showrooms/{created['id']}/reactivate", headers=H(token))
    assert r.json()["data"]["status"] == "ACTIVE"
    assert (await showroom.get(f"{S}/tenants/current/members", headers=H(owner["access_token"]))).status_code == 200


# ---------- isolation ----------

async def test_showroom_databases_are_isolated(admin, showroom):
    token = await admin_token(admin)
    a, _ = await open_showroom(admin, showroom, token)
    b, _ = await open_showroom(admin, showroom, token)
    ra, rb = await db_row(a["id"]), await db_row(b["id"])
    s = worker.get_settings()

    async def connect(role, ref, database):
        return await asyncpg.connect(host=s.db_host, port=s.db_port, user=role,
                                     password=(owner_secret_store() if ref.startswith("owner:") else
                                               secret_store()).get(ref),
                                     database=database)

    # A's runtime role can't enter B's database, nor can B's owner role.
    for role, ref in ((ra.runtime_role_name, ra.runtime_secret_ref), (ra.owner_role_name, ra.owner_secret_ref)):
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await connect(role, ref, rb.database_name)
    # Nor the control plane.
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await connect(ra.runtime_role_name, ra.runtime_secret_ref, s.control_db_name)

    conn = await connect(ra.runtime_role_name, ra.runtime_secret_ref, ra.database_name)
    try:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await conn.execute("CREATE TABLE sneaky (id int)")
        await conn.execute("INSERT INTO activity_log (action) VALUES ('TEST')")
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await conn.execute("UPDATE activity_log SET action = 'CHANGED'")
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await conn.execute("DELETE FROM activity_log")
    finally:
        await conn.close()


# ---------- provisioning failure and retry ----------

async def test_failed_provisioning_resumes_without_rotating_passwords(admin, showroom, monkeypatch):
    token = await admin_token(admin)
    created = await create_showroom(admin, token)
    original = worker._set_privileges

    async def broken(row):
        raise RuntimeError("simulated outage")

    monkeypatch.setattr(worker, "_set_privileges", broken)
    import uuid

    tid = uuid.UUID(created["id"])
    assert await worker.provision(tid) == "FAILED"
    row = await db_row(created["id"])
    assert row.state == "FAILED" and row.failed_at_state == "DATABASE_CREATED"
    assert row.last_error_code == "STEP_DATABASE_CREATED_FAILED"
    passwords = (secret_store().get(row.runtime_secret_ref), owner_secret_store().get(row.owner_secret_ref))

    assert await worker.run_once() == 0  # FAILED isn't retried on its own
    monkeypatch.setattr(worker, "_set_privileges", original)
    r = await admin.post(f"{A}/showrooms/{created['id']}/database/retry", headers=H(token))
    assert r.status_code == 200 and r.json()["data"]["provisioning"]["state"] == "DATABASE_CREATED"
    assert await worker.provision(tid) == "READY"
    row = await db_row(created["id"])
    assert (secret_store().get(row.runtime_secret_ref), owner_secret_store().get(row.owner_secret_ref)) == passwords
    from qq.showroom_db.migrate import head_revision

    assert row.provisioning_attempts == 2 and row.schema_version == head_revision()


async def test_concurrent_provisioning_runs_once(admin, showroom):
    import uuid

    token = await admin_token(admin)
    tid = uuid.UUID((await create_showroom(admin, token))["id"])
    results = await asyncio.gather(*(worker.provision(tid) for _ in range(3)))
    assert results.count("READY") >= 1 and set(results) <= {"READY", "BUSY"}
    assert (await db_row(str(tid))).state == "READY"


async def test_activity_names_the_showroom(admin, showroom):
    token = await admin_token(admin)
    created = await create_showroom(admin, token)
    items = (await admin.get(f"{A}/activity", headers=H(token))).json()["data"]["items"]
    entry = next(i for i in items if i["action"] == "SHOWROOM_CREATED" and i["tenant_id"] == created["id"])
    assert entry["showroom"] == created["name"]


async def test_an_invitation_that_cant_be_emailed_is_saved_and_says_so(admin, showroom, monkeypatch):
    token = await admin_token(admin)

    async def down(_):
        raise OSError("no mail server")

    with monkeypatch.context() as broken:
        broken.setattr(mail, "send", down)
        created = await create_showroom(admin, token)
        assert created["email_sent"] is False
    r = await admin.post(f"{A}/showrooms/{created['id']}/owner-invitation", headers=H(token), json={"email": None})
    assert r.status_code == 200 and r.json()["data"]["email_sent"] is True and len(mail.SENT) == 1


async def test_the_admin_cant_be_created_with_an_address_sign_in_refuses():
    from qq.admin.bootstrap import BootstrapError, create_platform_admin

    for wrong in ("owner@site", "owner@qq.test", "owner.example.com"):
        async with control_sessionmaker()() as s:
            with pytest.raises(BootstrapError):
                await create_platform_admin(s, wrong, PASSWORD)
