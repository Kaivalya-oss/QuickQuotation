"""Messaging worker: delivers queued email and WhatsApp messages (ARCHITECTURE §3.8, §7).

    python -m qq.jobs.messaging            # loop
    python -m qq.jobs.messaging --once     # one pass (tests, cron)

Per showroom, one at a time, each in its own database session:
1. Messages whose lease ran out while PROCESSING (a worker died mid-send) become UNKNOWN_OUTCOME: the provider may
   already have them, so they're never just resent.
2. UNKNOWN_OUTCOME messages are reconciled: the provider is asked; if it has the message it's COMPLETED; if it
   certainly doesn't (after RECONCILE_AFTER) it's retried; if the provider can't be asked, it's dead-lettered
   as UNVERIFIED and the sender is told to check with the customer before resending.
3. Up to BATCH due messages are claimed with FOR UPDATE SKIP LOCKED and a lease, then sent.
   Sent -> COMPLETED (an ISSUED quotation becomes SENT; the dispatch is recorded in its audit history);
   Transient -> RETRYABLE with exponential backoff, DEAD_LETTER after max_attempts; Permanent -> DEAD_LETTER;
   Unknown -> UNKNOWN_OUTCOME.
Automatic reminders to customers (kind <> QUOTATION) are only sent outside quiet hours, and are CANCELLED if they
no longer apply by then. They never touch the quotation itself.
The allowance cache in the control plane is refreshed from the showroom's records afterwards.
"""
import argparse
import asyncio
import logging
import random
import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import or_, select

from qq.control.db import control_sessionmaker
from qq.control.models import Tenant, TenantDatabase
from qq.errors import DatabaseUnavailable
from qq.messaging.policy import refresh_cache, refresh_credits
from qq.messaging.reminders import compose, not_in_quiet_hours, still_wanted, stop_url
from qq.messaging.providers import Message, NotConfigured, Permanent, Sent, Transient, Unknown, provider_for
from qq.security import now
from qq.showroom.notifications import push
from qq.showroom.quotation_service import read_document, record, snapshot
from qq.showroom.tenant_db import session_for
from qq.showroom_db.branding import ShowroomBranding
from qq.showroom_db.catalogue import Customer
from qq.showroom_db.messaging import MessageStatusHistory, OutboundMessage
from qq.showroom_db.quotations import Quotation, QuotationDocument

log = logging.getLogger("qq.jobs.messaging")
LEASE = timedelta(seconds=60)
RECONCILE_AFTER = timedelta(minutes=10)
BACKOFF = 30  # seconds; doubled per attempt, with jitter
BATCH = 10


@dataclass
class WorkerCtx:
    """Just enough of a request context for the quotation audit helpers."""
    db: object
    mid: uuid.UUID
    role: str = "SYSTEM_WORKER"


@dataclass
class PassResult:
    showrooms: int = 0
    sent: int = 0
    retried: int = 0
    dead: int = 0
    unknown: int = 0
    reconciled: int = 0
    failed_showrooms: int = 0


def _history(db, m: OutboundMessage, status: str, detail: str | None = None) -> None:
    db.add(MessageStatusHistory(message_id=m.id, status=status, detail=detail))


async def _complete(db, m: OutboundMessage, provider_id: str) -> None:
    m.status, m.provider_message_id, m.dispatched_at = "COMPLETED", provider_id, now()
    m.lease_token = m.leased_until = m.next_retry_at = m.unknown_since = None
    m.error_code = m.error_message = None
    _history(db, m, "COMPLETED", provider_id)
    if m.kind != "QUOTATION":
        return
    quote = await db.get(Quotation, m.quotation_id, with_for_update=True)
    ctx = WorkerCtx(db=db, mid=m.sent_by_membership_id)
    changes = None
    if quote.status == "ISSUED":
        quote.status, quote.sent_at = "SENT", now()
        changes = [{"field": "status", "old": "ISSUED", "new": "SENT"}]
    await record(ctx, quote, "DISPATCH_RECORDED", source="BACKGROUND_WORKER", changes=changes, extra={"dispatch": {
        "message_id": str(m.id), "channel": m.channel, "document_id": str(m.document_id) if m.document_id else None,
        "quotation_version": m.quotation_version, "provider_message_id": provider_id}})
    await snapshot(ctx, quote, "DISPATCH")


async def _dead(db, m: OutboundMessage, code: str, detail: str) -> None:
    m.status, m.error_code, m.error_message = "DEAD_LETTER", code, detail
    m.lease_token = m.leased_until = m.next_retry_at = None
    _history(db, m, "DEAD_LETTER", f"{code}: {detail}")
    if m.sent_by_membership_id is None:  # an automatic reminder: nobody is waiting for it
        return
    await push(db, recipient=m.sent_by_membership_id, type_="MESSAGE_FAILED",
               title=f"A {m.channel.lower()} message wasn't sent", body=detail,
               link=f"/quotations/{m.quotation_id}", subject_type=None, subject_id=None,
               dedupe_key=f"message-failed:{m.id}")


def _retry_or_dead_delay(m: OutboundMessage) -> timedelta:
    return timedelta(seconds=BACKOFF * 2 ** max(m.attempts - 1, 0) * random.uniform(0.8, 1.2))


async def _apply(db, m: OutboundMessage, outcome, result: PassResult) -> None:
    if isinstance(outcome, Sent):
        await _complete(db, m, outcome.provider_id)
        result.sent += 1
    elif isinstance(outcome, Unknown):
        m.status, m.unknown_since, m.error_code = "UNKNOWN_OUTCOME", now(), outcome.code
        m.lease_token = m.leased_until = None
        _history(db, m, "UNKNOWN_OUTCOME", outcome.code)
        result.unknown += 1
    elif isinstance(outcome, Transient) and m.attempts < m.max_attempts:
        m.status, m.error_code, m.next_retry_at = "RETRYABLE", outcome.code, now() + _retry_or_dead_delay(m)
        m.lease_token = m.leased_until = None
        _history(db, m, "RETRYABLE", outcome.code)
        result.retried += 1
    else:
        detail = ("Gave up after repeated temporary failures." if isinstance(outcome, Transient)
                  else "The provider refused it.")
        await _dead(db, m, outcome.code, detail)
        result.dead += 1


async def _build(db, m: OutboundMessage, tenant_id: uuid.UUID, tenant_name: str) -> Message:
    branding = await db.get(ShowroomBranding, 1)
    sender = (branding.display_name if branding and branding.display_name else None) or tenant_name
    reply_to = branding.contact_email if branding else None
    if m.kind != "QUOTATION":
        link = stop_url(tenant_id, await db.get(Customer, m.customer_id))
        subject, text = compose(m.kind, m.parameters, m.recipient_name, sender, branding, link)
        return Message(message_id=m.id, to=m.recipient, to_name=m.recipient_name, subject=subject, text=text,
                       sender_name=sender, reply_to=reply_to, attachment=None, unsubscribe_url=link)
    doc = await db.get(QuotationDocument, m.document_id) if m.document_id else None
    if doc is None:
        raise ValueError("DOCUMENT_MISSING")
    pdf = read_document(doc, tenant_id)  # raises if the stored PDF fails its integrity check
    p = m.parameters
    text = (f"Dear {p['customer_name']},\n\nPlease find attached quotation {p['quotation_number']} for "
            f"{p['vehicle_name']}" + (" and the vehicle you compared it with" if p.get("comparison") else "") +
            f". Final price: Rs {p['on_road_price']}."
            + (f" Valid until {p['valid_until']}." if p.get("valid_until") else "")
            + f"\n\nRegards,\n{sender}")
    return Message(message_id=m.id, to=m.recipient, to_name=m.recipient_name,
                   subject=f"Quotation {p['quotation_number']} from {sender}", text=text, sender_name=sender,
                   reply_to=reply_to,
                   attachment=(f"{p['quotation_number']}.pdf", pdf, "application/pdf"))


async def process_showroom(tenant_id: uuid.UUID, tenant_name: str, result: PassResult) -> set[tuple[str, str]]:
    touched: set[tuple[str, str]] = set()
    current = now()
    async with await session_for(tenant_id) as db:
        # 1. Lapsed leases: the send may have happened.
        for m in (await db.execute(select(OutboundMessage).where(
                OutboundMessage.status == "PROCESSING", OutboundMessage.leased_until < current)
                .with_for_update(skip_locked=True))).scalars().all():
            m.status, m.unknown_since, m.error_code, m.lease_token, m.leased_until = (
                "UNKNOWN_OUTCOME", current, "LEASE_EXPIRED", None, None)
            _history(db, m, "UNKNOWN_OUTCOME", "Worker stopped mid-send")
            touched.add((m.channel, m.period_key))
            result.unknown += 1
        await db.commit()

        # 2. Reconcile unknown outcomes.
        for m in (await db.execute(select(OutboundMessage).where(OutboundMessage.status == "UNKNOWN_OUTCOME")
                                   .with_for_update(skip_locked=True))).scalars().all():
            touched.add((m.channel, m.period_key))
            try:
                found = await provider_for(m.channel).lookup(m.id)
            except NotConfigured:
                found = None
            waited = current - (m.unknown_since or current) >= RECONCILE_AFTER
            if isinstance(found, Sent):
                await _complete(db, m, found.provider_id)
                result.reconciled += 1
            elif waited and isinstance(found, Permanent):
                if m.attempts < m.max_attempts:
                    m.status, m.next_retry_at, m.unknown_since = "RETRYABLE", current, None
                    _history(db, m, "RETRYABLE", "Provider confirmed it never received the message")
                else:
                    await _dead(db, m, "NOT_DELIVERED", "The provider never received it.")
                result.reconciled += 1
            elif waited and found is None:
                await _dead(db, m, "UNVERIFIED_OUTCOME", "It may or may not have reached the customer. Check with "
                                                         "them before sending again.")
                result.reconciled += 1
        await db.commit()

        # 3. Claim and send.
        due = or_(OutboundMessage.next_retry_at.is_(None), OutboundMessage.next_retry_at <= current)
        claimed = (await db.execute(select(OutboundMessage).where(
            OutboundMessage.status.in_(("PENDING", "RETRYABLE")), due, not_in_quiet_hours(current))
            .order_by(OutboundMessage.created_at).limit(BATCH).with_for_update(skip_locked=True))).scalars().all()
        token = uuid.uuid4()
        for m in claimed:
            m.status, m.lease_token, m.leased_until = "PROCESSING", token, current + LEASE
            m.attempts += 1
            _history(db, m, "PROCESSING", f"Attempt {m.attempts}")
        await db.commit()
        for m in claimed:
            touched.add((m.channel, m.period_key))
            try:
                if m.kind != "QUOTATION" and not await still_wanted(db, m):
                    m.status, m.lease_token, m.leased_until = "CANCELLED", None, None
                    _history(db, m, "CANCELLED", "No longer needed")
                    await db.commit()
                    continue
                provider = provider_for(m.channel)
                message = await _build(db, m, tenant_id, tenant_name)
                outcome = await provider.send(message)
            except NotConfigured as exc:
                outcome = Transient("PROVIDER_NOT_CONFIGURED")
                log.error("%s", exc)
            except Exception as exc:  # building the message failed: nothing was handed to the provider
                log.exception("Couldn't prepare message %s", m.id)
                outcome = Permanent(f"PREPARE_FAILED_{type(exc).__name__}"[:60])
            fresh = await db.get(OutboundMessage, m.id, with_for_update=True)
            if fresh.status != "PROCESSING" or fresh.lease_token != token:
                log.warning("Lost the lease on message %s; leaving it to reconciliation", m.id)
                await db.rollback()
                continue
            await _apply(db, fresh, outcome, result)
            await db.commit()
    return touched


async def _refresh(tenant_id: uuid.UUID, touched: set[tuple[str, str]]) -> None:
    if not touched:
        return
    async with control_sessionmaker()() as control, await session_for(tenant_id) as db:
        for channel, month in touched:
            await refresh_cache(control, db, tenant_id, channel, month)
        await refresh_credits(control, db, tenant_id)
        await control.commit()


async def run_once() -> PassResult:
    result = PassResult()
    async with control_sessionmaker()() as control:
        tenants = (await control.execute(select(Tenant.id, Tenant.name).join(
            TenantDatabase, TenantDatabase.tenant_id == Tenant.id).where(
            Tenant.status == "ACTIVE", TenantDatabase.state == "READY"))).tuples().all()
    for tenant_id, name in tenants:
        result.showrooms += 1
        try:
            await _refresh(tenant_id, await process_showroom(tenant_id, name, result))
        except DatabaseUnavailable:  # the customer's own database is out of reach: its messages wait there
            result.failed_showrooms += 1
        except Exception:
            result.failed_showrooms += 1
            log.exception("Messaging pass failed for showroom %s", tenant_id)
    return result


async def run_forever(interval: float = 1.0) -> None:
    while True:
        await run_once()
        await asyncio.sleep(interval)


if __name__ == "__main__":
    from qq.process import start_worker

    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    once = parser.parse_args().once

    async def main() -> None:
        await start_worker("jobs")
        await (run_once() if once else run_forever())

    asyncio.run(main())
