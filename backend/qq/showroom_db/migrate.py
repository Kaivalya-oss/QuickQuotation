"""Applies the showroom schema (migrations_showroom) to one showroom database, as its owner role."""
import asyncio
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy.engine import URL

from qq.control.models import TenantDatabase
from qq.settings import BACKEND_DIR, get_settings
from qq.showroom_db import place

SCRIPT_DIR = BACKEND_DIR / "migrations_showroom"


def _config(url: str, runtime_role: str, connect_args: dict | None = None) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(SCRIPT_DIR))
    cfg.attributes["url"] = url
    cfg.attributes["runtime_role"] = runtime_role
    cfg.attributes["connect_args"] = get_settings().db_connect_args if connect_args is None else connect_args
    return cfg


def head_revision() -> str:
    cfg = Config()
    cfg.set_main_option("script_location", str(SCRIPT_DIR))
    return ScriptDirectory.from_config(cfg).get_current_head()


def owner_url(database: str, owner_role: str, password: str) -> str:
    """For a database on our own server (developer tools and tests)."""
    s = get_settings()
    return URL.create("postgresql+asyncpg", username=owner_role, password=password, host=s.db_host,
                      port=s.db_port, database=database).render_as_string(hide_password=False)


async def upgrade_showroom(row: TenantDatabase, password: str) -> str:
    """Runs in a worker thread: Alembic's env starts its own event loop. Returns the head revision applied."""
    url = place.url(row, row.owner_role_name, password).render_as_string(hide_password=False)
    cfg = _config(url, row.runtime_role_name, place.connect_args(row, limit_queries=False))
    await asyncio.to_thread(command.upgrade, cfg, "head")
    return head_revision()
