"""Platform Admin: one admin only, MFA enrolment and verification, recovery codes, throttling, sessions."""
from datetime import timedelta

import pytest
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from qq.admin.bootstrap import BootstrapError, create_platform_admin, reset_platform_admin_mfa
from qq.control.db import control_sessionmaker
from qq.control.models import AdminSession, PlatformAdmin
from qq.security import REFRESH_GRACE, hash_password, now, sha256
from tests.conftest import PASSWORD, H, totp_code

EMAIL = "admin@example.com"
A = "/api/v1/admin"


async def create_admin():
    async with control_sessionmaker()() as s:
        await create_platform_admin(s, EMAIL, PASSWORD)


async def enrolled(admin) -> dict:
    """Creates and enrols the admin; returns tokens, the TOTP secret and recovery codes."""
    await create_admin()
    r = await admin.post(f"{A}/auth/login", json={"email": EMAIL, "password": PASSWORD})
    enroll = r.json()["data"]["enroll_token"]
    secret = (await admin.post(f"{A}/auth/mfa/enroll/start", json={"enroll_token": enroll})).json()["data"]["secret_display"]
    r = await admin.post(f"{A}/auth/mfa/enroll/confirm", json={"enroll_token": enroll, "code": totp_code(secret)})
    assert r.status_code == 200, r.text
    return {**r.json()["data"], "secret": secret}


async def test_only_one_platform_admin_can_exist():
    await create_admin()
    async with control_sessionmaker()() as s:
        with pytest.raises(BootstrapError):
            await create_platform_admin(s, "second@example.com", PASSWORD)
    async with control_sessionmaker()() as s:  # the database refuses it too
        s.add(PlatformAdmin(email="third@example.com", password_hash=hash_password(PASSWORD)))
        with pytest.raises(IntegrityError):
            await s.commit()


async def test_first_sign_in_enrols_mfa_and_returns_ten_recovery_codes(admin):
    data = await enrolled(admin)
    assert len(data["recovery_codes"]) == 10 and data["access_token"] and data["refresh_token"]
    me = await admin.get(f"{A}/me", headers=H(data["access_token"]))
    assert me.status_code == 200 and me.json()["data"]["email"] == EMAIL


async def test_sign_in_needs_a_fresh_totp_code_and_refuses_replay(admin):
    data = await enrolled(admin)
    r = await admin.post(f"{A}/auth/login", json={"email": EMAIL, "password": PASSWORD})
    challenge = r.json()["data"]
    assert challenge["mfa_required"] and "access_token" not in challenge
    code = totp_code(data["secret"], 1)
    first = await admin.post(f"{A}/auth/mfa/verify", json={"mfa_token": challenge["mfa_token"], "code": code})
    assert first.status_code == 200
    again = await admin.post(f"{A}/auth/mfa/verify", json={"mfa_token": challenge["mfa_token"], "code": code})
    assert again.status_code == 401 and again.json()["error"]["code"] == "MFA_INVALID_CODE"


async def test_recovery_codes_work_once(admin):
    data = await enrolled(admin)
    code = data["recovery_codes"][0]
    for expected in (200, 401):
        challenge = (await admin.post(f"{A}/auth/login", json={"email": EMAIL, "password": PASSWORD})).json()["data"]
        r = await admin.post(f"{A}/auth/mfa/verify", json={"mfa_token": challenge["mfa_token"],
                                                           "recovery_code": code.lower()})
        assert r.status_code == expected
    assert r.json()["error"]["code"] == "MFA_INVALID_CODE"


async def test_wrong_passwords_lock_the_account(admin):
    await create_admin()
    for _ in range(5):
        r = await admin.post(f"{A}/auth/login", json={"email": EMAIL, "password": "wrong-password-123"})
        assert r.status_code == 401
    r = await admin.post(f"{A}/auth/login", json={"email": EMAIL, "password": PASSWORD})
    assert r.status_code == 429 and r.json()["error"]["code"] == "RATE_LIMITED" and "retry-after" in r.headers


async def test_refresh_rotates_and_reuse_ends_the_session(admin):
    data = await enrolled(admin)
    r = await admin.post(f"{A}/auth/refresh", json={"refresh_token": data["refresh_token"]})
    assert r.status_code == 200
    rotated = r.json()["data"]
    async with control_sessionmaker()() as s:  # move past the reload grace window
        await s.execute(update(AdminSession).where(AdminSession.refresh_token_hash == sha256(rotated["refresh_token"]))
                        .values(last_refreshed_at=now() - REFRESH_GRACE - timedelta(seconds=1)))
        await s.commit()
    reuse = await admin.post(f"{A}/auth/refresh", json={"refresh_token": data["refresh_token"]})
    assert reuse.status_code == 401 and reuse.json()["error"]["code"] == "SESSION_REVOKED"
    # The reuse ended the whole session: the newer tokens stop working too.
    assert (await admin.post(f"{A}/auth/refresh", json={"refresh_token": rotated["refresh_token"]})).status_code == 401
    assert (await admin.get(f"{A}/me", headers=H(rotated["access_token"]))).status_code == 401


async def test_a_reload_that_lost_the_rotated_token_keeps_the_session(admin):
    data = await enrolled(admin)
    assert (await admin.post(f"{A}/auth/refresh", json={"refresh_token": data["refresh_token"]})).status_code == 200
    again = await admin.post(f"{A}/auth/refresh", json={"refresh_token": data["refresh_token"]})
    assert again.status_code == 200, again.text
    assert (await admin.get(f"{A}/me", headers=H(again.json()["data"]["access_token"]))).status_code == 200


async def test_logout_all_and_session_list(admin):
    data = await enrolled(admin)
    sessions = (await admin.get(f"{A}/auth/sessions", headers=H(data["access_token"]))).json()["data"]
    assert len(sessions) == 1 and sessions[0]["current"]
    r = await admin.post(f"{A}/auth/logout-all", headers=H(data["access_token"]))
    assert r.json()["data"]["sessions_ended"] == 1
    assert (await admin.get(f"{A}/me", headers=H(data["access_token"]))).status_code == 401


async def test_admin_and_showroom_tokens_are_not_interchangeable(admin, showroom):
    data = await enrolled(admin)
    r = await showroom.get("/api/v1/showroom/me", headers=H(data["access_token"]))
    assert r.status_code == 401


async def test_mfa_reset_ends_sessions_and_requires_enrolment_again(admin):
    data = await enrolled(admin)
    async with control_sessionmaker()() as s:
        await reset_platform_admin_mfa(s)
    assert (await admin.get(f"{A}/me", headers=H(data["access_token"]))).status_code == 401
    r = await admin.post(f"{A}/auth/login", json={"email": EMAIL, "password": PASSWORD})
    assert r.json()["data"]["enrollment_required"] is True
