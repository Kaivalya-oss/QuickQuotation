"""Connections to the control-plane database."""
from collections.abc import AsyncIterator
from functools import lru_cache

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from qq.settings import get_settings


@lru_cache
def control_engine() -> AsyncEngine:
    settings = get_settings()
    if settings.db_nullpool:  # tests: no connection reuse across event loops
        return create_async_engine(settings.control_url(), poolclass=NullPool,
                                   connect_args=settings.db_connect_args)
    return create_async_engine(settings.control_url(), pool_size=10, max_overflow=10, pool_pre_ping=True,
                               connect_args=settings.db_connect_args)


@lru_cache
def control_sessionmaker() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(control_engine(), expire_on_commit=False)


async def control_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: one control-plane session per request, rolled back unless committed."""
    async with control_sessionmaker()() as session:
        yield session
