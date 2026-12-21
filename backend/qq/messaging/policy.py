"""Sending rules: allowance periods, the monthly hard stop, credits beyond it, consent, opt-out and quiet hours.

Usage is counted from the showroom's own outbound_messages (the source of truth): everything sent or in flight in
the IST month counts; messages that ended in DEAD_LETTER don't. Sends are serialised per showroom, channel and month
by locking that month's row in the control plane, so concurrent sends can't pass the allowance. Worker updates only
ever lower the count (a message failing), so a check that reads slightly stale numbers can only be stricter.
"""
import uuid
from datetime import datetime, time, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from qq.control.credits import bought, lock_credits
from qq.control.models import TenantMessageUsage
from qq.errors import AppError, forbidden
from qq.security import now
from qq.showroom_db.messaging import IN_FLIGHT, OutboundMessage

IST = timedelta(hours=5, minutes=30)
LIMIT_KEYS = {"EMAIL": "comm.email_monthly_messages", "WHATSAPP": "comm.whatsapp_monthly_messages"}
FEATURE_KEYS = {"EMAIL": "comm.email", "WHATSAPP": "comm.whatsapp"}
# CONFIRMED (SECURITY §4): no automated non-critical messages between 9 PM and 9 AM IST.
QUIET_START, QUIET_END = time(21, 0), time(9, 0)


def period_key(at: datetime | None = None) -> str:
    return ((at or now()) + IST).strftime("%Y-%m")


def period_bounds(key: str) -> tuple[datetime, datetime]:
    year, month = map(int, key.split("-"))
    start = datetime(year, month, 1, tzinfo=timezone.utc) - IST
    nxt = datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=timezone.utc) - IST
    return start, nxt


def in_quiet_hours(at: datetime | None = None) -> bool:
    """For automated messages only. A quotation a staff member chooses to send isn't automated."""
    local = ((at or now()) + IST).time()
    return local >= QUIET_START or local < QUIET_END


async def counts(db: AsyncSession, channel: str, key: str) -> dict:
    rows = dict((await db.execute(select(OutboundMessage.status, func.count()).where(
        OutboundMessage.channel == channel, OutboundMessage.period_key == key)
        .group_by(OutboundMessage.status))).tuples().all())
    return {"reserved": sum(rows.get(s, 0) for s in IN_FLIGHT), "consumed": rows.get("COMPLETED", 0),
            "failed": rows.get("DEAD_LETTER", 0), "credit": await credits_used(db, channel, key)}


async def credits_used(db: AsyncSession, channel: str | None = None, key: str | None = None) -> int:
    """Messages sent or on their way that a credit paid for: ever, or on one channel in one month."""
    query = select(func.count()).where(OutboundMessage.uses_credit,
                                       OutboundMessage.status.in_((*IN_FLIGHT, "COMPLETED")))
    if channel:
        query = query.where(OutboundMessage.channel == channel, OutboundMessage.period_key == key)
    return (await db.execute(query)).scalar_one()


async def lock_usage(control: AsyncSession, tenant_id: uuid.UUID, channel: str, key: str) -> TenantMessageUsage:
    await control.execute(insert(TenantMessageUsage).values(tenant_id=tenant_id, channel=channel, period_key=key)
                          .on_conflict_do_nothing(constraint="uq_tenant_message_usage"))
    return (await control.execute(select(TenantMessageUsage).where(
        TenantMessageUsage.tenant_id == tenant_id, TenantMessageUsage.channel == channel,
        TenantMessageUsage.period_key == key).with_for_update())).scalar_one()


def store_counts(row: TenantMessageUsage, limit: int, c: dict) -> None:
    row.messages_limit, row.messages_reserved = limit, c["reserved"]
    row.messages_consumed, row.messages_failed = c["consumed"], c["failed"]
    row.messages_on_credit = c["credit"]


def allowance_used(c: dict) -> int:
    return c["reserved"] + c["consumed"] - c["credit"]


async def needs_credit(control: AsyncSession, db: AsyncSession, tenant_id: uuid.UUID, channel: str, limit: int,
                       c: dict) -> bool:
    """Whether the next message takes a credit (True) or the allowance (False). Refused if both are used up. Call with
    the month's usage row locked; the credits then stay locked until the control session ends."""
    used = allowance_used(c)
    if used < limit:
        return False
    await lock_credits(control, tenant_id)
    if await bought(control, tenant_id) > await credits_used(db):
        return True
    name = "WhatsApp" if channel == "WHATSAPP" else "email"
    raise forbidden(f"This month's {name} allowance ({limit}) has been used and there are no message credits left. "
                    "The Owner or Head of Sales can buy more. The allowance resets on the 1st.",
                    f"{channel}_MONTHLY_QUOTA_EXHAUSTED", {"limit": limit, "used": used})


async def refresh_credits(control: AsyncSession, db: AsyncSession, tenant_id: uuid.UUID) -> None:
    """Copies the number of credits used to the control plane. After any lock_usage in the same session."""
    row = await lock_credits(control, tenant_id)
    row.credits_used, row.updated_at = await credits_used(db), now()


def check_recipient(channel: str, customer) -> str:
    if channel == "EMAIL":
        if not customer.email:
            raise AppError("NO_EMAIL_ADDRESS", "This customer has no email address.", 422)
        return customer.email
    if customer.opted_out_at is not None:
        raise forbidden("This customer has opted out of WhatsApp messages.", "CUSTOMER_OPTED_OUT")
    if not customer.whatsapp_consent:
        raise forbidden("This customer hasn't agreed to receive WhatsApp messages.", "NO_WHATSAPP_CONSENT")
    return customer.phone


async def refresh_cache(control: AsyncSession, db: AsyncSession, tenant_id: uuid.UUID, channel: str, key: str,
                        limit: int | None = None) -> None:
    """Recomputes the control-plane cache from the showroom's records (after worker changes)."""
    row = await lock_usage(control, tenant_id, channel, key)
    store_counts(row, row.messages_limit if limit is None else limit, await counts(db, channel, key))
