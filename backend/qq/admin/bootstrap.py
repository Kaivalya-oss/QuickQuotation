"""Offline operator procedures for the single Platform Admin (run on the server console, not over HTTP)."""
from email_validator import EmailNotValidError, validate_email
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from qq.control.audit import audit
from qq.control.models import AdminSession, LoginThrottle, PlatformAdmin
from qq.passwords import check_new_password
from qq.security import hash_password, now


class BootstrapError(Exception):
    pass


async def create_platform_admin(session: AsyncSession, email: str, password: str, full_name: str | None = None
                                ) -> PlatformAdmin:
    if (await session.execute(select(PlatformAdmin.id))).first():
        raise BootstrapError("A Platform Admin already exists. There can be only one.")
    try:  # the same check as the sign-in form's: an address it refuses would lock the only admin out
        email = validate_email(email.strip(), check_deliverability=False).normalized.lower()
    except EmailNotValidError as exc:
        raise BootstrapError(f"That email address can't be used: {exc}") from exc
    await check_new_password(password)
    admin = PlatformAdmin(email=email, full_name=full_name, password_hash=hash_password(password))
    session.add(admin)
    await session.flush()
    audit(session, actor_type="SYSTEM", action="ADMIN_CREATED", target_type="platform_admin", target_id=admin.id)
    await session.commit()
    return admin


async def _the_admin(session: AsyncSession) -> PlatformAdmin:
    admin = (await session.execute(select(PlatformAdmin))).scalar_one_or_none()
    if admin is None:
        raise BootstrapError("No Platform Admin exists.")
    return admin


async def _end_sessions(session: AsyncSession, reason: str) -> None:
    for row in (await session.execute(select(AdminSession).where(AdminSession.revoked_at.is_(None)))).scalars():
        row.revoked_at, row.revoked_reason = now(), reason
    for row in (await session.execute(select(LoginThrottle).where(LoginThrottle.key.like("admin%")))).scalars():
        await session.delete(row)


async def reset_platform_admin_password(session: AsyncSession, password: str) -> str:
    """After a forgotten password: sets a new one and ends every admin session. Two-step verification stays as it
    is. Returns the admin's email, which may have been forgotten too."""
    admin = await _the_admin(session)
    await check_new_password(password)
    admin.password_hash = hash_password(password)
    await _end_sessions(session, "PASSWORD_RESET")
    audit(session, actor_type="SYSTEM", action="ADMIN_PASSWORD_RESET", target_type="platform_admin", target_id=admin.id)
    await session.commit()
    return admin.email


async def reset_platform_admin_mfa(session: AsyncSession) -> None:
    """Emergency recovery after losing both the authenticator and the recovery codes: clears MFA and sign-in
    locks and ends every admin session. The next sign-in enrols MFA again."""
    admin = await _the_admin(session)
    admin.mfa_enabled, admin.mfa_secret_encrypted = False, None
    admin.mfa_last_used_step, admin.recovery_code_hashes = None, None
    await _end_sessions(session, "MFA_RESET")
    audit(session, actor_type="SYSTEM", action="ADMIN_MFA_RESET", target_type="platform_admin", target_id=admin.id)
    await session.commit()
