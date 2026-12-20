"""Platform Admin sign-in: password, then TOTP (or a single-use recovery code). First sign-in enrols MFA.

Tokens use their own audience and signing key, so they never work on showroom routes and vice versa.
"""
import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from qq.control import throttle
from qq.control.audit import audit
from qq.control.db import control_session
from qq.control.models import AdminSession, AdminSpentToken, PlatformAdmin
from qq.errors import AppError, not_found, ok, unauthorized
from qq.secrets_store import decrypt_value, encrypt_value
from qq.security import (ADMIN_AUDIENCE, REFRESH_GRACE, ADMIN_MFA_AUDIENCE, issue_jwt, new_recovery_codes, new_token,
                         next_refresh_token, new_totp_secret, normalise_recovery_code, now, read_jwt, sha256, totp_match_step,
                         totp_uri, verify_password)
from qq.settings import get_settings

router = APIRouter(prefix="/auth", tags=["admin-auth"])


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class TokenIn(BaseModel):
    enroll_token: str = Field(min_length=10, max_length=2000)


class EnrollConfirmIn(BaseModel):
    enroll_token: str = Field(min_length=10, max_length=2000)
    code: str = Field(max_length=20)


class VerifyIn(BaseModel):
    mfa_token: str = Field(min_length=10, max_length=2000)
    code: str | None = Field(None, max_length=20)
    recovery_code: str | None = Field(None, max_length=40)


class RefreshIn(BaseModel):
    refresh_token: str = Field(min_length=10, max_length=200)


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


async def _admin(session: AsyncSession, lock: bool = False) -> PlatformAdmin | None:
    query = select(PlatformAdmin).with_for_update() if lock else select(PlatformAdmin)
    return (await session.execute(query)).scalar_one_or_none()


def _challenge(admin: PlatformAdmin, purpose: str) -> str:
    return issue_jwt(ADMIN_MFA_AUDIENCE, {"sub": str(admin.id), "purpose": purpose}, get_settings().mfa_challenge_ttl)


async def _from_challenge(session: AsyncSession, token: str, purpose: str) -> PlatformAdmin:
    """Locks the admin's row until commit, so two simultaneous requests can't both use the same code, and
    simultaneous guesses are counted one at a time."""
    claims = read_jwt(token, ADMIN_MFA_AUDIENCE)
    admin = await _admin(session, lock=True)
    if claims.get("purpose") != purpose or not admin or str(admin.id) != claims["sub"] or admin.status != "ACTIVE":
        raise unauthorized()
    return admin


async def _open_session(session: AsyncSession, admin: PlatformAdmin, request: Request) -> dict:
    refresh = new_token("art_")
    row = AdminSession(admin_id=admin.id, refresh_token_hash=sha256(refresh), mfa_verified_at=now(),
                       expires_at=now() + timedelta(seconds=get_settings().admin_refresh_token_ttl),
                       ip_address=client_ip(request), user_agent=(request.headers.get("user-agent") or "")[:255])
    session.add(row)
    await session.flush()
    return _tokens(admin, row, refresh)


def _tokens(admin: PlatformAdmin, row: AdminSession, refresh: str) -> dict:
    ttl = get_settings().access_token_ttl
    access = issue_jwt(ADMIN_AUDIENCE, {"sub": str(admin.id), "sid": str(row.id)}, ttl)
    return {"access_token": access, "token_type": "bearer", "expires_in": ttl, "refresh_token": refresh}


@router.post("/login")
async def login(body: LoginIn, request: Request, session: AsyncSession = Depends(control_session)):
    keys = [f"admin:{body.email.lower()}", f"admin-ip:{client_ip(request)}"]
    await throttle.ensure_not_locked(session, keys)
    admin = await _admin(session)
    matches = admin is not None and admin.email.lower() == body.email.lower()
    if not verify_password(admin.password_hash if matches else None, body.password) or admin.status != "ACTIVE":
        await throttle.record_failure(session, keys)
        raise unauthorized("Email or password is incorrect.")
    await throttle.clear(session, keys)
    await session.commit()
    if not admin.mfa_enabled:
        return ok({"enrollment_required": True, "enroll_token": _challenge(admin, "enroll")})
    return ok({"mfa_required": True, "mfa_token": _challenge(admin, "verify")})


@router.post("/mfa/enroll/start")
async def enroll_start(body: TokenIn, session: AsyncSession = Depends(control_session)):
    admin = await _from_challenge(session, body.enroll_token, "enroll")
    if admin.mfa_enabled:
        raise AppError("MFA_ALREADY_ENABLED", "Two-step verification is already set up.", 409)
    secret = new_totp_secret()
    admin.mfa_secret_encrypted = encrypt_value(secret, "ADMIN_MFA_KEY")
    await session.commit()
    return ok({"otpauth_uri": totp_uri(secret, admin.email), "secret_display": secret})


@router.post("/mfa/enroll/confirm")
async def enroll_confirm(body: EnrollConfirmIn, request: Request, session: AsyncSession = Depends(control_session)):
    admin = await _from_challenge(session, body.enroll_token, "enroll")
    if admin.mfa_enabled or not admin.mfa_secret_encrypted:
        raise AppError("MFA_NOT_STARTED", "Start setting up two-step verification first.", 409)
    keys = [f"admin-mfa:{admin.id}"]
    await throttle.ensure_not_locked(session, keys)
    step = totp_match_step(decrypt_value(admin.mfa_secret_encrypted, "ADMIN_MFA_KEY"), body.code, None)
    if step is None:
        await throttle.record_failure(session, keys)
        raise AppError("MFA_INVALID_CODE", "That code didn't match. Check your authenticator's time and retry.", 401)
    await throttle.clear(session, keys)
    codes = new_recovery_codes()
    admin.mfa_enabled = True
    admin.mfa_last_used_step = step
    admin.recovery_code_hashes = [sha256(normalise_recovery_code(c)) for c in codes]
    tokens = await _open_session(session, admin, request)
    audit(session, actor_type="ADMIN", actor_id=admin.id, action="ADMIN_MFA_ENROLLED", ip=client_ip(request))
    await session.commit()
    return ok({**tokens, "recovery_codes": codes})


@router.post("/mfa/verify")
async def mfa_verify(body: VerifyIn, request: Request, session: AsyncSession = Depends(control_session)):
    admin = await _from_challenge(session, body.mfa_token, "verify")
    keys = [f"admin-mfa:{admin.id}"]
    await throttle.ensure_not_locked(session, keys)
    used_recovery = False
    if body.code:
        step = totp_match_step(decrypt_value(admin.mfa_secret_encrypted, "ADMIN_MFA_KEY"), body.code,
                               admin.mfa_last_used_step)
        if step is None:
            await throttle.record_failure(session, keys)
            raise AppError("MFA_INVALID_CODE", "That code didn't match.", 401)
        admin.mfa_last_used_step = step
    elif body.recovery_code:
        digest = sha256(normalise_recovery_code(body.recovery_code))
        remaining = list(admin.recovery_code_hashes or [])
        if digest not in remaining:
            await throttle.record_failure(session, keys)
            raise AppError("MFA_INVALID_CODE", "That recovery code isn't valid.", 401)
        remaining.remove(digest)
        admin.recovery_code_hashes = remaining
        used_recovery = True
    else:
        raise AppError("VALIDATION_ERROR", "Enter a code from your authenticator or a recovery code.", 422)
    await throttle.clear(session, keys)
    tokens = await _open_session(session, admin, request)
    audit(session, actor_type="ADMIN", actor_id=admin.id, action="ADMIN_SIGNED_IN", ip=client_ip(request),
          details={"recovery_code_used": used_recovery})
    await session.commit()
    data = dict(tokens)
    if used_recovery:
        data["recovery_codes_remaining"] = len(admin.recovery_code_hashes or [])
    return ok(data)


@router.post("/refresh")
async def refresh(body: RefreshIn, session: AsyncSession = Depends(control_session)):
    digest = sha256(body.refresh_token)
    new_refresh = next_refresh_token(ADMIN_AUDIENCE, body.refresh_token, "art_")
    row = (await session.execute(select(AdminSession).where(AdminSession.refresh_token_hash == digest)
                                 .with_for_update())).scalar_one_or_none()
    if row is None:
        # Not the current token. Every spent one is remembered, so this finds its session however old it is.
        session_id = (await session.execute(select(AdminSpentToken.session_id).where(
            AdminSpentToken.token_hash == digest))).scalar_one_or_none()
        reused = await session.get(AdminSession, session_id, with_for_update=True) if session_id else None
        if reused is None or reused.revoked_at is not None:
            raise unauthorized("Your session has ended. Please sign in again.", "SESSION_REVOKED")
        if (reused.previous_refresh_hash != digest or now() - reused.last_refreshed_at > REFRESH_GRACE
                or reused.refresh_token_hash != sha256(new_refresh)):
            # A spent token presented again: someone may hold a copy. End that whole session.
            reused.revoked_at, reused.revoked_reason = now(), "REFRESH_REUSED"
            await session.commit()
            raise unauthorized("Your session has ended. Please sign in again.", "SESSION_REVOKED")
        row = reused
    if row.revoked_at or row.expires_at <= now():
        raise unauthorized("Your session has ended. Please sign in again.", "SESSION_REVOKED")
    admin = await session.get(PlatformAdmin, row.admin_id)
    if not admin or admin.status != "ACTIVE":
        raise unauthorized("Your session has ended. Please sign in again.", "SESSION_REVOKED")
    if row.refresh_token_hash == digest:  # otherwise already replaced, moments ago: the same answer again
        session.add(AdminSpentToken(token_hash=digest, session_id=row.id))
        row.previous_refresh_hash, row.refresh_token_hash = digest, sha256(new_refresh)
        row.last_refreshed_at = now()
    await session.commit()
    return ok(_tokens(admin, row, new_refresh))


# ---------- authenticated admin ----------

class AdminContext(BaseModel):
    admin_id: uuid.UUID
    session_id: uuid.UUID
    email: str
    ip: str | None = None


async def current_admin(request: Request, session: AsyncSession = Depends(control_session)) -> AdminContext:
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        raise unauthorized()
    claims = read_jwt(header[7:].strip(), ADMIN_AUDIENCE)
    row = await session.get(AdminSession, uuid.UUID(claims["sid"]))
    if row is None or row.revoked_at or row.expires_at <= now() or str(row.admin_id) != claims["sub"]:
        raise unauthorized("Your session has ended. Please sign in again.", "SESSION_REVOKED")
    admin = await session.get(PlatformAdmin, row.admin_id)
    if admin is None or admin.status != "ACTIVE":
        raise unauthorized("Your session has ended. Please sign in again.", "SESSION_REVOKED")
    return AdminContext(admin_id=admin.id, session_id=row.id, email=admin.email, ip=client_ip(request))


@router.post("/logout")
async def logout(ctx: AdminContext = Depends(current_admin), session: AsyncSession = Depends(control_session)):
    await session.execute(update(AdminSession).where(AdminSession.id == ctx.session_id, AdminSession.revoked_at.is_(None))
                          .values(revoked_at=now(), revoked_reason="LOGOUT"))
    await session.commit()
    return ok(None)


@router.post("/logout-all")
async def logout_all(ctx: AdminContext = Depends(current_admin), session: AsyncSession = Depends(control_session)):
    result = await session.execute(update(AdminSession).where(AdminSession.admin_id == ctx.admin_id,
                                                              AdminSession.revoked_at.is_(None))
                                   .values(revoked_at=now(), revoked_reason="LOGOUT_ALL"))
    await session.commit()
    return ok({"sessions_ended": result.rowcount})


@router.get("/sessions")
async def sessions(ctx: AdminContext = Depends(current_admin), session: AsyncSession = Depends(control_session)):
    rows = (await session.execute(select(AdminSession).where(AdminSession.admin_id == ctx.admin_id,
                                                             AdminSession.revoked_at.is_(None),
                                                             AdminSession.expires_at > now())
                                  .order_by(AdminSession.created_at.desc()))).scalars().all()
    return ok([{"id": str(r.id), "created_at": r.created_at, "last_used_at": r.last_refreshed_at, "ip": r.ip_address,
                "user_agent": r.user_agent, "current": r.id == ctx.session_id} for r in rows])


@router.post("/sessions/{session_id}/revoke")
async def revoke(session_id: uuid.UUID, ctx: AdminContext = Depends(current_admin),
                 session: AsyncSession = Depends(control_session)):
    result = await session.execute(update(AdminSession).where(AdminSession.id == session_id,
                                                              AdminSession.admin_id == ctx.admin_id,
                                                              AdminSession.revoked_at.is_(None))
                                   .values(revoked_at=now(), revoked_reason="REVOKED"))
    if result.rowcount == 0:
        raise not_found("Session")
    await session.commit()
    return ok(None)
