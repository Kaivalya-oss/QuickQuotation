"""Showroom-schema migrations. Run by the provisioning worker, as the showroom's owner role, on one showroom
database at a time. The URL and runtime role name come from config.attributes (see qq/showroom_db/migrate.py)."""
import asyncio

from alembic import context
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from qq.settings import get_settings
from qq.showroom_db.models import ShowroomBase

config = context.config
target_metadata = ShowroomBase.metadata


def _do_run(connection):
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def _run() -> None:
    engine = create_async_engine(config.attributes["url"], poolclass=NullPool,
                                 connect_args=get_settings().db_connect_args)
    async with engine.connect() as connection:
        await connection.run_sync(_do_run)
    await engine.dispose()


asyncio.run(_run())
