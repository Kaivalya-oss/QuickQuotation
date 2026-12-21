"""Connections to showroom databases: one engine per showroom, using that showroom's runtime role.

The showroom comes only from the caller's server-side session (Caller.tenant_id). Engines are never shared
between showrooms.

A database kept by the customer can stop answering, move, or get new passwords at any time, without us knowing. So
for those the address is looked up again every few seconds, the connection is tried before it is used, and a database
that doesn't answer is left alone for a while: its own staff get a clear message and nobody else waits for it.
"""
import logging
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from qq.control.db import control_sessionmaker
from qq.control.models import TenantDatabase
from qq.errors import DatabaseUnavailable, forbidden
from qq.secrets_store import secret_store
from qq.settings import get_settings
from qq.showroom.context import Caller, open_showroom_caller
from qq.showroom_db import place

log = logging.getLogger("qq.showroom_db")
RECHECK, LEAVE_ALONE, FORGET = 10, 30, 600  # seconds


@dataclass
class _Held:
    """A customer's database."""
    engine: AsyncEngine
    where: tuple
    checked: float
    used: float = field(default_factory=time.monotonic)


_engines: dict[uuid.UUID, AsyncEngine] = {}
_held: dict[uuid.UUID, _Held] = {}
_down: dict[uuid.UUID, float] = {}  # not tried again before this time


def _where(row: TenantDatabase) -> tuple:
    return row.host, row.port, row.database_name, row.runtime_role_name, row.runtime_secret_ref


def _new_engine(row: TenantDatabase) -> AsyncEngine:
    s = get_settings()
    url = place.url(row, row.runtime_role_name, secret_store().get(row.runtime_secret_ref))
    args = place.connect_args(row)
    if s.db_nullpool:
        return create_async_engine(url, poolclass=NullPool, connect_args=args)
    size = 3 if place.customer_held(row) else 5
    return create_async_engine(url, pool_size=size, max_overflow=size, pool_pre_ping=True, connect_args=args)


async def _row(tenant_id: uuid.UUID) -> TenantDatabase | None:
    async with control_sessionmaker()() as control:
        return await control.get(TenantDatabase, tenant_id)


async def _forget(tenant_id: uuid.UUID) -> None:
    held = _held.pop(tenant_id, None)
    if held is not None:
        await held.engine.dispose()


async def _forget_unused(at: float) -> None:
    for tenant_id in [t for t, h in _held.items() if at - h.used > FORGET]:
        await _forget(tenant_id)


async def engine_for(tenant_id: uuid.UUID) -> AsyncEngine:
    engine = _engines.get(tenant_id)
    if engine is not None:
        return engine
    at = time.monotonic()
    await _forget_unused(at)
    if _down.get(tenant_id, 0) > at:
        raise DatabaseUnavailable()
    held = _held.get(tenant_id)
    if held is not None and at - held.checked < RECHECK:
        held.used = at
        return held.engine
    row = await _row(tenant_id)
    if row is None or row.state != "READY":
        await _forget(tenant_id)
        if row is not None and place.customer_held(row) and row.state not in ("AWAITING_DETAILS", "DELETING", "DELETED"):
            raise DatabaseUnavailable()  # being reconnected, or not updated yet because it couldn't be reached
        raise forbidden("This showroom isn't ready yet.", "SHOWROOM_NOT_READY")
    if not place.customer_held(row):
        engine = _engines[tenant_id] = _new_engine(row)
        return engine
    held = _held.get(tenant_id)  # looked up again: another request may have been here while we read the row
    if held is not None and held.where == _where(row):
        held.checked = held.used = at
        return held.engine
    await _forget(tenant_id)
    held = _held[tenant_id] = _Held(_new_engine(row), _where(row), at)
    return held.engine


async def _open(tenant_id: uuid.UUID) -> AsyncSession:
    session = async_sessionmaker(await engine_for(tenant_id), expire_on_commit=False)()
    if tenant_id in _held:
        try:
            await session.connection()
        except Exception as exc:
            await session.close()
            code = place.problem_code(exc)
            if code is None:
                raise
            _down[tenant_id] = time.monotonic() + LEAVE_ALONE
            await _forget(tenant_id)
            log.warning("The customer-held database of showroom %s can't be used: %s", tenant_id, code)
            raise DatabaseUnavailable() from None
        _down.pop(tenant_id, None)
    return session


async def showroom_db(caller: Caller = Depends(open_showroom_caller)) -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: a session on the caller's showroom database."""
    async with await _open(caller.tenant_id) as session:
        yield session


async def session_for(tenant_id: uuid.UUID) -> AsyncSession:
    """For background jobs, which process one showroom at a time."""
    return await _open(tenant_id)


async def dispose_all() -> None:
    for engine in [*_engines.values(), *(h.engine for h in _held.values())]:
        await engine.dispose()
    _engines.clear()
    _held.clear()
    _down.clear()
