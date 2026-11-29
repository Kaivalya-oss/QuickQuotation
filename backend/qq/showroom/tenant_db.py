"""Connections to showroom databases: one engine per showroom, using that showroom's runtime role.

The showroom comes only from the caller's server-side session (Caller.tenant_id). Engines are never shared
between showrooms.
"""
import uuid
from collections.abc import AsyncIterator

from fastapi import Depends
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from qq.control.db import control_sessionmaker
from qq.control.models import TenantDatabase
from qq.errors import forbidden
from qq.secrets_store import secret_store
from qq.settings import get_settings
from qq.showroom.context import Caller, open_showroom_caller

_engines: dict[uuid.UUID, AsyncEngine] = {}


async def engine_for(tenant_id: uuid.UUID) -> AsyncEngine:
    engine = _engines.get(tenant_id)
    if engine is not None:
        return engine
    async with control_sessionmaker()() as control:
        row = await control.get(TenantDatabase, tenant_id)
    if row is None or row.state != "READY":
        raise forbidden("This showroom isn't ready yet.", "SHOWROOM_NOT_READY")
    s = get_settings()
    url = URL.create("postgresql+asyncpg", username=row.runtime_role_name,
                     password=secret_store().get(row.runtime_secret_ref), host=s.db_host, port=s.db_port,
                     database=row.database_name)
    connect_args = {} if s.db_sslmode == "disable" else {"ssl": s.db_sslmode}
    if s.db_nullpool:
        engine = create_async_engine(url, poolclass=NullPool, connect_args=connect_args)
    else:
        engine = create_async_engine(url, pool_size=5, max_overflow=5, pool_pre_ping=True, connect_args=connect_args)
    _engines[tenant_id] = engine
    return engine


async def showroom_db(caller: Caller = Depends(open_showroom_caller)) -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: a session on the caller's showroom database."""
    maker = async_sessionmaker(await engine_for(caller.tenant_id), expire_on_commit=False)
    async with maker() as session:
        yield session


async def session_for(tenant_id: uuid.UUID) -> AsyncSession:
    """For background jobs, which process one showroom at a time."""
    return async_sessionmaker(await engine_for(tenant_id), expire_on_commit=False)()


async def dispose_all() -> None:
    for engine in _engines.values():
        await engine.dispose()
    _engines.clear()
