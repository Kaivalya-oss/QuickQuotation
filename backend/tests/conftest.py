"""Test harness. Uses only the qq_control_test database on the local qq stack; every test starts empty."""
import os
import subprocess
import sys
import uuid

os.environ.update(QQ_FAST_PASSWORD_HASHING="1", CONTROL_DB_NAME="qq_control_test", DB_NULLPOOL="1", APP_ENV="test", EMAIL_BACKEND="memory",
                  EXPOSE_INVITATION_TOKEN_IN_RESPONSE="1", SECRETS_DIR="/tmp/qq-test-secrets",
                  SHOWROOM_DB_PREFIX="qq_srt_", STORAGE_DIR="/tmp/qq-test-storage")

import pyotp  # noqa: E402
import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from qq import mail  # noqa: E402
from qq.apps import create_admin_app, create_showroom_app  # noqa: E402
from qq.showroom.tenant_db import dispose_all  # noqa: E402
from qq.control.db import control_sessionmaker  # noqa: E402
from qq.control.models import ControlBase, Tenant, TenantMembership, UserAccount  # noqa: E402
from qq.security import hash_password  # noqa: E402

PASSWORD = "correct-horse-battery-staple"


async def _drop_test_showroom_databases():
    """Drops databases and roles the provisioner made for earlier test runs (prefix qq_srt_ only)."""
    import asyncpg

    from qq.provisioning.worker import _admin_dsn

    conn = await asyncpg.connect(**_admin_dsn())
    try:
        for (name,) in await conn.fetch("SELECT datname FROM pg_database WHERE datname LIKE 'qq!_srt!_%' ESCAPE '!'"):
            await conn.execute(f'SET ROLE "{name}_owner"')
            await conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
            await conn.execute("RESET ROLE")
        for (name,) in await conn.fetch("SELECT rolname FROM pg_roles WHERE rolname LIKE 'qq!_srt!_%' ESCAPE '!'"):
            await conn.execute(f'DROP ROLE IF EXISTS "{name}"')
    finally:
        await conn.close()


def pytest_sessionstart(session):
    import asyncio

    asyncio.run(_drop_test_showroom_databases())
    env = {**os.environ, "QQ_CONTROL_DB_OVERRIDE": "qq_control_test"}
    for args in (["downgrade", "base"], ["upgrade", "head"]):
        subprocess.run([sys.executable, "-m", "alembic", "-c", "alembic_control.ini", *args], check=True, env=env)


@pytest_asyncio.fixture(autouse=True)
async def _clean():
    tables = ", ".join(t.name for t in ControlBase.metadata.sorted_tables)
    async with control_sessionmaker()() as s:
        await s.execute(text(f"TRUNCATE {tables} CASCADE"))
        await s.commit()
    mail.SENT.clear()
    from qq.messaging.providers import MEMORY_EMAIL, SANDBOX_WHATSAPP

    MEMORY_EMAIL.reset()
    SANDBOX_WHATSAPP.reset()
    yield
    await dispose_all()


@pytest_asyncio.fixture
async def showroom():
    async with AsyncClient(transport=ASGITransport(app=create_showroom_app()), base_url="http://showroom") as c:
        yield c


@pytest_asyncio.fixture
async def admin():
    async with AsyncClient(transport=ASGITransport(app=create_admin_app()), base_url="http://admin") as c:
        yield c


def H(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def unique(prefix: str = "x") -> str:
    return f"{prefix}{uuid.uuid4().hex[:10]}"


async def make_user(email: str | None = None, password: str = PASSWORD, status: str = "ACTIVE") -> UserAccount:
    async with control_sessionmaker()() as s:
        user = UserAccount(email=email or f"{unique('u')}@example.com", full_name="Test User",
                           password_hash=hash_password(password), status=status)
        s.add(user)
        await s.commit()
        return user


async def make_tenant(name: str | None = None, status: str = "ACTIVE") -> Tenant:
    async with control_sessionmaker()() as s:
        tenant = Tenant(name=name or unique("Showroom "), slug=unique("s"), status=status)
        s.add(tenant)
        await s.commit()
        return tenant


async def add_member(tenant: Tenant, user: UserAccount, role: str = "OWNER", status: str = "ACTIVE"
                     ) -> TenantMembership:
    async with control_sessionmaker()() as s:
        m = TenantMembership(tenant_id=tenant.id, user_id=user.id, email=user.email, role=role, status=status)
        s.add(m)
        await s.commit()
        return m


def totp_code(secret: str, offset_steps: int = 0) -> str:
    import time

    totp = pyotp.TOTP(secret)
    return totp.generate_otp(int(time.time()) // 30 + offset_steps)


ADMIN_EMAIL = "admin@example.com"


async def admin_token(admin) -> str:
    """Creates and enrols the Platform Admin; returns an access token."""
    from qq.admin.bootstrap import create_platform_admin

    async with control_sessionmaker()() as s:
        await create_platform_admin(s, ADMIN_EMAIL, PASSWORD)
    r = await admin.post("/api/v1/admin/auth/login", json={"email": ADMIN_EMAIL, "password": PASSWORD})
    enroll = r.json()["data"]["enroll_token"]
    r = await admin.post("/api/v1/admin/auth/mfa/enroll/start", json={"enroll_token": enroll})
    secret = r.json()["data"]["secret_display"]
    r = await admin.post("/api/v1/admin/auth/mfa/enroll/confirm", json={"enroll_token": enroll, "code": totp_code(secret)})
    return r.json()["data"]["access_token"]
