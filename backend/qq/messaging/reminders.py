"""Automatic reminders to customers by email (plan feature reminders.customer, Intermediate and up; off until a
manager switches them on): a quotation that is about to expire, and tomorrow's test ride.

Rules:
- Never between 9 PM and 9 AM IST, and never to a customer who stopped them (every email has a link for that).
- Once per quotation and expiry date, and once per test ride and time: changing the date allows one new reminder.
- Nothing about a quotation once the customer has a newer one, or their lead was booked or lost.
- They count towards the monthly email allowance but leave the last RESERVED share of it for quotations.
- Everything is checked again just before sending (jobs/messaging.py); a reminder no longer wanted is CANCELLED.
"""
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import exists, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from qq.mail import mail_settings
from qq.messaging import policy
from qq.messaging.policy import IST
from qq.security import now
from qq.showroom_db.branding import ShowroomBranding
from qq.showroom_db.catalogue import Brand, Customer, Variant, VehicleModel
from qq.showroom_db.crm import Lead, TestRide
from qq.showroom_db.messaging import CustomerReminderSettings, MessageStatusHistory, OutboundMessage
from qq.showroom_db.quotations import Quotation, QuotationOption

FEATURE = "reminders.customer"
KINDS = ("QUOTATION_EXPIRING", "TEST_RIDE")
RESERVED = 0.2
SETTLE = timedelta(hours=24)  # a quotation is never chased on the day it was issued
RIDE_AHEAD = (timedelta(hours=2), timedelta(hours=24))
RIDE_SETTLE = timedelta(hours=3)  # no reminder right after booking the ride


@dataclass
class Candidate:
    kind: str
    key: str
    customer: Customer
    parameters: dict
    quotation: Quotation | None = None
    ride: TestRide | None = None


def _day(d: date) -> str:
    return f"{d:%A}, {d.day} {d:%B %Y}"


def _time(at: datetime) -> str:
    local = at + IST
    return f"{local:%I:%M %p}".lstrip("0")


async def expiring(db: AsyncSession, at: datetime, days: int, only: uuid.UUID | None = None) -> list[Candidate]:
    """Open quotations valid for `days` more days at most, whose customer can be emailed and still needs telling."""
    today, newer = (at + IST).date(), aliased(Quotation)
    query = (select(Quotation, Customer, QuotationOption.vehicle_label)
             .join(Customer, Customer.id == Quotation.customer_id)
             .join(QuotationOption, (QuotationOption.quotation_id == Quotation.id) & (QuotationOption.position == 1))
             .where(Quotation.status.in_(("ISSUED", "SENT")),
                    Quotation.valid_until.between(today, today + timedelta(days=days)),
                    Quotation.issued_at <= at - SETTLE,
                    Customer.email.is_not(None), Customer.deleted_at.is_(None), Customer.reminders_off_at.is_(None),
                    ~exists().where(newer.customer_id == Quotation.customer_id,
                                    newer.status.in_(("ISSUED", "SENT", "ACCEPTED")),
                                    newer.created_at > Quotation.created_at),
                    ~exists().where(Lead.customer_id == Quotation.customer_id, Lead.status.in_(("BOOKED", "LOST")),
                                    Lead.closed_at > Quotation.created_at))
             .order_by(Quotation.valid_until, Quotation.created_at))
    if only:
        query = query.where(Quotation.id == only)
    return [Candidate("QUOTATION_EXPIRING", f"expiry:{q.id}:{q.valid_until.isoformat()}", c,
                      {"quotation_number": q.quotation_number, "vehicle": vehicle, "valid_until": _day(q.valid_until)},
                      quotation=q)
            for q, c, vehicle in (await db.execute(query)).tuples()]


async def rides(db: AsyncSession, at: datetime, only: uuid.UUID | None = None) -> list[Candidate]:
    query = (select(TestRide, Customer, Brand.name, VehicleModel.name, Variant.name)
             .join(Customer, Customer.id == TestRide.customer_id).join(Variant, Variant.id == TestRide.variant_id)
             .join(VehicleModel, VehicleModel.id == Variant.model_id).join(Brand, Brand.id == VehicleModel.brand_id)
             .where(TestRide.status.in_(("REQUESTED", "CONFIRMED")),
                    TestRide.scheduled_at.between(at + RIDE_AHEAD[0], at + RIDE_AHEAD[1]),
                    TestRide.created_at <= at - RIDE_SETTLE,
                    Customer.email.is_not(None), Customer.deleted_at.is_(None), Customer.reminders_off_at.is_(None))
             .order_by(TestRide.scheduled_at))
    if only:
        query = query.where(TestRide.id == only)
    return [Candidate("TEST_RIDE", f"ride:{t.id}:{int(t.scheduled_at.timestamp())}", c,
                      {"vehicle": " ".join(names), "day": _day((t.scheduled_at + IST).date()),
                       "time": _time(t.scheduled_at)}, ride=t)
            for t, c, *names in (await db.execute(query)).tuples()]


async def wanted(db: AsyncSession, at: datetime, message: OutboundMessage | None = None) -> list[Candidate]:
    """Everyone due a reminder now; with `message`, only what that message is about (to check it still applies)."""
    cfg = await db.get(CustomerReminderSettings, 1)
    if cfg is None:
        return []
    out = []
    if cfg.test_rides and (message is None or message.test_ride_id):
        out += await rides(db, at, message.test_ride_id if message else None)
    if cfg.quotations and (message is None or message.quotation_id):
        out += await expiring(db, at, cfg.quotation_days, message.quotation_id if message else None)
    return out


async def still_wanted(db: AsyncSession, m: OutboundMessage) -> bool:
    return any(c.key == m.idempotency_key and c.customer.email == m.recipient for c in await wanted(db, now(), m))


async def queue(control: AsyncSession, db: AsyncSession, tenant_id: uuid.UUID, limit: int) -> int:
    """Queues whatever is due. Commits both sessions."""
    at = now()
    if policy.in_quiet_hours(at):
        return 0
    due = await wanted(db, at)
    if not due:
        return 0
    done = set((await db.execute(select(OutboundMessage.idempotency_key).where(
        OutboundMessage.kind.in_(KINDS), OutboundMessage.idempotency_key.in_([c.key for c in due])))).scalars())
    due = [c for c in due if c.key not in done]
    if not due:
        return 0
    month = policy.period_key(at)
    usage = await policy.lock_usage(control, tenant_id, "EMAIL", month)
    used = await policy.counts(db, "EMAIL", month)
    queued = 0
    for c in due[:max(0, int(limit * (1 - RESERVED)) - used["reserved"] - used["consumed"])]:
        message_id = (await db.execute(insert(OutboundMessage).values(
            kind=c.kind, channel="EMAIL", quotation_id=c.quotation.id if c.quotation else None,
            quotation_version=c.quotation.version if c.quotation else None,
            test_ride_id=c.ride.id if c.ride else None, customer_id=c.customer.id, recipient=c.customer.email,
            recipient_name=c.customer.name, idempotency_key=c.key, template=f"{c.kind.lower()}_v1",
            parameters=c.parameters, period_key=month)
            .on_conflict_do_nothing(index_elements=["idempotency_key"], index_where=OutboundMessage.kind != "QUOTATION")
            .returning(OutboundMessage.id))).scalar_one_or_none()
        if message_id:
            db.add(MessageStatusHistory(message_id=message_id, status="PENDING", detail="Automatic reminder"))
            queued += 1
    await db.commit()
    policy.store_counts(usage, limit, await policy.counts(db, "EMAIL", month))
    await control.commit()
    return queued


def compose(kind: str, p: dict, customer_name: str, sender: str, branding: ShowroomBranding | None,
            stop_url: str) -> tuple[str, str]:
    """The email's subject and text."""
    phone, email = (branding.contact_phone, branding.contact_email) if branding else (None, None)
    ways = [w for w in ("reply to this email" if email else None, f"call us on {phone}" if phone else None) if w]
    contact = " or ".join(ways) if ways else "get in touch with us"
    if kind == "TEST_RIDE":
        subject = f"Your test ride with {sender}: {p['day']}, {p['time']}"
        body = (f"This is a reminder of your test ride of the {p['vehicle']} on {p['day']} at {p['time']}.\n\n"
                f"To change the time, {contact}.")
    else:
        subject = f"Your quotation {p['quotation_number']} is valid until {p['valid_until']}"
        body = (f"Your quotation {p['quotation_number']} for the {p['vehicle']} is valid until {p['valid_until']}.\n\n"
                f"If you'd like to go ahead or have a question, {contact}.")
    return subject, (f"Dear {customer_name},\n\n{body}\n\nRegards,\n{sender}\n\n"
                     f"Don't want reminders like this? Stop them here: {stop_url}")


def stop_url(tenant_id: uuid.UUID, customer: Customer) -> str:
    return f"{mail_settings().app_base_url}/stop-reminders/{tenant_id}/{customer.reminders_token}"


def not_in_quiet_hours(at: datetime):
    """For claiming messages: automatic ones wait until morning, people's own sends don't."""
    return or_(OutboundMessage.kind == "QUOTATION", not policy.in_quiet_hours(at))
