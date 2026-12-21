"""Start-up checks: a service refuses to start with unsafe settings, or with secrets that belong to another one.

Missing requirements stop a service everywhere. The production rules apply only when APP_ENV=production.
"""
import logging
from urllib.parse import urlsplit

from sqlalchemy import text

from qq.settings import Settings, get_settings

log = logging.getLogger("qq.process")

SECRETS = {"PROVISIONER_DB_PASSWORD": "provisioner_db_password", "SECRETS_MASTER_KEY": "secrets_master_key",
           "SECRETS_OWNER_KEY": "secrets_owner_key", "ADMIN_MFA_KEY": "admin_mfa_key",
           "SHOWROOM_JWT_SIGNING_KEY": "showroom_jwt_key", "ADMIN_JWT_SIGNING_KEY": "admin_jwt_key"}
NEEDS = {
    "api": {"SECRETS_MASTER_KEY", "SHOWROOM_JWT_SIGNING_KEY"},
    "admin-api": {"ADMIN_MFA_KEY", "ADMIN_JWT_SIGNING_KEY"},
    "jobs": {"SECRETS_MASTER_KEY"},
    "provisioning": {"PROVISIONER_DB_PASSWORD", "SECRETS_MASTER_KEY", "SECRETS_OWNER_KEY"},
}
TAKES_PAYMENTS = {"api", "jobs"}
SENDS_EMAIL = {"api", "admin-api", "jobs"}
TLS_MODES = ("require", "verify-ca", "verify-full")
MIN_SECRET = 32


class UnsafeConfiguration(RuntimeError):
    pass


def _https(url: str) -> bool:
    parts = urlsplit(url)
    return parts.scheme == "https" and bool(parts.hostname) and parts.hostname not in ("localhost", "127.0.0.1")


def problems(process: str, s: Settings, mail=None) -> list[str]:
    """Everything wrong with this configuration, by setting name. Never includes a value."""
    needs = NEEDS[process]
    held = {name: getattr(s, attr).get_secret_value() for name, attr in SECRETS.items()
            if getattr(s, attr) is not None and getattr(s, attr).get_secret_value()}
    out = [f"{name} is missing" for name in sorted(needs - held.keys())]
    payment_secret = s.razorpay_key_secret.get_secret_value() if s.razorpay_key_secret else ""
    razorpay = process in TAKES_PAYMENTS and s.payments_backend == "razorpay"
    if razorpay and not (s.razorpay_key_id and payment_secret):
        out.append("RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET are both needed")
    if not s.is_production:
        return out
    if s.payments_backend == "test":
        out.append("PAYMENTS_BACKEND must not be test: plans and credits would be free")
    if razorpay and s.razorpay_key_id and not s.razorpay_key_id.startswith("rzp_live_"):
        out.append("RAZORPAY_KEY_ID must be a live key: test payments would give plans and credits away")
    if payment_secret and process not in TAKES_PAYMENTS:
        out.append("RAZORPAY_KEY_SECRET must not be given to this service")
    out += [f"{name} must not be given to this service" for name in sorted(held.keys() - needs)]
    out += [f"{name} is too short (use {MIN_SECRET} characters or more)"
            for name in sorted(needs & held.keys()) if len(held[name]) < MIN_SECRET]
    if len(set(held.values())) != len(held):
        out.append("Two secrets have the same value")
    if s.db_sslmode not in TLS_MODES:
        out.append(f"DB_SSLMODE must be one of {', '.join(TLS_MODES)}")
    if s.customer_db_tls != "verify-full":
        out.append("CUSTOMER_DB_TLS must be verify-full")
    if s.expose_invitation_token:
        out.append("EXPOSE_INVITATION_TOKEN_IN_RESPONSE must be off")
    if s.breached_password_check == "off":
        out.append("BREACHED_PASSWORD_CHECK must be on")
    out += ["CORS_ALLOWED_ORIGINS must list https:// origins only"
            for o in s.cors_origins.split(",") if o.strip() and not _https(o.strip())][:1]
    if process in SENDS_EMAIL:
        if mail is None:
            from qq.mail import mail_settings

            mail = mail_settings()
        if mail.backend != "smtp":
            out.append("EMAIL_BACKEND must be smtp")
        elif not (mail.smtp_host and mail.smtp_user and mail.smtp_password.get_secret_value()):
            out.append("EMAIL_SMTP_HOST, EMAIL_SMTP_USER and EMAIL_API_KEY are all needed")
        if ".invalid" in mail.from_address:
            out.append("EMAIL_FROM_ADDRESS is still the placeholder")
        if not _https(mail.app_base_url):
            out.append("APP_BASE_URL must be the app's public https:// address")
    return out


def check_configuration(process: str) -> None:
    found = problems(process, get_settings())
    if found:
        raise UnsafeConfiguration(f"The {process} service won't start: " + "; ".join(found))


async def check_database_role(process: str) -> None:
    """In production, refuses to run as a role that could rewrite the audit log or change the schema."""
    if not get_settings().is_production:
        return
    from qq.control.db import control_engine

    async with control_engine().connect() as conn:
        too_strong = (await conn.execute(text(
            "SELECT has_table_privilege(current_user, 'platform_audit_log', 'UPDATE') "
            "OR has_table_privilege(current_user, 'platform_audit_log', 'DELETE') "
            "OR has_schema_privilege(current_user, 'public', 'CREATE')"))).scalar_one()
    if too_strong:
        raise UnsafeConfiguration(f"The {process} service won't start: CONTROL_DB_USER has owner-level rights")


async def start_worker(process: str) -> None:
    """Call first in every worker's main."""
    check_configuration(process)
    await check_database_role(process)
