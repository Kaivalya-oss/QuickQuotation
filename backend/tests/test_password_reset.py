"""Forgot Password and Password Reset flows for showroom accounts."""
import asyncio
import logging
import re
import smtplib
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy import func, select, update

from qq import mail, passwords
from qq.admin.bootstrap import create_platform_admin
from qq.control.db import control_sessionmaker
from qq.control.models import (AdminSession, LoginThrottle, PasswordResetToken, PlatformAdmin, PlatformAuditLog,
                               Tenant, TenantMembership, UserAccount, UserSession)
from qq.jobs import cleanup
from qq.security import now, sha256
from tests.conftest import PASSWORD, H, add_member, make_tenant, make_user

S = "/api/v1/showroom"
NEW_PASSWORD = "correct-horse-battery-staple-99"
TOKEN_RE = re.compile(r"https?://\S+/reset-password\?token=([A-Za-z0-9_-]+)")


def extract_token(sent_mail: mail.Mail) -> tuple[str, str]:
    match = re.search(r"(https?://\S+/reset-password\?token=([A-Za-z0-9_-]+))", sent_mail.text)
    assert match, f"Reset link not found in email body: {sent_mail.text}"
    url, token = match.group(1), match.group(2)
    assert parse_qs(urlparse(url).query)["token"] == [token]
    return url, token


async def login(client, email: str, password: str = PASSWORD) -> dict:
    r = await client.post(f"{S}/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["data"]


@pytest.mark.parametrize("role", ["OWNER", "HEAD_OF_SALES", "SALESPERSON"])
async def test_valid_reset_flow_for_all_showroom_roles(showroom, monkeypatch, caplog, role):
    monkeypatch.setenv("APP_BASE_URL", "https://app.quickquotation.example")
    tenant = await make_tenant()
    user = await make_user()
    await add_member(tenant, user, role)

    with caplog.at_level(logging.DEBUG):
        r = await showroom.post(f"{S}/auth/forgot-password", json={"email": user.email})
    assert r.status_code == 200
    assert r.headers.get("referrer-policy") == "no-referrer"
    assert r.headers.get("cache-control") == "no-store"
    assert len(mail.SENT) == 1 and mail.SENT[0].to == user.email
    url, raw_token = extract_token(mail.SENT[0])
    assert url.startswith("https://app.quickquotation.example/reset-password?token=")
    assert raw_token not in caplog.text and url not in caplog.text

    async with control_sessionmaker()() as s:
        row = (await s.execute(select(PasswordResetToken).where(PasswordResetToken.user_id == user.id))).scalar_one()
        assert row.token_hash == sha256(raw_token) and raw_token not in row.token_hash
        assert timedelta(minutes=59) <= (row.expires_at - row.created_at) <= timedelta(minutes=61)

    with caplog.at_level(logging.DEBUG):
        res = await showroom.post(f"{S}/auth/reset-password", json={"token": raw_token, "new_password": NEW_PASSWORD})
    assert res.status_code == 200 and res.json()["data"]["reset"] is True
    assert res.headers.get("referrer-policy") == "no-referrer"
    assert res.headers.get("cache-control") == "no-store"
    assert raw_token not in caplog.text

    # Old password no longer works; new password does.
    assert (await showroom.post(f"{S}/auth/login", json={"email": user.email, "password": PASSWORD})).status_code == 401
    signed = await login(showroom, user.email, NEW_PASSWORD)
    assert signed["active_tenant"]["role"] == role

    async with control_sessionmaker()() as s:
        audit_row = (await s.execute(
            select(PlatformAuditLog).where(PlatformAuditLog.action == "PASSWORD_RESET",
                                           PlatformAuditLog.actor_id == user.id)
        )).scalar_one()
        assert raw_token not in str(audit_row.details) and sha256(raw_token) not in str(audit_row.details)


async def test_unknown_and_ineligible_accounts_return_identical_generic_response(showroom):
    active_user = await make_user()
    await add_member(await make_tenant(), active_user)

    disabled_user = await make_user(status="DISABLED")
    await add_member(await make_tenant(), disabled_user)

    locked_user = await make_user(status="LOCKED")
    await add_member(await make_tenant(), locked_user)

    deactivated_user = await make_user()
    await add_member(await make_tenant(), deactivated_user, status="DEACTIVATED")

    invited_only = await make_user()
    await add_member(await make_tenant(), invited_only, status="INVITED")

    closed_tenant = await make_tenant(status="CLOSED")
    closed_user = await make_user()
    await add_member(closed_tenant, closed_user)

    baseline = await showroom.post(f"{S}/auth/forgot-password", json={"email": active_user.email})
    assert baseline.status_code == 200 and len(mail.SENT) == 1
    mail.SENT.clear()

    for email in (
        "nobody@example.com",
        disabled_user.email,
        locked_user.email,
        deactivated_user.email,
        invited_only.email,
        closed_user.email,
    ):
        resp = await showroom.post(f"{S}/auth/forgot-password", json={"email": email})
        assert resp.status_code == 200
        assert resp.json() == baseline.json()
    assert len(mail.SENT) == 0


async def test_invalid_expired_reused_and_superseded_tokens_rejected(showroom):
    user = await make_user()
    await add_member(await make_tenant(), user)

    # Random invalid token.
    bad = await showroom.post(f"{S}/auth/reset-password", json={"token": "pwr_" + "x" * 32, "new_password": NEW_PASSWORD})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "RESET_TOKEN_INVALID"

    # First token is superseded when a second reset is requested.
    await showroom.post(f"{S}/auth/forgot-password", json={"email": user.email})
    _, first_token = extract_token(mail.SENT[-1])
    await showroom.post(f"{S}/auth/forgot-password", json={"email": user.email})
    _, second_token = extract_token(mail.SENT[-1])

    superseded = await showroom.post(f"{S}/auth/reset-password", json={"token": first_token, "new_password": NEW_PASSWORD})
    assert superseded.status_code == 400 and superseded.json()["error"]["code"] == "RESET_TOKEN_INVALID"

    # Expired (> 60 minutes) second token is rejected.
    async with control_sessionmaker()() as s:
        await s.execute(update(PasswordResetToken)
                        .where(PasswordResetToken.token_hash == sha256(second_token))
                        .values(created_at=now() - timedelta(minutes=61),
                                expires_at=now() - timedelta(minutes=1)))
        await s.commit()
    expired = await showroom.post(f"{S}/auth/reset-password", json={"token": second_token, "new_password": NEW_PASSWORD})
    assert expired.status_code == 400 and expired.json()["error"]["code"] == "RESET_TOKEN_INVALID"

    # Request a fresh third token, redeem once, then reuse must fail.
    await showroom.post(f"{S}/auth/forgot-password", json={"email": user.email})
    _, third_token = extract_token(mail.SENT[-1])
    ok_res = await showroom.post(f"{S}/auth/reset-password", json={"token": third_token, "new_password": NEW_PASSWORD})
    assert ok_res.status_code == 200
    reused = await showroom.post(f"{S}/auth/reset-password", json={"token": third_token, "new_password": "another-strong-password-99"})
    assert reused.status_code == 400 and reused.json()["error"]["code"] == "RESET_TOKEN_INVALID"


async def test_concurrent_reset_redemption_allows_only_one(showroom):
    user = await make_user()
    await add_member(await make_tenant(), user)
    await showroom.post(f"{S}/auth/forgot-password", json={"email": user.email})
    _, token = extract_token(mail.SENT[-1])

    results = await asyncio.gather(*[
        showroom.post(f"{S}/auth/reset-password", json={"token": token, "new_password": f"{NEW_PASSWORD}-{i}"})
        for i in range(5)
    ])
    assert sorted(r.status_code for r in results) == [200, 400, 400, 400, 400]
    for r in results:
        if r.status_code == 400:
            assert r.json()["error"]["code"] == "RESET_TOKEN_INVALID"

    async with control_sessionmaker()() as s:
        audits = (await s.execute(select(func.count()).select_from(PlatformAuditLog)
                                  .where(PlatformAuditLog.action == "PASSWORD_RESET",
                                         PlatformAuditLog.actor_id == user.id))).scalar_one()
        assert audits == 1


async def test_password_policy_enforced_without_burning_valid_token(showroom, monkeypatch):
    user = await make_user()
    await add_member(await make_tenant(), user)
    await showroom.post(f"{S}/auth/forgot-password", json={"email": user.email})
    _, token = extract_token(mail.SENT[-1])

    for weak in ("short", "aaaaaaaaaaaaaaaa", "Password1234"):
        r = await showroom.post(f"{S}/auth/reset-password", json={"token": token, "new_password": weak})
        assert r.status_code == 422 and r.json()["error"]["code"] == "WEAK_PASSWORD"

    # Valid token remains usable after policy failures.
    ok_res = await showroom.post(f"{S}/auth/reset-password", json={"token": token, "new_password": NEW_PASSWORD})
    assert ok_res.status_code == 200
    await login(showroom, user.email, NEW_PASSWORD)


async def test_all_sessions_and_grace_refresh_tokens_revoked_on_reset(showroom):
    user = await make_user()
    await add_member(await make_tenant(), user)

    s1_initial = await login(showroom, user.email)
    s1_rotated = (await showroom.post(f"{S}/auth/refresh", json={"refresh_token": s1_initial["refresh_token"]})).json()["data"]
    s2 = await login(showroom, user.email)

    await showroom.post(f"{S}/auth/forgot-password", json={"email": user.email})
    _, token = extract_token(mail.SENT[-1])
    assert (await showroom.post(f"{S}/auth/reset-password", json={"token": token, "new_password": NEW_PASSWORD})).status_code == 200

    for tok in (s1_rotated["access_token"], s2["access_token"]):
        me = await showroom.get(f"{S}/me", headers=H(tok))
        assert me.status_code == 401 and me.json()["error"]["code"] == "SESSION_REVOKED"

    # Current refresh tokens and grace-window previous refresh token are all immediately rejected.
    for rt in (s1_initial["refresh_token"], s1_rotated["refresh_token"], s2["refresh_token"]):
        ref = await showroom.post(f"{S}/auth/refresh", json={"refresh_token": rt})
        assert ref.status_code == 401 and ref.json()["error"]["code"] == "SESSION_REVOKED"

    async with control_sessionmaker()() as s:
        reasons = (await s.execute(select(UserSession.revoked_reason).where(UserSession.user_id == user.id))).scalars().all()
        assert reasons and all(reason == "PASSWORD_RESET" for reason in reasons)


async def test_cross_showroom_and_cross_user_isolation(showroom):
    user_a = await make_user()
    user_b = await make_user()
    await add_member(await make_tenant(), user_a)
    await add_member(await make_tenant(), user_b)

    async with control_sessionmaker()() as s:
        user_b_hash_before = (await s.execute(select(UserAccount.password_hash).where(UserAccount.id == user_b.id))).scalar_one()
    b_session = await login(showroom, user_b.email)

    await showroom.post(f"{S}/auth/forgot-password", json={"email": user_a.email})
    _, token_a = extract_token(mail.SENT[-1])
    assert (await showroom.post(f"{S}/auth/reset-password", json={"token": token_a, "new_password": NEW_PASSWORD})).status_code == 200

    async with control_sessionmaker()() as s:
        user_b_hash_after = (await s.execute(select(UserAccount.password_hash).where(UserAccount.id == user_b.id))).scalar_one()
        assert user_b_hash_after == user_b_hash_before
    assert (await showroom.get(f"{S}/me", headers=H(b_session["access_token"]))).status_code == 200


async def test_reset_rate_limiting_independent_of_login_and_shared_ip_safe(showroom):
    user_a = await make_user()
    user_b = await make_user()
    t = await make_tenant()
    await add_member(t, user_a, "OWNER")
    await add_member(t, user_b, "SALESPERSON")

    # 5 reset requests succeed for user A; 6th hits per-account cap.
    for _ in range(5):
        assert (await showroom.post(f"{S}/auth/forgot-password", json={"email": user_a.email})).status_code == 200
    limited = await showroom.post(f"{S}/auth/forgot-password", json={"email": user_a.email})
    assert limited.status_code == 429 and int(limited.headers["retry-after"]) >= 1

    # Normal login for user A is NOT blocked by reset throttling, and user B at the same IP is NOT locked out.
    await login(showroom, user_a.email)
    assert (await showroom.post(f"{S}/auth/forgot-password", json={"email": user_b.email})).status_code == 200

    # Per-account lockout on normal login does NOT block forgot-password.
    for _ in range(6):
        await showroom.post(f"{S}/auth/login", json={"email": user_b.email, "password": "wrong"})
    assert (await showroom.post(f"{S}/auth/login", json={"email": user_b.email, "password": PASSWORD})).status_code == 429
    assert (await showroom.post(f"{S}/auth/forgot-password", json={"email": user_b.email})).status_code == 200

    # Window expiry resets user A's reset counter.
    async with control_sessionmaker()() as s:
        await s.execute(update(LoginThrottle)
                        .where(LoginThrottle.key == f"pwdreset:acct:{user_a.email.lower()}")
                        .values(window_started_at=now() - timedelta(minutes=16)))
        await s.commit()
    assert (await showroom.post(f"{S}/auth/forgot-password", json={"email": user_a.email})).status_code == 200

    # Distinct emails from same IP eventually trigger the per-IP cap (25 / 15m).
    for i in range(25):
        r = await showroom.post(f"{S}/auth/forgot-password", json={"email": f"enum-{i}@example.com"})
        if r.status_code == 429:
            break
    else:
        r = await showroom.post(f"{S}/auth/forgot-password", json={"email": "enum-overflow@example.com"})
    assert r.status_code == 429


async def test_email_delivery_retries_and_persistent_failure_revokes_token(showroom, monkeypatch, caplog):
    user = await make_user()
    await add_member(await make_tenant(), user)
    attempts = 0
    orig_send = mail.send

    async def flaky_send(m):
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise smtplib.SMTPServerDisconnected("transient SMTP drop")
        await orig_send(m)

    monkeypatch.setattr(mail, "send", flaky_send)
    with caplog.at_level(logging.DEBUG):
        r = await showroom.post(f"{S}/auth/forgot-password", json={"email": user.email})
    assert r.status_code == 200 and attempts == 3 and len(mail.SENT) == 1
    _, good_token = extract_token(mail.SENT[0])
    assert good_token not in caplog.text

    # Persistent failure revokes the undelivered token and still returns identical generic 200.
    mail.SENT.clear()

    async def down_send(m):
        raise smtplib.SMTPConnectError(421, b"unavailable")

    monkeypatch.setattr(mail, "send", down_send)
    with caplog.at_level(logging.DEBUG):
        failed = await showroom.post(f"{S}/auth/forgot-password", json={"email": user.email})
    assert failed.status_code == 200 and len(mail.SENT) == 0
    assert user.email not in caplog.text

    async with control_sessionmaker()() as s:
        rows = (await s.execute(select(PasswordResetToken).where(PasswordResetToken.user_id == user.id)
                                .order_by(PasswordResetToken.created_at))).scalars().all()
        assert len(rows) == 2 and rows[-1].revoked_at is not None


async def test_platform_admin_account_isolated_from_showroom_reset(showroom):
    admin_email = "platform-admin@example.com"
    async with control_sessionmaker()() as s:
        await create_platform_admin(s, admin_email, PASSWORD)
        hash_before = (await s.execute(select(PlatformAdmin.password_hash))).scalar_one()

    resp = await showroom.post(f"{S}/auth/forgot-password", json={"email": admin_email})
    assert resp.status_code == 200 and len(mail.SENT) == 0

    async with control_sessionmaker()() as s:
        hash_after = (await s.execute(select(PlatformAdmin.password_hash))).scalar_one()
        tokens = (await s.execute(select(func.count()).select_from(PasswordResetToken))).scalar_one()
        assert hash_after == hash_before and tokens == 0


async def test_reset_token_retention_and_bounded_cleanup():
    user = await make_user()
    old_ts = now() - timedelta(days=31)
    recent_ts = now() - timedelta(days=5)
    async with control_sessionmaker()() as s:
        s.add_all([
            PasswordResetToken(user_id=user.id, token_hash=sha256("pwr_recent_used"),
                               expires_at=recent_ts + timedelta(hours=1), used_at=recent_ts, created_at=recent_ts),
            PasswordResetToken(user_id=user.id, token_hash=sha256("pwr_old_used"),
                               expires_at=old_ts + timedelta(hours=1), used_at=old_ts, created_at=old_ts),
            PasswordResetToken(user_id=user.id, token_hash=sha256("pwr_old_revoked"),
                               expires_at=old_ts + timedelta(hours=1), revoked_at=old_ts, created_at=old_ts),
        ])
        await s.commit()

    assert await cleanup.run_once() == 2
    async with control_sessionmaker()() as s:
        remaining = (await s.execute(select(PasswordResetToken.token_hash))).scalars().all()
        assert remaining == [sha256("pwr_recent_used")]
