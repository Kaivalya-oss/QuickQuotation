"""Control-plane migrations. Target database: QQ_CONTROL_DB_OVERRIDE if set (tests), else CONTROL_DB_NAME.

Runs as the database owner (qq_control), which no running service uses. After every run the services' own roles are
given exactly the rights in qq/control/grants.py, so a new table is closed to them until it is listed there."""
import asyncio
import os

from alembic import context
from sqlalchemy.ext.asyncio import create_async_engine

from qq.control.grants import apply_grants
from qq.control.models import ControlBase
from qq.settings import get_settings

target_metadata = ControlBase.metadata


def _do_run(connection):
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()
        apply_grants(connection, require_roles=get_settings().is_production)


async def _run() -> None:
    settings = get_settings()
    engine = create_async_engine(settings.control_url(os.environ.get("QQ_CONTROL_DB_OVERRIDE")),
                                 connect_args=settings.db_connect_args)
    async with engine.connect() as connection:
        await connection.run_sync(_do_run)
    await engine.dispose()


asyncio.run(_run())
