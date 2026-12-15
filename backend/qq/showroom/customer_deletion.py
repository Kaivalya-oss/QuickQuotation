"""Deleting a customer for good (Owner only).

Everything that says who they are goes: their details, notes and reasons people typed about them, messages'
addresses, notifications naming them, and their quotation PDFs. What stays is the showroom's own record without a name:
quotation numbers, vehicles, prices and dates, so past sales figures don't change. Open work for them is closed.

History tables can't be changed by the app; the database function erase_customer_history removes only the personal
parts. PDFs are deleted straight after the change is saved; the clean-up job finishes any that couldn't be.
"""
import logging
import uuid

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from qq.errors import AppError
from qq.security import now
from qq.showroom.crm_common import activity
from qq.showroom.deps import Ctx
from qq.showroom.ownership import OPEN_FOLLOW_UP, OPEN_LEAD, OPEN_RIDE
from qq.showroom.quotation_service import history_intact, record
from qq.showroom_db.catalogue import Customer
from qq.showroom_db.crm import FollowUp, Lead, Notification, TestRide
from qq.showroom_db.messaging import MessageStatusHistory, OutboundMessage
from qq.showroom_db.quotations import Quotation
from qq.storage import object_store, quotation_pdf_prefix

log = logging.getLogger("qq.customer_deletion")
DELETED_NAME = "Deleted customer"
OPEN_QUOTATION = ("DRAFT", "ISSUED", "SENT")
IN_FLIGHT = ("PROCESSING", "UNKNOWN_OUTCOME")
WAITING = ("PENDING", "RETRYABLE")


async def what_goes(ctx: Ctx, customer_id: uuid.UUID) -> dict:
    """For the confirmation: how much is attached to this customer."""
    async def count(model, *where) -> int:
        return (await ctx.db.execute(select(func.count()).select_from(model).where(*where))).scalar_one()

    leads = select(Lead.id).where(Lead.customer_id == customer_id)
    return {"quotations": await count(Quotation, Quotation.customer_id == customer_id),
            "open_quotations": await count(Quotation, Quotation.customer_id == customer_id,
                                           Quotation.status.in_(OPEN_QUOTATION)),
            "accepted_quotations": await count(Quotation, Quotation.customer_id == customer_id,
                                               Quotation.status == "ACCEPTED"),
            "open_leads": await count(Lead, Lead.customer_id == customer_id, Lead.status.in_(OPEN_LEAD)),
            "open_follow_ups": await count(FollowUp, FollowUp.lead_id.in_(leads), FollowUp.status.in_(OPEN_FOLLOW_UP)),
            "open_test_rides": await count(TestRide, TestRide.customer_id == customer_id,
                                           TestRide.status.in_(OPEN_RIDE))}


async def _locked(db: AsyncSession, model, *where) -> list:
    return list((await db.execute(select(model).where(*where).order_by(model.id).with_for_update()
                                  .execution_options(populate_existing=True))).scalars().all())


async def erase(ctx: Ctx, customer_id: uuid.UUID) -> set[tuple[str, str]]:
    """Erases the customer and commits. Returns the (channel, month) allowances that changed."""
    db, at = ctx.db, now()
    # Locks in the order the messaging worker and the send route take them, then again for anything added meanwhile.
    # Once the customer row is locked nothing new can be attached to it (see customers.get_visible).
    await _locked(db, OutboundMessage, OutboundMessage.customer_id == customer_id)
    await _locked(db, Quotation, Quotation.customer_id == customer_id)
    c = (await _locked(db, Customer, Customer.id == customer_id))[0]
    if c.erased_at is not None:
        return set()
    messages = await _locked(db, OutboundMessage, OutboundMessage.customer_id == c.id)
    quotes = await _locked(db, Quotation, Quotation.customer_id == c.id)
    if any(m.status in IN_FLIGHT for m in messages):
        raise AppError("MESSAGE_IN_PROGRESS", "A message to this customer is still being sent. Try again in about "
                                              "15 minutes.", 409)
    for q in quotes:
        if not await history_intact(db, q):
            log.error("Quotation %s already failed its integrity check when its customer was deleted", q.id)
            ctx.log("QUOTATION_HISTORY_DAMAGED", "quotation", q.id, "Found when its customer was deleted")

    c.name, c.phone, c.email, c.address, c.city, c.notes = DELETED_NAME, "", None, None, None, None
    c.whatsapp_consent, c.consent_at, c.consent_source, c.opted_out_at = False, None, None, None
    c.reminders_token, c.reminders_off_at, c.reminders_off_by = uuid.uuid4(), at, "STAFF"
    c.deleted_at, c.erased_at = c.deleted_at or at, at

    for q in quotes:
        q.notes = None
        if q.status in OPEN_QUOTATION:
            old, q.status = q.status, "CANCELLED"
            await db.flush()
            await record(ctx, q, "STATUS_CHANGE", changes=[{"field": "status", "old": old, "new": "CANCELLED"}])

    leads = await _locked(db, Lead, Lead.customer_id == c.id)
    lead_ids = [lead.id for lead in leads]
    follow_ups = await _locked(db, FollowUp, FollowUp.lead_id.in_(lead_ids))
    rides = await _locked(db, TestRide, TestRide.customer_id == c.id)
    because = {"because": "CUSTOMER_DELETED"}
    # A source people share ("Walk-in") is a category for reports; one used only here may name someone ("Ravi's brother").
    shared = set((await db.execute(select(Lead.source).where(Lead.customer_id != c.id, Lead.source.in_(
        [lead.source for lead in leads if lead.source])).distinct())).scalars())
    for lead in leads:
        lead.notes = lead.lost_reason = None
        lead.source = lead.source if lead.source in shared else None
        if lead.status in OPEN_LEAD:
            activity(ctx, subject_type="LEAD", subject_id=lead.id, lead_id=lead.id, action="LEAD_STATUS_CHANGED",
                     details={"from": lead.status, "to": "LOST", **because})
            lead.status, lead.closed_at, lead.lost_reason = "LOST", at, "Customer deleted"
            lead.version += 1
    for item, kind, open_states in [(f, "FOLLOW_UP", OPEN_FOLLOW_UP) for f in follow_ups] + [
            (t, "TEST_RIDE", OPEN_RIDE) for t in rides]:
        item.notes, item.outcome = None, "Deleted" if item.outcome is not None else None
        if kind == "FOLLOW_UP":
            item.next_action = item.closed_reason = None
        else:
            item.cancelled_reason = None
        if item.status in open_states:
            item.status = "CANCELLED"
            item.version += 1
            activity(ctx, subject_type=kind, subject_id=item.id, lead_id=item.lead_id, action=f"{kind}_CANCELLED",
                     details=because)

    touched = set()
    for m in messages:
        m.recipient, m.recipient_name, m.error_message = "deleted", DELETED_NAME, None
        m.parameters = {k: v for k, v in m.parameters.items() if k != "customer_name"}
        if m.status in WAITING:
            m.status, m.next_retry_at = "CANCELLED", None
            db.add(MessageStatusHistory(message_id=m.id, status="CANCELLED", detail="Customer deleted"))
            touched.add((m.channel, m.period_key))

    subjects = lead_ids + [f.id for f in follow_ups] + [t.id for t in rides]
    await db.execute(Notification.__table__.delete().where(Notification.subject_id.in_(subjects)))
    ctx.log("CUSTOMER_DELETED", "customer", c.id)
    await db.flush()
    await db.execute(text("SELECT erase_customer_history(:c)"), {"c": c.id})
    await db.commit()
    return touched


async def erase_files(db: AsyncSession, tenant_id: uuid.UUID, customer_id: uuid.UUID) -> None:
    """Deletes the stored PDFs of an erased customer's quotations, then notes that it's done. Safe to repeat."""
    store = object_store()
    for quotation_id in (await db.execute(select(Quotation.id).where(Quotation.customer_id == customer_id))).scalars():
        store.delete_prefix(quotation_pdf_prefix(tenant_id, quotation_id))
    await db.execute(update(Customer).where(Customer.id == customer_id, Customer.erased_at.is_not(None))
                     .values(files_erased_at=now()))
    await db.commit()


async def finish_files(db: AsyncSession, tenant_id: uuid.UUID) -> int:
    """For the clean-up job: erased customers whose PDFs couldn't be deleted at the time."""
    ids = (await db.execute(select(Customer.id).where(Customer.erased_at.is_not(None),
                                                      Customer.files_erased_at.is_(None)))).scalars().all()
    for customer_id in ids:
        await erase_files(db, tenant_id, customer_id)
    return len(ids)


async def require_customer(ctx: Ctx, quote: Quotation) -> None:
    """PDFs and price changes need the customer: refuse them once the customer is deleted."""
    c = await ctx.db.get(Customer, quote.customer_id)
    if c.erased_at is not None:
        raise AppError("CUSTOMER_DELETED", "This quotation's customer was deleted, and its PDFs with them. The "
                                           "figures are still here.", 410)
