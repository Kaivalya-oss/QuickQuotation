"""Test harness. Uses only the qq_control_test database on the local qq stack; every test starts empty."""
import os
import subprocess
import sys
import uuid

os.environ.update(CONTROL_DB_NAME="qq_control_test", DB_NULLPOOL="1", APP_ENV="test",
                  EXPOSE_INVITATION_TOKEN_IN_RESPONSE="1", SECRETS_DIR="/tmp/qq-test-secrets")

import pyotp  # noqa: E402
import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from qq.apps import create_admin_app, create_showroom_app  # noqa: E402
from qq.control.db import control_sessionmaker  # noqa: E402
from qq.control.models import ControlBase, Tenant, TenantMembership, UserAccount  # noqa: E402
from qq.security import hash_password  # noqa: E402

PASSWORD = "correct-horse-battery-staple"


def pytest_sessionstart(session):
    env = {**os.environ, "QQ_CONTROL_DB_OVERRIDE": "qq_control_test"}
    for args in (["downgrade", "base"], ["upgrade", "head"]):
        subprocess.run([sys.executable, "-m", "alembic", "-c", "alembic_control.ini", *args], check=True, env=env)


@pytest_asyncio.fixture(autouse=True)
async def _clean():
    tables = ", ".join(t.name for t in ControlBase.metadata.sorted_tables)
    async with control_sessionmaker()() as s:
        await s.execute(text(f"TRUNCATE {tables} CASCADE"))
        await s.commit()
    yield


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
