"""Outgoing platform email (invitations now; quotations later).

Backends:
    memory  - kept in a list (tests)
    console - logs the message to stdout (local development only; refused in production)
    smtp    - a transactional email provider over SMTP with STARTTLS
"""
import asyncio
import logging
import smtplib
import ssl
from dataclasses import dataclass, field
from datetime import date
from email.message import EmailMessage
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from qq.settings import BACKEND_DIR, get_settings

log = logging.getLogger("qq.mail")


class MailSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", extra="ignore")
    backend: Literal["memory", "console", "smtp"] = Field("console", alias="EMAIL_BACKEND")
    from_address: str = Field("QuickQuotation <no-reply@quickquotation.invalid>", alias="EMAIL_FROM_ADDRESS")
    smtp_host: str = Field("", alias="EMAIL_SMTP_HOST")
    smtp_port: int = Field(587, alias="EMAIL_SMTP_PORT")
    smtp_user: str = Field("", alias="EMAIL_SMTP_USER")
    smtp_password: SecretStr = Field(SecretStr(""), alias="EMAIL_API_KEY")
    app_base_url: str = Field("http://localhost:5173", alias="APP_BASE_URL")


@dataclass
class Mail:
    to: str
    subject: str
    text: str
    attachments: list[tuple[str, bytes, str]] = field(default_factory=list)  # (filename, data, mime type)


SENT: list[Mail] = []  # memory backend


def mail_settings() -> MailSettings:
    return MailSettings()


async def send(mail: Mail) -> None:
    cfg = mail_settings()
    if cfg.backend == "memory":
        SENT.append(mail)
        return
    if cfg.backend == "console":
        # It writes invitation links to the log. Services also check this when they start (qq/process.py).
        if get_settings().is_production:
            raise RuntimeError("The console email backend can't be used in production")
        log.warning("EMAIL to=%s subject=%s\n%s", mail.to, mail.subject, mail.text)
        return
    await asyncio.to_thread(_smtp_send, cfg, mail)


async def try_send(mail: Mail) -> bool:
    """For email about something already saved: if it can't be sent, the caller says so instead of reporting that the
    whole request failed (which would get it repeated)."""
    try:
        await send(mail)
        return True
    except Exception as exc:
        log.error("An email couldn't be sent: %s", type(exc).__name__)
        return False


def _smtp_send(cfg: MailSettings, mail: Mail) -> None:
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = cfg.from_address, mail.to, mail.subject
    msg.set_content(mail.text)
    for filename, data, mime in mail.attachments:
        maintype, subtype = mime.split("/", 1)
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=filename)
    with smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=20) as smtp:
        smtp.starttls(context=ssl.create_default_context())  # checks the server's certificate
        if cfg.smtp_user:
            smtp.login(cfg.smtp_user, cfg.smtp_password.get_secret_value())
        smtp.send_message(msg)


def showroom_closed_mail(to: str, showroom: str, deletes_on: date, keeps_own_database: bool = False) -> Mail:
    on = f"{deletes_on:%d %B %Y}"
    if keeps_own_database:
        return Mail(to=to, subject=f"{showroom} is closed on QuickQuotation", text=(
            f"{showroom} has been closed on QuickQuotation, so you and your staff can no longer sign in to it.\n\n"
            "Your database is on your own server, so your records stay with you and we won't delete them. What we "
            f"keep (your staff list, stored quotation PDFs and logo) will be permanently deleted on {on}.\n\n"
            "After that date, change the two database passwords you gave us and remove our server from the "
            "database's allowed addresses.\n\n"
            "If this is a mistake, contact QuickQuotation before that date.\n\n"
            "QuickQuotation"))
    return Mail(to=to, subject=f"{showroom} is closed on QuickQuotation", text=(
        f"{showroom} has been closed on QuickQuotation, so you and your staff can no longer sign in to it.\n\n"
        f"Its data (customers, leads, quotations and files) will be permanently deleted on {on}. After that it can't be "
        "brought back.\n\n"
        "If this is a mistake, or you need a copy of your records, contact QuickQuotation before that date.\n\n"
        "QuickQuotation"))


def password_reset_mail(to: str, token: str) -> Mail:
    s = mail_settings()
    return Mail(to=to, subject="Reset your QuickQuotation password", text=(
        "Someone asked to reset the password for your QuickQuotation account.\n\n"
        f"Choose a new password here:\n{s.app_base_url}/reset-password?token={token}\n\n"
        f"The link works once and expires in {get_settings().password_reset_ttl_minutes} minutes. If it wasn't you, "
        "ignore this email: your password stays as it is."))


def password_changed_mail(to: str) -> Mail:
    return Mail(to=to, subject="Your QuickQuotation password was changed", text=(
        "The password for your QuickQuotation account was just changed, and you were signed out everywhere.\n\n"
        f"If it wasn't you, reset it straight away here:\n{mail_settings().app_base_url}/forgot-password\n\n"
        "Check too that nobody else can open your email."))


def invitation_mail(to: str, showroom: str, role: str, token: str) -> Mail:
    link = f"{mail_settings().app_base_url}/showroom/invite?token={token}"
    role_name = {"OWNER": "Owner", "HEAD_OF_SALES": "Head of Sales", "SALESPERSON": "Salesperson"}[role]
    hours = get_settings().invitation_ttl_hours
    return Mail(to=to, subject=f"You're invited to {showroom} on QuickQuotation", text=(
        f"You've been invited to join {showroom} on QuickQuotation as {role_name}.\n\n"
        f"Accept the invitation and set your password here:\n{link}\n\n"
        f"The link works once and expires in {hours} hours. If you weren't expecting this, ignore this email."))
