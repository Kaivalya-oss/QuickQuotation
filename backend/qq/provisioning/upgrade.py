"""Brings every existing showroom database to the latest schema. Run it on each release, before starting the new
version (new showrooms are created up to date):

    python -m qq.provisioning.upgrade

One showroom's failure doesn't stop the others; the exit code is 1 if any failed, and running it again is safe.
"""
import asyncio
import logging

from sqlalchemy import select

from qq.control.db import control_sessionmaker
from qq.control.models import TenantDatabase
from qq.provisioning.worker import _migrate
from qq.showroom_db.migrate import head_revision

log = logging.getLogger("qq.provisioning.upgrade")


async def upgrade_all() -> tuple[int, int]:
    """(upgraded, failed)"""
    upgraded = failed = 0
    async with control_sessionmaker()() as session:
        rows = (await session.execute(select(TenantDatabase).where(
            TenantDatabase.state == "READY", TenantDatabase.schema_version.is_distinct_from(head_revision())))).scalars()
        for row in list(rows):
            try:
                row.schema_version = await _migrate(row)
                await session.commit()
                upgraded += 1
            except Exception as exc:
                await session.rollback()
                failed += 1
                log.error("Upgrading %s failed: %s", row.database_name, type(exc).__name__)
    return upgraded, failed


if __name__ == "__main__":
    from qq.process import start_worker

    async def main() -> int:
        await start_worker("provisioning")
        done, bad = await upgrade_all()
        print(f"{done} showroom database(s) upgraded to {head_revision()}, {bad} failed")
        return 1 if bad else 0

    logging.basicConfig(level=logging.WARNING)
    raise SystemExit(asyncio.run(main()))
