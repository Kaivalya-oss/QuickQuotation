"""Showroom sign-in, refresh-token rotation, sign-out and showroom selection."""
import smtplib
import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from qq import mail
from qq.control import throttle
from qq.control.audit import audit
from qq.control.db import control_session
from qq.control.models import PasswordResetToken, Tenant, TenantMembership, UserAccount, UserSession, UserSpentToken
from qq.errors import AppError, forbidden, ok, unauthorized
from qq.passwords import check_new_password
from qq.security import (REFRESH_GRACE, SHOWROOM_AUDIENCE, hash_password, issue_jwt, new_token, next_refresh_token,
                         now, sha256, verify_password)
from qq.settings import get_settings
from qq.showroom.context import Caller, current_caller

router = APIRouter(tags=["showroom-auth"])

_ENDED = "Your session has ended. Please sign in again."
# A member can enter (and see in their list) a showroom in any of these states.
_ENTERABLE = ("AWAITING_OWNER", "ACTIVE", "PROVISIONING")
_RESET_TTL = timedelta(minutes=60)
_RESET_WINDOW = timedelta(minutes=15)
_RESET_ACCOUNT_LIMIT = 5
_RESET_IP_LIMIT = 25
_RESET_REDEEM_IP_LIMIT = 20
_FORGOT_MESSAGE = "If an account with that email is registered, we have sent password reset instructions."


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class RefreshIn(BaseModel):
    refresh_token: str = Field(min_length=10, max_length=200)


class SelectIn(BaseModel):
    tenant_id: uuid.UUID


class ForgotPasswordIn(BaseModel):
    email: EmailStr


class ResetPasswordIn(BaseModel):
    token: str = Field(min_length=10, max_length=200)
    new_password: str = Field(min_length=1, max_length=256)


async def memberships_of(session: AsyncSession, user_id) -> list[tuple[TenantMembership, Tenant]]:
    rows = await session.execute(
        select(TenantMembership, Tenant).join(Tenant, Tenant.id == TenantMembership.tenant_id)
        .where(TenantMembership.user_id == user_id, TenantMembership.status == "ACTIVE",
               Tenant.status.in_(_ENTERABLE + ("SUSPENDED",)))
        .order_by(Tenant.name))
    return list(rows.tuples().all())


async def token_response(session: AsyncSession, user: UserAccount, row: UserSession, refresh: str) -> dict:
    ttl = get_settings().access_token_ttl
    memberships = await memberships_of(session, user.id)
    active = next(((m, t) for m, t in memberships if t.id == row.tenant_id), None)
    claims = {"sub": str(user.id), "sid": str(row.id)}
    if active:
        claims.update(tid=str(active[1].id), mid=str(active[0].id), role=active[0].role)
    return {
        "access_token": issue_jwt(SHOWROOM_AUDIENCE, claims, ttl),
        "token_type": "bearer",
        "expires_in": ttl,
        "refresh_token": refresh,
        "user": {"id": str(user.id), "email": user.email, "full_name": user.full_name},
        "active_tenant": None if not active else {
            "tenant_id": str(active[1].id), "name": active[1].name, "role": active[0].role,
            "membership_id": str(active[0].id), "status": active[1].status},
        "tenants": [{"tenant_id": str(t.id), "name": t.name, "role": m.role} for m, t in memberships],
    }


async def open_session(session: AsyncSession, user: UserAccount, request: Request,
                       tenant_id: uuid.UUID | None = None) -> dict:
    """Starts a session. With no tenant given, a user with exactly one showroom lands in it."""
    if tenant_id is None:
        memberships = await memberships_of(session, user.id)
        if len(memberships) == 1:
            tenant_id = memberships[0][1].id
    refresh = new_token("rt_")
    row = UserSession(user_id=user.id, tenant_id=tenant_id, refresh_token_hash=sha256(refresh),
                      expires_at=now() + timedelta(seconds=get_settings().refresh_token_ttl),
                      ip_address=request.client.host if request.client else None,
                      user_agent=(request.headers.get("user-agent") or "")[:255])
    session.add(row)
    user.last_login_at = now()
    await session.flush()
    return await token_response(session, user, row, refresh)


@router.post("/auth/login")
async def login(body: LoginIn, request: Request, session: AsyncSession = Depends(control_session)):
    email = body.email.lower()
    keys = [f"acct:{email}", f"ip:{request.client.host if request.client else '-'}"]
    await throttle.ensure_not_locked(session, keys)
    user = (await session.execute(select(UserAccount).where(UserAccount.email == email))).scalar_one_or_none()
    if not verify_password(user.password_hash if user else None, body.password):
        await throttle.record_failure(session, keys)
        raise unauthorized("Email or password is incorrect.")
    if user.status != "ACTIVE":
        raise forbidden("This account is disabled.", "ACCOUNT_DISABLED")
    await throttle.clear(session, keys)
    data = await open_session(session, user, request)
    await session.commit()
    return ok(data)


@router.post("/auth/refresh")
async def refresh(body: RefreshIn, session: AsyncSession = Depends(control_session)):
    digest = sha256(body.refresh_token)
    new_refresh = next_refresh_token(SHOWROOM_AUDIENCE, body.refresh_token, "rt_")
    row = (await session.execute(select(UserSession).where(UserSession.refresh_token_hash == digest)
                                 .with_for_update())).scalar_one_or_none()
    if row is None:
        # Not the current token. Every spent one is remembered, so this finds its session however old it is.
        session_id = (await session.execute(select(UserSpentToken.session_id).where(
            UserSpentToken.token_hash == digest))).scalar_one_or_none()
        reused = await session.get(UserSession, session_id, with_for_update=True) if session_id else None
        if reused is None or reused.revoked_at is not None:
            raise unauthorized(_ENDED, "SESSION_REVOKED")
        if (reused.previous_refresh_hash != digest or now() - reused.last_refreshed_at > REFRESH_GRACE
                or reused.refresh_token_hash != sha256(new_refresh)):
            # A spent token presented again: someone may hold a copy. End that whole session.
            reused.revoked_at, reused.revoked_reason = now(), "REFRESH_REUSED"
            await session.commit()
            raise unauthorized(_ENDED, "SESSION_REVOKED")
        row = reused
    user = await session.get(UserAccount, row.user_id)
    if row.revoked_at or row.expires_at <= now() or user is None or user.status != "ACTIVE":
        raise unauthorized(_ENDED, "SESSION_REVOKED")
    if row.refresh_token_hash == digest:  # otherwise already replaced, moments ago: the same answer again
        session.add(UserSpentToken(token_hash=digest, session_id=row.id))
        row.previous_refresh_hash, row.refresh_token_hash = digest, sha256(new_refresh)
        row.last_refreshed_at = now()
    data = await token_response(session, user, row, new_refresh)
    await session.commit()
    return ok(data)


@router.post("/auth/logout")
async def logout(caller: Caller = Depends(current_caller), session: AsyncSession = Depends(control_session)):
    await session.execute(update(UserSession).where(UserSession.id == caller.session_id)
                          .values(revoked_at=now(), revoked_reason="LOGOUT"))
    await session.commit()
    return ok(None)


@router.post("/auth/logout-all")
async def logout_all(caller: Caller = Depends(current_caller), session: AsyncSession = Depends(control_session)):
    result = await session.execute(update(UserSession).where(UserSession.user_id == caller.user_id,
                                                             UserSession.revoked_at.is_(None))
                                   .values(revoked_at=now(), revoked_reason="LOGOUT_ALL"))
    await session.commit()
    return ok({"sessions_ended": result.rowcount})


@router.get("/me")
async def me(caller: Caller = Depends(current_caller), session: AsyncSession = Depends(control_session)):
    memberships = await memberships_of(session, caller.user_id)
    active = next(((m, t) for m, t in memberships if t.id == caller.tenant_id), None)
    return ok({
        "user": {"id": str(caller.user_id), "email": caller.email, "full_name": caller.full_name},
        "active_tenant": None if not active else {
            "tenant_id": str(active[1].id), "name": active[1].name, "role": active[0].role,
            "membership_id": str(active[0].id), "status": active[1].status},
        "tenants": [{"tenant_id": str(t.id), "name": t.name, "role": m.role} for m, t in memberships],
    })


@router.post("/tenants/select")
async def select_tenant(body: SelectIn, request: Request, caller: Caller = Depends(current_caller),
                        session: AsyncSession = Depends(control_session)):
    """Moves this session to another showroom the user is an active member of. The old session ends and a
    new one starts, so tokens issued for one showroom never carry over to another."""
    memberships = await memberships_of(session, caller.user_id)
    if not any(t.id == body.tenant_id for _, t in memberships):
        raise AppError("NOT_FOUND", "Showroom not found.", 404)
    await session.execute(update(UserSession).where(UserSession.id == caller.session_id)
                          .values(revoked_at=now(), revoked_reason="TENANT_SWITCH"))
    user = await session.get(UserAccount, caller.user_id)
    data = await open_session(session, user, request, tenant_id=body.tenant_id)
    await session.commit()
    return ok(data)


@router.post("/auth/forgot-password")
async def forgot_password(body: ForgotPasswordIn, request: Request, response: Response,
                          session: AsyncSession = Depends(control_session)):
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    email = body.email.lower()
    ip = request.client.host if request.client else "-"
    try:
        # Enforce per-account cap before per-IP cap so one user cannot exhaust a shared showroom IP budget.
        await throttle.check_and_hit_window(session, f"pwdreset:acct:{email}",
                                            limit=_RESET_ACCOUNT_LIMIT, window=_RESET_WINDOW)
        await throttle.check_and_hit_window(session, f"pwdreset:ip:{ip}",
                                            limit=_RESET_IP_LIMIT, window=_RESET_WINDOW)
    except AppError:
        await session.commit()
        raise
    await session.commit()

    user = (await session.execute(select(UserAccount).where(UserAccount.email == email)
                                  .with_for_update())).scalar_one_or_none()
    if user is None or user.status != "ACTIVE" or not await memberships_of(session, user.id):
        return ok({"message": _FORGOT_MESSAGE})

    at = now()
    await session.execute(update(PasswordResetToken).where(
        PasswordResetToken.user_id == user.id,
        PasswordResetToken.used_at.is_(None),
        PasswordResetToken.revoked_at.is_(None),
    ).values(revoked_at=at))
    raw_token = new_token("pwr_")
    row = PasswordResetToken(
        user_id=user.id,
        token_hash=sha256(raw_token),
        expires_at=at + _RESET_TTL,
        requested_ip=request.client.host if request.client else None,
        created_at=at,
    )
    session.add(row)
    await session.flush()
    token_id, recipient_email, recipient_name = row.id, user.email, user.full_name
    await session.commit()

    try:
        await mail.send_with_retry(mail.password_reset_mail(recipient_email, recipient_name, raw_token))
    except (OSError, smtplib.SMTPException):
        await session.execute(update(PasswordResetToken).where(
            PasswordResetToken.id == token_id,
            PasswordResetToken.used_at.is_(None),
            PasswordResetToken.revoked_at.is_(None),
        ).values(revoked_at=now()))
        await session.commit()
    return ok({"message": _FORGOT_MESSAGE})


@router.post("/auth/reset-password")
async def reset_password(body: ResetPasswordIn, request: Request, response: Response,
                         session: AsyncSession = Depends(control_session)):
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    ip = request.client.host if request.client else "-"
    try:
        await throttle.check_and_hit_window(session, f"pwdreset-redeem:ip:{ip}",
                                            limit=_RESET_REDEEM_IP_LIMIT, window=_RESET_WINDOW)
    except AppError:
        await session.commit()
        raise
    await session.commit()

    token_row = (await session.execute(
        select(PasswordResetToken)
        .where(PasswordResetToken.token_hash == sha256(body.token))
        .with_for_update()
    )).scalar_one_or_none()
    at = now()
    if (
        token_row is None
        or token_row.used_at is not None
        or token_row.revoked_at is not None
        or token_row.expires_at <= at
    ):
        raise AppError("RESET_TOKEN_INVALID", "This password reset link is invalid or has expired.", 400)

    user = await session.get(UserAccount, token_row.user_id, with_for_update=True)
    if user is None or user.status != "ACTIVE" or not await memberships_of(session, user.id):
        raise AppError("RESET_TOKEN_INVALID", "This password reset link is invalid or has expired.", 400)

    await check_new_password(body.new_password)

    user.password_hash = hash_password(body.new_password)
    token_row.used_at = at
    token_row.used_ip = request.client.host if request.client else None
    ended = await session.execute(
        update(UserSession)
        .where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))
        .values(revoked_at=at, revoked_reason="PASSWORD_RESET")
    )
    audit(
        session,
        actor_type="USER",
        actor_id=user.id,
        action="PASSWORD_RESET",
        target_type="user_account",
        target_id=user.id,
        summary="Showroom user reset password",
        details={"sessions_ended": ended.rowcount},
        ip=request.client.host if request.client else None,
    )
    await session.commit()
    return ok({"reset": True})
