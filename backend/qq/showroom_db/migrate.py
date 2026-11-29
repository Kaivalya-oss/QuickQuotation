"""Applies the showroom schema (migrations_showroom) to one showroom database, as its owner role."""
import asyncio
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy.engine import URL

from qq.settings import BACKEND_DIR, get_settings

SCRIPT_DIR = BACKEND_DIR / "migrations_showroom"


def _config(url: str, runtime_role: str) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(SCRIPT_DIR))
    cfg.attributes["url"] = url
    cfg.attributes["runtime_role"] = runtime_role
    return cfg


def head_revision() -> str:
    cfg = Config()
    cfg.set_main_option("script_location", str(SCRIPT_DIR))
    return ScriptDirectory.from_config(cfg).get_current_head()


def owner_url(database: str, owner_role: str, password: str) -> str:
    s = get_settings()
    return URL.create("postgresql+asyncpg", username=owner_role, password=password, host=s.db_host,
                      port=s.db_port, database=database).render_as_string(hide_password=False)


async def upgrade_showroom(database: str, owner_role: str, password: str, runtime_role: str) -> str:
    """Runs in a worker thread: Alembic's env starts its own event loop. Returns the head revision applied."""
    cfg = _config(owner_url(database, owner_role, password), runtime_role)
    await asyncio.to_thread(command.upgrade, cfg, "head")
    return head_revision()
