"""Sign-in throttling: after too many consecutive failures for a key, the key is locked for LOCKOUT_MINUTES.

"acct:" keys (and the Platform Admin's own) allow MAX_FAILED_LOGINS, so spreading guesses over many addresses still
locks the targeted account. "ip:" keys allow MAX_FAILED_LOGINS_PER_ADDRESS: that stops one address trying many
accounts, without one person's typing mistakes locking out colleagues behind the same address."""
from datetime import timedelta

from sqlalchemy import case, delete, func, select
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
        if failures >= (s.max_failed_logins_per_address if key.startswith("ip:") else s.max_failed_logins):
            row = await session.get(LoginThrottle, key)
            row.locked_until = now() + timedelta(minutes=s.lockout_minutes)
            row.failures = 0
    await session.commit()


async def check_and_hit_window(session: AsyncSession, key: str, *, limit: int, window: timedelta) -> None:
    """Atomically increment a time-windowed counter; raise 429 once limit is exceeded within window."""
    current = now()
    cutoff = current - window
    expired = (LoginThrottle.window_started_at.is_(None)) | (LoginThrottle.window_started_at <= cutoff)
    stmt = insert(LoginThrottle).values(
        key=key, failures=1, locked_until=None, window_started_at=current, updated_at=current,
    ).on_conflict_do_update(
        index_elements=[LoginThrottle.key],
        set_={
            "failures": case((expired, 1), else_=func.least(LoginThrottle.failures + 1, limit + 1)),
            "window_started_at": case((expired, current), else_=LoginThrottle.window_started_at),
            "locked_until": case(
                (expired, None),
                (LoginThrottle.failures >= limit, LoginThrottle.window_started_at + window),
                else_=None,
            ),
            "updated_at": current,
        },
    ).returning(LoginThrottle.failures, LoginThrottle.window_started_at)
    failures, started_at = (await session.execute(stmt)).one()
    if failures > limit:
        window_end = (started_at or current) + window
        retry = max(1, int((window_end - current).total_seconds()) + 1)
        raise AppError("RATE_LIMITED", "Too many password reset attempts. Try again later.", 429,
                       headers={"Retry-After": str(retry)})


async def clear(session: AsyncSession, keys: list[str]) -> None:
    await session.execute(delete(LoginThrottle).where(LoginThrottle.key.in_(keys)))
