"""Developer tool: autogenerates a showroom-schema migration by diffing the models against a scratch database.

    python -m scripts.autogen_showroom "add catalogue"

Creates a throwaway database (qq_autogen_scratch) as the provisioner, brings it to the current head, writes the
new revision file, then drops the scratch database. Review the generated file before committing.
"""
import asyncio
import sys

import asyncpg
from alembic import command

from qq.provisioning.worker import _admin_dsn
from qq.settings import get_settings
from qq.showroom_db.migrate import _config, owner_url

SCRATCH = "qq_autogen_scratch"


async def _recreate() -> None:
    conn = await asyncpg.connect(**_admin_dsn())
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{SCRATCH}" WITH (FORCE)')
        await conn.execute(f'CREATE DATABASE "{SCRATCH}"')
    finally:
        await conn.close()
    conn = await asyncpg.connect(**_admin_dsn(SCRATCH))
    try:
        await conn.execute("CREATE EXTENSION IF NOT EXISTS citext")
        await conn.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto")
    finally:
        await conn.close()


async def _drop() -> None:
    conn = await asyncpg.connect(**_admin_dsn())
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{SCRATCH}" WITH (FORCE)')
    finally:
        await conn.close()


def main(message: str) -> None:
    s = get_settings()
    asyncio.run(_recreate())
    try:
        cfg = _config(owner_url(SCRATCH, s.provisioner_db_user, s.provisioner_db_password.get_secret_value()),
                      s.provisioner_db_user)
        command.upgrade(cfg, "head")
        command.revision(cfg, message=message, autogenerate=True)
    finally:
        asyncio.run(_drop())


if __name__ == "__main__":
    main(sys.argv[1])
