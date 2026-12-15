"""Showroom sign-in: session-bound showroom, rotation, immediate effect of deactivation and suspension."""
import asyncio
from datetime import timedelta

from fastapi import Depends
from sqlalchemy import update

from qq.apps import create_showroom_app
from qq.control.db import control_sessionmaker
from qq.control.models import Tenant, TenantMembership, UserSession
from qq.security import REFRESH_GRACE, now, sha256
from qq.errors import ok
from qq.showroom.context import Caller, open_showroom_caller, require_roles
from tests.conftest import PASSWORD, H, add_member, make_tenant, make_user, showroom_client

S = "/api/v1/showroom"


async def login(client, user) -> dict:
    r = await client.post(f"{S}/auth/login", json={"email": user.email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def probe_app():
    """The showroom app plus two probe routes, to test the per-request checks."""
    app = create_showroom_app()

    @app.get("/probe/open")
    async def _open(caller: Caller = Depends(open_showroom_caller)):
        return ok({"tenant_id": str(caller.tenant_id), "role": caller.role})

    @app.get("/probe/owner")
    async def _owner(caller: Caller = Depends(require_roles("OWNER"))):
        return ok(None)

    return showroom_client(app)


async def test_single_showroom_member_lands_in_it(showroom):
    user, tenant = await make_user(), await make_tenant()
    await add_member(tenant, user, "SALESPERSON")
    data = await login(showroom, user)
    assert data["active_tenant"]["tenant_id"] == str(tenant.id) and data["active_tenant"]["role"] == "SALESPERSON"
    assert data["expires_in"] == 900


async def test_wrong_password_and_unknown_email_look_the_same(showroom):
    user = await make_user()
    a = await showroom.post(f"{S}/auth/login", json={"email": user.email, "password": "not-the-password"})
    b = await showroom.post(f"{S}/auth/login", json={"email": "nobody@example.com", "password": "not-the-password"})
    assert a.status_code == b.status_code == 401 and a.json()["error"] == b.json()["error"]


async def test_multi_showroom_user_must_choose_and_only_their_own(showroom):
    user = await make_user()
    t1, t2, other = await make_tenant(), await make_tenant(), await make_tenant()
    await add_member(t1, user)
    await add_member(t2, user, "HEAD_OF_SALES")
    data = await login(showroom, user)
    assert data["active_tenant"] is None and len(data["tenants"]) == 2
    r = await showroom.post(f"{S}/tenants/select", headers=H(data["access_token"]), json={"tenant_id": str(other.id)})
    assert r.status_code == 404
    r = await showroom.post(f"{S}/tenants/select", headers=H(data["access_token"]), json={"tenant_id": str(t2.id)})
    assert r.status_code == 200 and r.json()["data"]["active_tenant"]["role"] == "HEAD_OF_SALES"
    # The pre-selection session ended.
    assert (await showroom.get(f"{S}/me", headers=H(data["access_token"]))).status_code == 401


async def test_refresh_rotation_and_reuse_detection(showroom):
    user, tenant = await make_user(), await make_tenant()
    await add_member(tenant, user)
    data = await login(showroom, user)
    r = await showroom.post(f"{S}/auth/refresh", json={"refresh_token": data["refresh_token"]})
    assert r.status_code == 200 and r.json()["data"]["refresh_token"] != data["refresh_token"]
    newer = r.json()["data"]
    # Past the grace window, presenting the replaced token again ends the whole session.
    async with control_sessionmaker()() as s:
        await s.execute(update(UserSession).where(UserSession.refresh_token_hash == sha256(newer["refresh_token"]))
                        .values(last_refreshed_at=now() - REFRESH_GRACE - timedelta(seconds=1)))
        await s.commit()
    assert (await showroom.post(f"{S}/auth/refresh", json={"refresh_token": data["refresh_token"]})).status_code == 401
    assert (await showroom.get(f"{S}/me", headers=H(newer["access_token"]))).status_code == 401
    assert (await showroom.post(f"{S}/auth/refresh", json={"refresh_token": newer["refresh_token"]})).status_code == 401


async def test_a_reload_that_lost_the_rotated_token_keeps_the_session(showroom):
    user, tenant = await make_user(), await make_tenant()
    await add_member(tenant, user)
    data = await login(showroom, user)
    first = await showroom.post(f"{S}/auth/refresh", json={"refresh_token": data["refresh_token"]})
    assert first.status_code == 200
    # The page reloaded before storing the new token, so it presents the old one again: still accepted.
    again = await showroom.post(f"{S}/auth/refresh", json={"refresh_token": data["refresh_token"]})
    assert again.status_code == 200, again.text
    latest = again.json()["data"]
    assert (await showroom.get(f"{S}/me", headers=H(latest["access_token"]))).status_code == 200
    r = await showroom.post(f"{S}/auth/refresh", json={"refresh_token": latest["refresh_token"]})
    assert r.status_code == 200
    # Once the session has moved on, the old token means someone else has it: the session ends.
    assert (await showroom.post(f"{S}/auth/refresh", json={"refresh_token": data["refresh_token"]})).status_code == 401
    newest = r.json()["data"]["refresh_token"]
    assert (await showroom.post(f"{S}/auth/refresh", json={"refresh_token": newest})).status_code == 401


async def test_two_refreshes_crossing_leave_both_answers_usable(showroom):
    """The page reloads while its refresh is on the way, and the two arrive in either order: whichever answer the
    browser kept must still work much later."""
    for kept in (0, 1):
        user = await make_user()
        await add_member(await make_tenant(), user)
        old = (await login(showroom, user))["refresh_token"]
        answers = await asyncio.gather(*(showroom.post(f"{S}/auth/refresh", json={"refresh_token": old})
                                         for _ in range(2)))
        assert [a.status_code for a in answers] == [200, 200]
        token = answers[kept].json()["data"]["refresh_token"]
        async with control_sessionmaker()() as s:
            await s.execute(update(UserSession).where(UserSession.refresh_token_hash == sha256(token))
                            .values(last_refreshed_at=now() - timedelta(minutes=10)))
            await s.commit()
        assert (await showroom.post(f"{S}/auth/refresh", json={"refresh_token": token})).status_code == 200


async def test_deactivation_ends_the_session_on_the_next_request():
    user, tenant = await make_user(), await make_tenant()
    m = await add_member(tenant, user, "SALESPERSON")
    async with probe_app() as client:
        data = await login(client, user)
        assert (await client.get("/probe/open", headers=H(data["access_token"]))).status_code == 200
        async with control_sessionmaker()() as s:
            await s.execute(update(TenantMembership).where(TenantMembership.id == m.id).values(status="DEACTIVATED"))
            await s.commit()
        r = await client.get("/probe/open", headers=H(data["access_token"]))
        assert r.status_code == 401 and r.json()["error"]["code"] == "SESSION_REVOKED"


async def test_role_comes_from_the_membership_not_the_token():
    user, tenant = await make_user(), await make_tenant()
    m = await add_member(tenant, user, "OWNER")
    async with probe_app() as client:
        data = await login(client, user)
        assert (await client.get("/probe/owner", headers=H(data["access_token"]))).status_code == 200
        async with control_sessionmaker()() as s:
            await s.execute(update(TenantMembership).where(TenantMembership.id == m.id).values(role="SALESPERSON"))
            await s.commit()
        assert (await client.get("/probe/owner", headers=H(data["access_token"]))).status_code == 403


async def test_suspended_and_unready_showrooms():
    user, tenant = await make_user(), await make_tenant(status="AWAITING_OWNER")
    await add_member(tenant, user)
    async with probe_app() as client:
        data = await login(client, user)
        r = await client.get("/probe/open", headers=H(data["access_token"]))
        assert r.status_code == 403 and r.json()["error"]["code"] == "SHOWROOM_NOT_READY"
        async with control_sessionmaker()() as s:
            await s.execute(update(Tenant).where(Tenant.id == tenant.id).values(status="SUSPENDED"))
            await s.commit()
        r = await client.get("/probe/open", headers=H(data["access_token"]))
        assert r.status_code == 403 and r.json()["error"]["code"] == "SHOWROOM_SUSPENDED"


async def test_logout_all(showroom):
    user, tenant = await make_user(), await make_tenant()
    await add_member(tenant, user)
    a, b = await login(showroom, user), await login(showroom, user)
    r = await showroom.post(f"{S}/auth/logout-all", headers=H(a["access_token"]))
    assert r.json()["data"]["sessions_ended"] == 2
    assert (await showroom.get(f"{S}/me", headers=H(b["access_token"]))).status_code == 401


async def test_errors_use_the_envelope(showroom):
    r = await showroom.post(f"{S}/auth/login", json={"email": "not-an-email"})
    body = r.json()
    assert r.status_code == 422 and body["success"] is False and body["error"]["code"] == "VALIDATION_ERROR"
    assert isinstance(body["error"]["details"], list)
