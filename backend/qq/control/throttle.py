"""Sign-in throttling: after MAX_FAILED_LOGINS consecutive failures for a key, the key is locked for
LOCKOUT_MINUTES. Keys are per account and per client address, so one attacker can't lock out everyone
from one IP, and spreading attempts over many IPs still locks the targeted account."""
from datetime import timedelta

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from qq.control.models import LoginThrottle
from qq.errors import AppError
from qq.security import now
from qq.settings import get_settings


async def ensure_not_locked(session: AsyncSession, keys: list[str]) -> None:
    rows = (await session.execute(select(LoginThrottle).where(LoginThrottle.key.in_(keys)))).scalars().all()
    current = now()
    for row in rows:
        if row.locked_until and row.locked_until > current:
            retry = int((row.locked_until - current).total_seconds()) + 1
            raise AppError("RATE_LIMITED", "Too many failed attempts. Try again later.", 429,
                           headers={"Retry-After": str(retry)})


async def record_failure(session: AsyncSession, keys: list[str]) -> None:
    s = get_settings()
    for key in keys:
        stmt = insert(LoginThrottle).values(key=key, failures=1).on_conflict_do_update(
            index_elements=[LoginThrottle.key],
            set_={"failures": LoginThrottle.failures + 1, "updated_at": now()},
        ).returning(LoginThrottle.failures)
        failures = (await session.execute(stmt)).scalar_one()
        if failures >= s.max_failed_logins:
            row = await session.get(LoginThrottle, key)
            row.locked_until = now() + timedelta(minutes=s.lockout_minutes)
            row.failures = 0
    await session.commit()


async def clear(session: AsyncSession, keys: list[str]) -> None:
    await session.execute(delete(LoginThrottle).where(LoginThrottle.key.in_(keys)))
