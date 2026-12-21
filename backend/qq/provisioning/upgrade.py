"""Brings every existing showroom database to the latest schema. Run it on each release, before starting the new
version (new showrooms are created up to date):

    python -m qq.provisioning.upgrade

A database the customer keeps can be out of reach, or changed by them in a way we can't update. That must not hold
back everybody else's update, so its showroom is paused instead (its staff are told). One that was out of reach is
updated by the provisioning worker as soon as it answers again; for the rest, use "Try the database again".

One showroom's failure doesn't stop the others; the exit code is 1 if any failed, and running it again is safe.
"""
import asyncio
import logging

from sqlalchemy import select

from qq.control.db import control_sessionmaker
from qq.control.models import TenantDatabase
from qq.provisioning.worker import _migrate
from qq.security import now
from qq.showroom_db.migrate import head_revision
from qq.showroom_db.place import customer_held, problem_code

log = logging.getLogger("qq.provisioning.upgrade")


async def upgrade_all() -> tuple[int, int, int]:
    """(upgraded, failed, paused: the customer keeps the database and it couldn't be updated)"""
    upgraded = failed = paused = 0
    async with control_sessionmaker()() as session:
        behind = (await session.execute(select(TenantDatabase.tenant_id).where(
            TenantDatabase.state == "READY", TenantDatabase.schema_version.is_distinct_from(head_revision())))).scalars()
        for tenant_id in list(behind):
            row = await session.get(TenantDatabase, tenant_id, populate_existing=True)
            try:
                row.schema_version = await _migrate(row)
                await session.commit()
                upgraded += 1
            except Exception as exc:
                await session.rollback()
                await session.refresh(row)
                if customer_held(row):
                    code = problem_code(exc) or "UPDATE_FAILED"
                    row.state, row.failed_at_state = "FAILED", "PRIVILEGES_SET"
                    row.last_error_code, row.updated_at = code, now()
                    await session.commit()
                    paused += 1
                    log.error("%s is kept by the customer and couldn't be updated (%s); its showroom is paused",
                              row.database_name, code)
                    continue
                failed += 1
                log.error("Upgrading %s failed: %s", row.database_name, type(exc).__name__)
    return upgraded, failed, paused


if __name__ == "__main__":
    from qq.process import start_worker

    async def main() -> int:
        await start_worker("provisioning")
        done, bad, paused = await upgrade_all()
        print(f"{done} showroom database(s) upgraded to {head_revision()}, {bad} failed, {paused} paused (kept by the "
              "customer)")
        return 1 if bad else 0

    logging.basicConfig(level=logging.WARNING)
    raise SystemExit(asyncio.run(main()))
