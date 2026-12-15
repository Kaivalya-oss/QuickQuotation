"""Offline operator procedures for the single Platform Admin (run on the server console, not over HTTP)."""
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
    await check_new_password(password)
    admin = PlatformAdmin(email=email.strip().lower(), full_name=full_name, password_hash=hash_password(password))
    session.add(admin)
    await session.flush()
    audit(session, actor_type="SYSTEM", action="ADMIN_CREATED", target_type="platform_admin", target_id=admin.id)
    await session.commit()
    return admin


async def reset_platform_admin_mfa(session: AsyncSession) -> None:
    """Emergency recovery after losing both the authenticator and the recovery codes: clears MFA and sign-in
    locks and ends every admin session. The next sign-in enrols MFA again."""
    admin = (await session.execute(select(PlatformAdmin))).scalar_one_or_none()
    if admin is None:
        raise BootstrapError("No Platform Admin exists.")
    admin.mfa_enabled, admin.mfa_secret_encrypted = False, None
    admin.mfa_last_used_step, admin.recovery_code_hashes = None, None
    for row in (await session.execute(select(AdminSession).where(AdminSession.revoked_at.is_(None)))).scalars():
        row.revoked_at, row.revoked_reason = now(), "MFA_RESET"
    for row in (await session.execute(select(LoginThrottle).where(LoginThrottle.key.like("admin%")))).scalars():
        await session.delete(row)
    audit(session, actor_type="SYSTEM", action="ADMIN_MFA_RESET", target_type="platform_admin", target_id=admin.id)
    await session.commit()
