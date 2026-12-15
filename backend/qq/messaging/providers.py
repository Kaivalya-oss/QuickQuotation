"""Message providers. Each send returns exactly one outcome:

    Sent(provider_id)      the provider accepted it
    Transient(code)        it certainly wasn't accepted; safe to retry later
    Permanent(code)        it certainly wasn't accepted and retrying won't help
    Unknown(code)          we can't tell (e.g. timed out after handing it over): NEVER retry blindly;
                           reconcile with lookup() instead (ARCHITECTURE §3.8)

Email: EMAIL_BACKEND = smtp (a transactional provider), console (dev only) or memory (tests).
WhatsApp: only the sandbox provider exists, and only outside production. The Meta Cloud API provider and the
showroom account connection (Embedded Signup) wait for Meta approvals (an external dependency).
"""
import asyncio
import logging
import smtplib
import socket
import uuid
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formataddr

from qq.mail import mail_settings
from qq.settings import get_settings

log = logging.getLogger("qq.messaging")


@dataclass(frozen=True)
class Sent:
    provider_id: str


@dataclass(frozen=True)
class Transient:
    code: str


@dataclass(frozen=True)
class Permanent:
    code: str


@dataclass(frozen=True)
class Unknown:
    code: str


@dataclass(frozen=True)
class Message:
    message_id: uuid.UUID  # our id; also sent as a header where the provider allows, for reconciliation
    to: str
    to_name: str
    subject: str
    text: str
    sender_name: str
    reply_to: str | None
    attachment: tuple[str, bytes, str] | None  # (filename, data, mime type)
    unsubscribe_url: str | None = None  # automatic messages only


class NotConfigured(Exception):
    pass


# ---------- email ----------

class SmtpEmailProvider:
    def __init__(self):
        self.cfg = mail_settings()

    async def send(self, msg: Message):
        return await asyncio.to_thread(self._send, msg)

    def _send(self, msg: Message):
        cfg = self.cfg
        email = EmailMessage()
        address = cfg.from_address.split("<")[-1].rstrip(">").strip()
        email["From"] = formataddr((msg.sender_name, address))
        email["To"] = formataddr((msg.to_name, msg.to))
        email["Subject"] = msg.subject
        email["Message-ID"] = f"<{msg.message_id}@quickquotation>"
        if msg.reply_to:
            email["Reply-To"] = msg.reply_to
        if msg.unsubscribe_url:
            email["List-Unsubscribe"] = f"<{msg.unsubscribe_url}>"
        email.set_content(msg.text)
        if msg.attachment:
            name, data, mime = msg.attachment
            maintype, subtype = mime.split("/", 1)
            email.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
        handed_over = False
        try:
            with smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=30) as smtp:
                smtp.starttls()
                if cfg.smtp_user:
                    smtp.login(cfg.smtp_user, cfg.smtp_password.get_secret_value())
                handed_over = True  # from here the server may have taken the message
                smtp.send_message(email)
        except smtplib.SMTPRecipientsRefused:
            return Permanent("RECIPIENT_REFUSED")
        except smtplib.SMTPAuthenticationError:
            return Transient("SMTP_AUTH_FAILED")
        except smtplib.SMTPResponseException as exc:
            return Permanent(f"SMTP_{exc.smtp_code}") if 500 <= exc.smtp_code < 600 else Transient(f"SMTP_{exc.smtp_code}")
        except (socket.timeout, TimeoutError, smtplib.SMTPServerDisconnected, OSError) as exc:
            return Unknown("SMTP_INTERRUPTED") if handed_over else Transient(f"SMTP_UNREACHABLE_{type(exc).__name__}")
        return Sent(f"smtp:{msg.message_id}")

    async def lookup(self, message_id: uuid.UUID):
        return None  # SMTP offers no way to ask whether a message was taken


class ConsoleEmailProvider:
    async def send(self, msg: Message):
        if get_settings().is_production:
            raise NotConfigured("The console email provider can't be used in production")
        log.warning("EMAIL to=%s subject=%s attachment=%s", msg.to, msg.subject,
                    msg.attachment[0] if msg.attachment else None)
        return Sent(f"console:{msg.message_id}")

    async def lookup(self, message_id):
        return None


@dataclass
class ScriptedProvider:
    """Tests and the sandbox: records what was sent; outcomes can be scripted (default: Sent)."""
    name: str
    sent: list[Message] = field(default_factory=list)
    script: list = field(default_factory=list)
    delivered: set = field(default_factory=set)  # ids lookup() reports as having gone through

    async def send(self, msg: Message):
        outcome = self.script.pop(0) if self.script else Sent(f"{self.name}:{msg.message_id}")
        if isinstance(outcome, (Sent, Unknown)):
            self.sent.append(msg)
        if isinstance(outcome, Sent):
            self.delivered.add(msg.message_id)
        return outcome

    async def lookup(self, message_id: uuid.UUID):
        """Sent(...) if the provider has it, Permanent('NOT_FOUND') if it certainly doesn't, None if unknown."""
        if message_id in self.delivered:
            return Sent(f"{self.name}:{message_id}")
        return Permanent("NOT_FOUND")

    def reset(self):
        self.sent.clear()
        self.script.clear()
        self.delivered.clear()


MEMORY_EMAIL = ScriptedProvider("memory-email")
SANDBOX_WHATSAPP = ScriptedProvider("sandbox-whatsapp")


def provider_for(channel: str):
    if channel == "EMAIL":
        backend = mail_settings().backend
        if backend == "memory":
            return MEMORY_EMAIL
        if backend == "console":
            return ConsoleEmailProvider()
        if backend == "smtp":
            return SmtpEmailProvider()
        raise NotConfigured(f"Unknown EMAIL_BACKEND {backend!r}")
    if get_settings().is_production:
        raise NotConfigured("WhatsApp sending needs the Meta Cloud API provider, which isn't available yet")
    return SANDBOX_WHATSAPP
