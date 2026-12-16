"""Forgotten passwords: a link by email, then a new password.

- Asking gives the same answer, after the same time, whether or not the address has an account: the work happens
  after the answer. Otherwise this would tell anyone who uses QuickQuotation.
- A link works once, for PASSWORD_RESET_TTL_MINUTES. At most MAX_LINKS are open per account. Asking again doesn't
  cancel earlier links, so a stranger who keeps asking can fill nobody's inbox and can't stop the owner resetting.
- A reset ends all the person's sessions, lifts a sign-in lock on the account and tells them by email.
"""
import asyncio
import logging
from datetime import timedelta

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from qq import mail
from qq.control import throttle
from qq.control.audit import audit
from qq.control.db import control_session, control_sessionmaker
from qq.control.models import PasswordReset, UserAccount, UserSession
from qq.errors import AppError, ok
from qq.passwords import check_new_password
from qq.security import hash_password, new_token, now, sha256
from qq.settings import get_settings

log = logging.getLogger("qq.password_reset")
router = APIRouter(prefix="/auth/password-reset", tags=["showroom-auth"])
MAX_LINKS = 3
RETRY_AFTER = (2.0, 10.0)  # seconds
_running: set[asyncio.Task] = set()  # asyncio itself keeps only weak references to tasks


class AskIn(BaseModel):
    email: EmailStr


class ResetIn(BaseModel):
    token: str = Field(min_length=10, max_length=200)
    password: str = Field(min_length=1, max_length=256)


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


async def _send(message: mail.Mail) -> bool:
    """Tries again after a short wait: the person has been told to expect an email, so a brief fault mustn't lose it."""
    for wait in RETRY_AFTER:
        if await mail.try_send(message):
            return True
        await asyncio.sleep(wait)
    return await mail.try_send(message)


async def _send_link(email: str, ip: str | None) -> None:
    async with control_sessionmaker()() as session:
        # Locked, so simultaneous requests are counted one at a time.
        user = (await session.execute(select(UserAccount).where(UserAccount.email == email)
                                      .with_for_update())).scalar_one_or_none()
        if user is None or user.status != "ACTIVE":
            return
        open_links = (await session.execute(select(func.count()).select_from(PasswordReset).where(
            PasswordReset.user_id == user.id, PasswordReset.expires_at > now()))).scalar_one()
        if open_links >= MAX_LINKS:
            return
        token = new_token("pr_")
        session.add(PasswordReset(token_hash=sha256(token), user_id=user.id, expires_at=now() + timedelta(
            minutes=get_settings().password_reset_ttl_minutes)))
        audit(session, actor_type="SYSTEM", action="PASSWORD_RESET_REQUESTED", target_type="user_account",
              target_id=user.id, ip=ip)
        await session.commit()
        if not await _send(mail.password_reset_mail(user.email, token)):
            # Nobody has this link, so it mustn't count towards the limit.
            await session.execute(delete(PasswordReset).where(PasswordReset.token_hash == sha256(token)))
            await session.commit()


async def _later(work) -> None:
    try:
        await work
    except Exception:
        log.exception("A password reset link couldn't be made")


async def finish_sending() -> None:
    """Waits for links being sent (tests)."""
    await asyncio.gather(*_running)


@router.post("", status_code=202)
async def ask(body: AskIn, request: Request, session: AsyncSession = Depends(control_session)):
    # Every request counts, whatever the address, so the limit gives nothing away either.
    keys = [f"ip:reset:{_ip(request) or '-'}"]
    await throttle.ensure_not_locked(session, keys)
    await throttle.record_failure(session, keys)
    task = asyncio.create_task(_later(_send_link(body.email.lower(), _ip(request))))
    _running.add(task)
    task.add_done_callback(_running.discard)
    return ok({"expires_in_minutes": get_settings().password_reset_ttl_minutes})


@router.post("/confirm")
async def confirm(body: ResetIn, request: Request, session: AsyncSession = Depends(control_session)):
    digest = sha256(body.token)
    user_id = (await session.execute(select(PasswordReset.user_id).where(
        PasswordReset.token_hash == digest))).scalar_one_or_none()
    # The account is locked first, as when asking; then the link is read again, so two uses at once can't both win.
    user = await session.get(UserAccount, user_id, with_for_update=True) if user_id else None
    link = (await session.execute(select(PasswordReset.expires_at).where(
        PasswordReset.token_hash == digest))).scalar_one_or_none() if user else None
    if link is None or link <= now() or user.status != "ACTIVE":
        raise AppError("RESET_LINK_INVALID", "This link has expired or was already used. Ask for a new one.", 400)
    await check_new_password(body.password)  # a refused password doesn't use up the link
    user.password_hash = hash_password(body.password)
    await session.execute(delete(PasswordReset).where(PasswordReset.user_id == user.id))
    await session.execute(update(UserSession).where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))
                          .values(revoked_at=now(), revoked_reason="PASSWORD_RESET"))
    audit(session, actor_type="USER", actor_id=user.id, action="PASSWORD_RESET", target_type="user_account",
          target_id=user.id, ip=_ip(request))
    await throttle.clear(session, [f"acct:{user.email.lower()}"])
    await session.commit()
    await mail.try_send(mail.password_changed_mail(user.email))
    return ok(None)
