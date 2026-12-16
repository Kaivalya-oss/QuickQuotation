"""Clean-up job: deletes sign-in records that no longer do anything.

    python -m qq.jobs.cleanup            # loop (hourly)
    python -m qq.jobs.cleanup --once     # one pass

Ended or expired sessions are kept for 30 days (to investigate a problem), then deleted with their spent tokens.
Failed sign-in counters go a day after the last failure, unless still locked.
Quotation PDFs of deleted customers that couldn't be deleted at the time are deleted here.
"""
import argparse
import asyncio
import logging
from datetime import timedelta

from sqlalchemy import delete, or_, select

from qq.control.db import control_sessionmaker
from qq.control.models import AdminSession, LoginThrottle, PasswordResetToken, TenantDatabase, UserSession
from qq.security import now
from qq.showroom.customer_deletion import finish_files
from qq.showroom.tenant_db import session_for

log = logging.getLogger("qq.jobs.cleanup")
KEEP_SESSIONS = timedelta(days=30)
KEEP_COUNTERS = timedelta(days=1)
KEEP_RESET_TOKENS = timedelta(days=30)


async def run_once() -> int:
    old, deleted = now() - KEEP_SESSIONS, 0
    reset_old = now() - KEEP_RESET_TOKENS
    async with control_sessionmaker()() as session:
        for model in (UserSession, AdminSession):
            deleted += (await session.execute(delete(model).where(
                or_(model.expires_at < old, model.revoked_at < old)))).rowcount
        deleted += (await session.execute(delete(PasswordResetToken).where(
            or_(PasswordResetToken.expires_at < reset_old,
                PasswordResetToken.used_at < reset_old,
                PasswordResetToken.revoked_at < reset_old)))).rowcount
        deleted += (await session.execute(delete(LoginThrottle).where(
            LoginThrottle.updated_at < now() - KEEP_COUNTERS,
            or_(LoginThrottle.locked_until.is_(None), LoginThrottle.locked_until < now())))).rowcount
        await session.commit()
        tenants = (await session.execute(select(TenantDatabase.tenant_id).where(
            TenantDatabase.state == "READY"))).scalars().all()
    for tenant_id in tenants:
        try:
            async with await session_for(tenant_id) as db:
                deleted += await finish_files(db, tenant_id)
        except Exception:
            log.exception("Clean-up failed for showroom %s", tenant_id)
    return deleted


async def run_forever(interval: float = 3600.0) -> None:
    while True:
        try:
            await run_once()
        except Exception:
            log.exception("Clean-up pass failed")
        await asyncio.sleep(interval)


if __name__ == "__main__":
    from qq.process import start_worker

    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    once = parser.parse_args().once

    async def main() -> None:
        await start_worker("jobs")
        await (run_once() if once else run_forever())

    asyncio.run(main())
