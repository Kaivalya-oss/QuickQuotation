"""Where a showroom's database is, and how to connect to it. Every connection to a showroom database starts here.

PLATFORM  on our own database server (DB_HOST). We create it, back it up and delete it.
CUSTOMER  on the customer's own server, reached over the internet. They create it, back it up and own it; we only add
          our tables. The server must prove who it is with a certificate (TLS "verify-full"), never just encrypt.
"""
import ssl
from functools import lru_cache
from pathlib import Path

import asyncpg
from sqlalchemy.engine import URL

from qq.control.models import TenantDatabase
from qq.settings import get_settings

CONNECT_SECONDS = 5  # a customer's server that doesn't answer mustn't hold everybody else up
QUERY_SECONDS = 30


def customer_held(row: TenantDatabase) -> bool:
    return row.held_by == "CUSTOMER"


@lru_cache
def _customer_tls() -> ssl.SSLContext | bool:
    s = get_settings()
    if s.customer_db_tls == "disable":
        if s.app_env != "test":
            raise RuntimeError("CUSTOMER_DB_TLS can only be off in tests")
        return False
    context = ssl.create_default_context()  # checks the certificate and the host name
    if Path(s.customer_db_ca_file).exists():
        context.load_verify_locations(s.customer_db_ca_file)
    return context


def _tls(row: TenantDatabase):
    s = get_settings()
    if customer_held(row):
        return _customer_tls()
    return False if s.db_sslmode == "disable" else s.db_sslmode


def address(row: TenantDatabase) -> tuple[str, int]:
    s = get_settings()
    if not customer_held(row):
        return s.db_host, s.db_port
    if not row.host or not row.port:
        raise RuntimeError("This showroom's database address isn't known yet")
    return row.host, row.port


def dsn(row: TenantDatabase, user: str, password: str) -> dict:
    """For a direct connection: asyncpg.connect(**dsn(...))."""
    host, port = address(row)
    out = {"host": host, "port": port, "user": user, "password": password, "database": row.database_name,
           "ssl": _tls(row) or None}
    return {**out, "timeout": CONNECT_SECONDS} if customer_held(row) else out


def url(row: TenantDatabase, user: str, password: str) -> URL:
    host, port = address(row)
    return URL.create("postgresql+asyncpg", username=user, password=password, host=host, port=port,
                      database=row.database_name)


def connect_args(row: TenantDatabase, limit_queries: bool = True) -> dict:
    tls = _tls(row)
    out = {"ssl": tls} if tls else {}
    if customer_held(row):
        out["timeout"] = CONNECT_SECONDS
        if limit_queries:
            out["command_timeout"] = QUERY_SECONDS
    return out


# ---------- what went wrong, in words the person setting it up can act on ----------

PROBLEMS = {
    "DATABASE_UNREACHABLE": "The database didn't answer. Check the address and port, that public access is on, and "
                            "that its inbound rule allows this server's IP address.",
    "DATABASE_CERTIFICATE": "The database couldn't prove who it is with a trusted certificate, so no password was "
                            "sent. Use the exact address the provider shows, not an IP address.",
    "DATABASE_PASSWORD": "The database refused a user name or password.",
    "DATABASE_MISSING": "There is no database with that name on the server.",
    "DATABASE_PERMISSION": "A database user lacks a right it needs. Repeat step 4 of the customer database guide.",
    "DATABASE_REFUSED": "The database refused the connection. It may be full, starting up, or not allow this server.",
}


def problem_code(exc: BaseException) -> str | None:
    """Which of PROBLEMS this is, or None if the database could be reached and something else is wrong."""
    seen = 0
    while exc is not None and seen < 6:
        # A server without encryption answers "no" to it, which arrives as an ordinary connection error.
        if isinstance(exc, ssl.SSLError) or (isinstance(exc, ConnectionError) and "SSL" in str(exc)):
            return "DATABASE_CERTIFICATE"
        if isinstance(exc, (asyncpg.InvalidPasswordError, asyncpg.InvalidAuthorizationSpecificationError)):
            return "DATABASE_PASSWORD"
        if isinstance(exc, asyncpg.InvalidCatalogNameError):
            return "DATABASE_MISSING"
        if isinstance(exc, asyncpg.InsufficientPrivilegeError):
            return "DATABASE_PERMISSION"
        if isinstance(exc, (asyncpg.CannotConnectNowError, asyncpg.TooManyConnectionsError)):
            return "DATABASE_REFUSED"
        if isinstance(exc, (OSError, asyncpg.PostgresConnectionError)):
            return "DATABASE_UNREACHABLE"
        exc, seen = getattr(exc, "orig", None) or exc.__cause__, seen + 1
    return None
