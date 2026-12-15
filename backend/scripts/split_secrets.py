"""One-off: moves showrooms' owner-role passwords to their own store and key (they used to share the runtime one).
Safe to run again. Needs both SECRETS_MASTER_KEY and SECRETS_OWNER_KEY.

    python -m scripts.split_secrets
"""
import asyncio

from sqlalchemy import select

from qq.control.db import control_sessionmaker
from qq.control.models import TenantDatabase
from qq.secrets_store import owner_secret_store, secret_store


async def main() -> int:
    old, new, moved = secret_store(), owner_secret_store(), 0
    async with control_sessionmaker()() as session:
        rows = (await session.execute(select(TenantDatabase).where(
            TenantDatabase.owner_secret_ref.like("local:%")).with_for_update())).scalars().all()
        for row in rows:
            before, row.owner_secret_ref = row.owner_secret_ref, new.new_ref()
            if old.exists(before):  # not there yet if provisioning hasn't reached that step
                new.put(row.owner_secret_ref, old.get(before))
            await session.commit()
            old.delete(before)
            moved += 1
    return moved


if __name__ == "__main__":
    print(f"Owner passwords moved: {asyncio.run(main())}")
