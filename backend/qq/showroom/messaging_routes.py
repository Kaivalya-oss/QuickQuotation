"""Sending quotations by email or WhatsApp. A send is queued (202) and delivered by the messaging worker.

- Idempotency-Key is required: the same key for the same quotation and channel returns the original message,
  never a second one (it doesn't guarantee exactly-once delivery by the provider; ARCHITECTURE §3.8).
- Who: the Owner for any quotation, everyone else for their own (as for editing).
- The quotation must be issued first; the stored PDF for its current version is attached.
- Plan: the channel must be included. Past the monthly allowance each message takes one credit (control/credits.py);
  with none left, sending stops.
- WhatsApp needs the customer's recorded consent and no opt-out. Quiet hours don't apply: a quotation a staff
  member chooses to send isn't an automated message.
"""
import uuid

from fastapi import APIRouter, Depends, Header, Response
from pydantic import BaseModel, EmailStr
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from qq.control.credits import bought
from qq.errors import conflict, ok
from qq.messaging.policy import (FEATURE_KEYS, LIMIT_KEYS, allowance_used, check_recipient, counts, credits_used,
                                 lock_usage, needs_credit, period_bounds, period_key, refresh_credits, store_counts)
from qq.messaging.providers import NotConfigured, provider_for
from qq.showroom.context import ALL_ROLES
from qq.showroom.deps import Ctx, business
from qq.showroom.quotation_service import options_of, require_intact, stored_document
from qq.showroom.quotations import _can_edit, _get
from qq.showroom_db.catalogue import Customer
from qq.showroom_db.messaging import CHANNELS, MessageStatusHistory, OutboundMessage

router = APIRouter(tags=["messaging"])
usage_router = APIRouter(prefix="/messaging", tags=["messaging"])
SENDABLE = ("ISSUED", "SENT", "ACCEPTED")


class SendIn(BaseModel):
    email: EmailStr | None = None  # email only: send to this address instead of the customer's


def message_dict(m: OutboundMessage, history: list[MessageStatusHistory] | None = None) -> dict:
    data = {"id": str(m.id), "kind": m.kind, "channel": m.channel, "status": m.status, "recipient": m.recipient,
            "quotation_id": str(m.quotation_id), "quotation_version": m.quotation_version,
            "document_id": str(m.document_id) if m.document_id else None, "attempts": m.attempts,
            "error_code": m.error_code, "dispatched_at": m.dispatched_at, "sent_by": str(m.sent_by_membership_id) if m.sent_by_membership_id else None,
            "created_at": m.created_at}
    if history is not None:
        data["history"] = [{"status": h.status, "detail": h.detail, "at": h.created_at} for h in history]
    return data


async def _existing(ctx: Ctx, quotation_id, channel: str, key: str) -> OutboundMessage | None:
    return (await ctx.db.execute(select(OutboundMessage).where(
        OutboundMessage.quotation_id == quotation_id, OutboundMessage.channel == channel,
        OutboundMessage.idempotency_key == key))).scalar_one_or_none()


async def _send(ctx: Ctx, quotation_id: uuid.UUID, channel: str, key: str, override_email: str | None,
                response: Response) -> dict:
    quote = await _get(ctx, quotation_id, lock=True)
    _can_edit(ctx, quote)
    replay = await _existing(ctx, quote.id, channel, key)
    if replay is not None:
        response.status_code = 200
        return ok(message_dict(replay))
    ctx.needs(FEATURE_KEYS[channel])
    try:
        provider_for(channel)
    except NotConfigured:  # say so now, rather than queue a message that can only fail
        raise conflict("Sending on WhatsApp isn't available yet. Please send it by email.", "CHANNEL_NOT_AVAILABLE")
    if quote.status not in SENDABLE:
        raise conflict("Issue the quotation before sending it.", "QUOTATION_NOT_ISSUED", {"status": quote.status})
    await require_intact(ctx.db, quote)
    customer = await ctx.db.get(Customer, quote.customer_id)
    if customer is None or customer.deleted_at is not None:
        raise conflict("This quotation's customer has been deleted.")
    recipient = override_email if (channel == "EMAIL" and override_email) else check_recipient(channel, customer)

    limit, month = ctx.plan.limit(LIMIT_KEYS[channel]), period_key()
    usage = await lock_usage(ctx.control, ctx.caller.tenant_id, channel, month)  # serialises sends this month
    on_credit = await needs_credit(ctx.control, ctx.db, ctx.caller.tenant_id, channel, limit,
                                   await counts(ctx.db, channel, month))

    source = "EMAIL_DISPATCH" if channel == "EMAIL" else "WHATSAPP_DISPATCH"
    doc = await stored_document(ctx, quote, source)
    main = (await options_of(ctx, quote.id))[0][0]
    comparison = len(await options_of(ctx, quote.id)) > 1
    template = "quotation_email_v1" if channel == "EMAIL" else (
        "vehicle_quotation_comparison_v1" if comparison else "vehicle_quotation_single_v1")
    message = OutboundMessage(
        channel=channel, quotation_id=quote.id, document_id=doc.id, quotation_version=quote.version,
        customer_id=customer.id, sent_by_membership_id=ctx.mid, recipient=recipient, recipient_name=customer.name,
        idempotency_key=key, template=template, period_key=month, uses_credit=on_credit,
        parameters={"customer_name": customer.name, "quotation_number": quote.quotation_number,
                    "vehicle_name": main.vehicle_label, "on_road_price": f"{main.final_price:.2f}",
                    "valid_until": quote.valid_until.isoformat() if quote.valid_until else None,
                    "comparison": comparison})
    ctx.db.add(message)
    try:
        await ctx.db.flush()
    except IntegrityError:  # the same key was used concurrently: return the one that won
        await ctx.db.rollback()
        await ctx.control.rollback()
        response.status_code = 200
        return ok(message_dict(await _existing(ctx, quotation_id, channel, key)))
    ctx.db.add(MessageStatusHistory(message_id=message.id, status="PENDING", detail="Queued"))
    ctx.log("MESSAGE_QUEUED", "outbound_message", message.id, details={"channel": channel})
    await ctx.db.commit()
    store_counts(usage, limit, await counts(ctx.db, channel, month))
    if on_credit:
        await refresh_credits(ctx.control, ctx.db, ctx.caller.tenant_id)
    await ctx.control.commit()
    return ok(message_dict(message))


@router.post("/quotations/{quotation_id}/send-email", status_code=202)
async def send_email(quotation_id: uuid.UUID, response: Response, body: SendIn | None = None,
                     idempotency_key: str = Header(alias="Idempotency-Key", min_length=8, max_length=64),
                     ctx: Ctx = Depends(business(*ALL_ROLES, write=True))):
    return await _send(ctx, quotation_id, "EMAIL", idempotency_key, body.email if body else None, response)


@router.post("/quotations/{quotation_id}/send-whatsapp", status_code=202)
async def send_whatsapp(quotation_id: uuid.UUID, response: Response,
                        idempotency_key: str = Header(alias="Idempotency-Key", min_length=8, max_length=64),
                        ctx: Ctx = Depends(business(*ALL_ROLES, write=True))):
    return await _send(ctx, quotation_id, "WHATSAPP", idempotency_key, None, response)


@router.get("/quotations/{quotation_id}/messages")
async def messages(quotation_id: uuid.UUID, ctx: Ctx = Depends(business(*ALL_ROLES))):
    quote = await _get(ctx, quotation_id)
    rows = (await ctx.db.execute(select(OutboundMessage).where(OutboundMessage.quotation_id == quote.id)
                                 .order_by(OutboundMessage.created_at))).scalars().all()
    out = []
    for m in rows:
        history = (await ctx.db.execute(select(MessageStatusHistory).where(MessageStatusHistory.message_id == m.id)
                                        .order_by(MessageStatusHistory.created_at))).scalars().all()
        out.append(message_dict(m, list(history)))
    return ok(out)


@usage_router.get("/usage")
async def usage(ctx: Ctx = Depends(business(*ALL_ROLES))):
    """This month's allowance per channel. Everyone can see it, so nobody is surprised by the hard stop."""
    return ok({**await month_usage(ctx), "credits_left": await credits_left(ctx)})


async def credits_left(ctx: Ctx) -> int:
    return max(0, await bought(ctx.control, ctx.caller.tenant_id) - await credits_used(ctx.db))


async def month_usage(ctx: Ctx) -> dict:
    month = period_key()
    _, resets = period_bounds(month)
    out = {}
    for channel in CHANNELS:
        limit = ctx.plan.limit(LIMIT_KEYS[channel]) if ctx.plan.allows(FEATURE_KEYS[channel]) else 0
        c = await counts(ctx.db, channel, month)
        out[channel.lower()] = {"included": ctx.plan.allows(FEATURE_KEYS[channel]), "period": month, "limit": limit,
                                "consumed": c["consumed"], "reserved": c["reserved"],
                                "on_credit": c["credit"],
                                "remaining": max(0, limit - allowance_used(c)), "resets_at": resets}
    return out
