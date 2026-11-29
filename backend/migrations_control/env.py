"""Control-plane migrations. Target database: QQ_CONTROL_DB_OVERRIDE if set (tests), else CONTROL_DB_NAME."""
import asyncio
import os

from alembic import context
from sqlalchemy.ext.asyncio import create_async_engine

from qq.control.models import ControlBase
from qq.settings import get_settings

target_metadata = ControlBase.metadata


def _do_run(connection):
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def _run() -> None:
    url = get_settings().control_url(os.environ.get("QQ_CONTROL_DB_OVERRIDE"))
    engine = create_async_engine(url)
    async with engine.connect() as connection:
        await connection.run_sync(_do_run)
    await engine.dispose()


asyncio.run(_run())
