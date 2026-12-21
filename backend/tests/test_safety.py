"""The pre-launch safety fixes: guess limits, one-time codes, spent tokens, passwords, start-up checks, database rights."""
import asyncio
import hashlib
from datetime import timedelta

import httpx
import pytest
from pydantic import SecretStr, ValidationError
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import ProgrammingError

from qq import passwords, process
from qq.control.db import control_sessionmaker
from qq.control.grants import GRANTS
from qq.control.models import (AdminSession, ControlBase, LoginThrottle, TenantMembership, UserSession,
                               UserSpentToken)
from qq.errors import AppError
from qq.jobs import cleanup
from qq.mail import MailSettings
from qq.security import now, sha256
from qq.settings import Settings
from tests.conftest import PASSWORD, H, _role, add_member, make_tenant, make_user, totp_code
from tests.test_admin_auth import EMAIL, A, create_admin, enrolled
from tests.test_showroom_auth import S, login


# ---------- guess limits ----------

async def test_mfa_enrolment_guesses_are_limited(admin):
    await create_admin()
    token = (await admin.post(f"{A}/auth/login", json={"email": EMAIL, "password": PASSWORD})).json()["data"]["enroll_token"]
    secret = (await admin.post(f"{A}/auth/mfa/enroll/start", json={"enroll_token": token})).json()["data"]["secret_display"]
    # Sent at the same moment, they are still counted one at a time.
    codes = [r.status_code for r in await asyncio.gather(*(admin.post(
        f"{A}/auth/mfa/enroll/confirm", json={"enroll_token": token, "code": "not-it"}) for _ in range(9)))]
    assert codes.count(401) == 5 and codes.count(429) == 4
    r = await admin.post(f"{A}/auth/mfa/enroll/confirm", json={"enroll_token": token, "code": totp_code(secret)})
    assert r.status_code == 429


async def _invite(tenant, email: str, token: str) -> None:
    async with control_sessionmaker()() as s:
        s.add(TenantMembership(tenant_id=tenant.id, email=email, role="OWNER", status="INVITED",
                               invitation_token_hash=sha256(token), invitation_expires_at=now() + timedelta(hours=1)))
        await s.commit()


async def test_one_persons_typing_mistakes_dont_lock_out_their_colleagues(showroom):
    tenant = await make_tenant()
    forgetful, colleague = await make_user(), await make_user()
    for user in (forgetful, colleague):
        await add_member(tenant, user)

    async def attempt(email, password="wrong-password-123"):
        return (await showroom.post(f"{S}/auth/login", json={"email": email, "password": password})).status_code

    assert [await attempt(forgetful.email) for _ in range(6)] == [401] * 5 + [429]
    assert await attempt(colleague.email, PASSWORD) == 200  # same address
    # One address trying many accounts is still stopped.
    codes = [await attempt(f"guess{n}@example.com") for n in range(32)]
    assert codes == [401] * 30 + [429] * 2
    assert await attempt(colleague.email, PASSWORD) == 429


async def test_invitation_password_guesses_are_limited_with_sign_in(showroom):
    user, tenant = await make_user(), await make_tenant(status="AWAITING_OWNER")
    await _invite(tenant, user.email, "invitation-token-1")
    body = {"token": "invitation-token-1", "password": "wrong-password-123"}
    codes = [r.status_code for r in await asyncio.gather(*(showroom.post(f"{S}/invitations/accept", json=body)
                                                           for _ in range(8)))]
    assert codes.count(401) == 5 and codes.count(429) == 3
    # The same limit covers the right password, and ordinary sign-in.
    assert (await showroom.post(f"{S}/invitations/accept", json={**body, "password": PASSWORD})).status_code == 429
    assert (await showroom.post(f"{S}/auth/login", json={"email": user.email, "password": PASSWORD})).status_code == 429


async def test_an_expired_invitation_is_refused(showroom):
    tenant = await make_tenant(status="AWAITING_OWNER")
    await _invite(tenant, "late@example.com", "invitation-token-2")
    async with control_sessionmaker()() as s:
        await s.execute(update(TenantMembership).values(invitation_expires_at=now() - timedelta(seconds=1)))
        await s.commit()
    r = await showroom.post(f"{S}/invitations/accept", json={"token": "invitation-token-2", "password": PASSWORD})
    assert r.status_code == 400 and r.json()["error"]["code"] == "INVITATION_INVALID"


# ---------- one-time codes ----------

async def test_a_code_used_twice_at_the_same_moment_works_once(admin):
    data = await enrolled(admin)
    token = (await admin.post(f"{A}/auth/login", json={"email": EMAIL, "password": PASSWORD})).json()["data"]["mfa_token"]
    for extra in ({"code": totp_code(data["secret"], 1)}, {"recovery_code": data["recovery_codes"][0]}):
        results = await asyncio.gather(*(admin.post(f"{A}/auth/mfa/verify", json={"mfa_token": token, **extra})
                                         for _ in range(4)))
        assert sorted(r.status_code for r in results) == [200, 401, 401, 401]


# ---------- spent refresh tokens ----------

@pytest.mark.parametrize("app", ["showroom", "admin"])
async def test_any_older_refresh_token_ends_the_session(app, showroom, admin):
    if app == "showroom":
        user = await make_user()
        await add_member(await make_tenant(), user)
        client, url, first = showroom, f"{S}/auth/refresh", (await login(showroom, user))["refresh_token"]
    else:
        client, url, first = admin, f"{A}/auth/refresh", (await enrolled(admin))["refresh_token"]
    latest = first
    for _ in range(3):
        latest = (await client.post(url, json={"refresh_token": latest})).json()["data"]["refresh_token"]
    # Three rotations old, presented straight away: no grace for anything but the one just replaced.
    r = await client.post(url, json={"refresh_token": first})
    assert r.status_code == 401 and r.json()["error"]["code"] == "SESSION_REVOKED"
    assert (await client.post(url, json={"refresh_token": latest})).status_code == 401


async def test_cleanup_removes_only_what_is_finished(showroom):
    user = await make_user()
    await add_member(await make_tenant(), user)
    live, ended = await login(showroom, user), await login(showroom, user)
    ended = (await showroom.post(f"{S}/auth/refresh", json={"refresh_token": ended["refresh_token"]})).json()["data"]
    async with control_sessionmaker()() as s:
        await s.execute(update(UserSession).where(UserSession.refresh_token_hash == sha256(ended["refresh_token"]))
                        .values(revoked_at=now() - timedelta(days=31)))
        s.add_all([LoginThrottle(key="old", failures=2, updated_at=now() - timedelta(days=2)),
                   LoginThrottle(key="recent", failures=2)])
        await s.commit()
    assert await cleanup.run_once() == 2
    async with control_sessionmaker()() as s:
        assert (await s.execute(select(func.count()).select_from(UserSpentToken))).scalar_one() == 0
        assert (await s.execute(select(LoginThrottle.key))).scalars().all() == ["recent"]
    assert (await showroom.get(f"{S}/me", headers=H(live["access_token"]))).status_code == 200


# ---------- breached passwords ----------

async def test_breached_passwords_are_refused_and_only_a_hash_prefix_is_sent(monkeypatch):
    monkeypatch.setattr(passwords, "get_settings", lambda: type("X", (), {"breached_password_check": "hibp"}))
    digest, sent = hashlib.sha1(PASSWORD.encode()).hexdigest().upper(), []

    async def breached(prefix):
        sent.append(prefix)
        return f"{'0' * 35}:0\r\n{digest[5:]}:42\r\n"

    async def padding_only(prefix):
        return f"{digest[5:]}:0\r\n"

    async def down(prefix):
        raise httpx.ConnectTimeout("down")

    monkeypatch.setattr(passwords, "_range", breached)
    with pytest.raises(AppError) as e:
        await passwords.check_new_password(PASSWORD)
    assert e.value.code == "WEAK_PASSWORD" and sent == [digest[:5]]
    for source in (padding_only, down):  # not breached; or unknown, which doesn't stop anyone joining
        monkeypatch.setattr(passwords, "_range", source)
        await passwords.check_new_password(PASSWORD)
    for weak in ("short", "aaaaaaaaaaaaaaaa", "Password1234"):
        with pytest.raises(AppError):
            await passwords.check_new_password(weak)


# ---------- start-up checks ----------

KEY = {name: f"{name}-{'k' * 32}" for name in process.SECRETS}
MAIL = dict(EMAIL_BACKEND="smtp", EMAIL_SMTP_HOST="smtp.example.com", EMAIL_SMTP_USER="u", EMAIL_API_KEY="p",
            EMAIL_FROM_ADDRESS="QuickQuotation <hello@example.com>", APP_BASE_URL="https://app.example.com")


def found(service: str, mail: dict | None = None, **changes) -> str:
    values = {"APP_ENV": "production", "DB_SSLMODE": "verify-full", "CONTROL_DB_PASSWORD": "x",
              "BREACHED_PASSWORD_CHECK": "hibp", "EXPOSE_INVITATION_TOKEN_IN_RESPONSE": False,
              "CORS_ALLOWED_ORIGINS": "https://app.example.com",
              **{n: (KEY[n] if n in process.NEEDS[service] else "") for n in process.SECRETS}, **changes}
    return "; ".join(process.problems(service, Settings(_env_file=None, **values),
                                      MailSettings(_env_file=None, **{**MAIL, **(mail or {})})))


@pytest.mark.parametrize("service", list(process.NEEDS))
def test_production_starts_only_with_its_own_secrets(service):
    assert found(service) == ""
    for name in process.SECRETS:
        if name in process.NEEDS[service]:
            assert f"{name} is missing" in found(service, **{name: ""})
            assert f"{name} is too short" in found(service, **{name: "short"})
        else:
            assert f"{name} must not be given" in found(service, **{name: KEY[name]})


def test_production_refuses_unsafe_settings():
    assert "DB_SSLMODE" in found("api", DB_SSLMODE="disable") and "DB_SSLMODE" in found("jobs", DB_SSLMODE="prefer")
    assert "EXPOSE_INVITATION" in found("api", EXPOSE_INVITATION_TOKEN_IN_RESPONSE=True)
    assert "BREACHED_PASSWORD_CHECK" in found("api", BREACHED_PASSWORD_CHECK="off")
    assert "CORS" in found("api", CORS_ALLOWED_ORIGINS="https://a.example.com,http://b.example.com")
    assert "same value" in found("api", SECRETS_MASTER_KEY=KEY["SHOWROOM_JWT_SIGNING_KEY"])
    for service in process.SENDS_EMAIL:
        assert "EMAIL_BACKEND" in found(service, {"EMAIL_BACKEND": "console"})
    assert "EMAIL_SMTP_HOST" in found("api", {"EMAIL_SMTP_HOST": ""})
    assert "placeholder" in found("api", {"EMAIL_FROM_ADDRESS": "x@y.invalid"})
    assert "APP_BASE_URL" in found("api", {"APP_BASE_URL": "http://localhost:5180"})


def test_app_env_has_no_default_and_no_typos(monkeypatch):
    monkeypatch.delenv("APP_ENV", raising=False)
    for values in ({}, {"APP_ENV": "prod"}, {"APP_ENV": "Production"}):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, CONTROL_DB_PASSWORD="x", **values)
    assert "x" * 8 not in repr(Settings(_env_file=None, APP_ENV="test", CONTROL_DB_PASSWORD=SecretStr("x" * 8)))


# ---------- database rights ----------

async def _refused(role: str, statement: str) -> bool:
    token = _role.set(role)
    try:
        async with control_sessionmaker()() as s:
            try:
                await s.execute(text(statement))
                return False
            except ProgrammingError as exc:
                return "permission denied" in str(exc)
    finally:
        _role.reset(token)


async def test_services_hold_only_their_own_database_rights():
    tables = set(ControlBase.metadata.tables)
    for role, grants in GRANTS.items():
        assert grants.keys() <= tables  # no stale names
        assert await _refused(role, "UPDATE platform_audit_log SET summary = 'x'")
        assert await _refused(role, "DELETE FROM platform_audit_log")
        assert await _refused(role, "CREATE TABLE sneaky (id int)")
        for table in tables - grants.keys():
            assert await _refused(role, f"SELECT 1 FROM {table}"), (role, table)
    for role in ("qq_api", "qq_jobs", "qq_provisioning"):
        assert await _refused(role, "SELECT * FROM platform_admin")
    for role in ("qq_admin", "qq_jobs"):
        assert await _refused(role, "SELECT password_hash FROM user_accounts")
    assert await _refused("qq_api", "UPDATE subscriptions SET status = 'ACTIVE'")


async def test_a_service_running_as_the_owner_is_refused_in_production(monkeypatch):
    monkeypatch.setattr(process, "get_settings", lambda: type("X", (), {"is_production": True}))
    with pytest.raises(process.UnsafeConfiguration):
        await process.check_database_role("api")
    from tests.conftest import _engines

    for role in GRANTS:
        monkeypatch.setattr("qq.control.db.control_engine", lambda role=role: _engines[role])
        await process.check_database_role("api")


def test_online_payment_settings():
    live = {"PAYMENTS_BACKEND": "razorpay", "RAZORPAY_KEY_ID": "rzp_live_x", "RAZORPAY_KEY_SECRET": "s"}
    assert found("api", **live) == found("jobs", **live) == ""
    assert "live key" in found("api", **{**live, "RAZORPAY_KEY_ID": "rzp_test_x"})
    assert "both needed" in found("jobs", **{**live, "RAZORPAY_KEY_SECRET": ""})
    assert "must not be test" in found("api", PAYMENTS_BACKEND="test")
    for service in ("admin-api", "provisioning"):
        assert "RAZORPAY_KEY_SECRET must not be given" in found(service, RAZORPAY_KEY_SECRET="s")


async def test_the_web_facing_service_cannot_give_plans_or_credits_away():
    for statement in ("INSERT INTO credit_entries (tenant_id, credits) VALUES (gen_random_uuid(), 5)",
                      "INSERT INTO subscription_payments (amount) VALUES (1)",
                      "UPDATE online_orders SET status = 'DONE'", "UPDATE online_orders SET amount = 1",
                      "UPDATE billing_settings SET credit_price = 0.01", "UPDATE plan_switches SET plan_code = 'X'"):
        assert await _refused("qq_api", statement), statement
