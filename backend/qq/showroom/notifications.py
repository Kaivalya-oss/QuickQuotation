"""In-app notifications: the inbox routes, and the events that create notifications.

Each notification belongs to one membership in one showroom (it lives in that showroom's database). Creation is
idempotent: a (recipient, dedupe_key) pair is stored once. No email or WhatsApp is sent from here.
People aren't notified about their own actions.
"""
import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from qq.errors import not_found, ok
from qq.security import now
from qq.showroom.context import ALL_ROLES
from qq.showroom.deps import Ctx, business
from qq.showroom_db.catalogue import Customer
from qq.showroom_db.crm import FollowUp, Lead, Notification, TestRide

router = APIRouter(prefix="/notifications", tags=["notifications"])


async def push(db: AsyncSession, *, recipient: uuid.UUID, type_: str, title: str, dedupe_key: str,
               body: str | None = None, link: str | None = None, subject_type: str | None = None,
               subject_id: uuid.UUID | None = None) -> bool:
    """Stores a notification unless that recipient already has one with the same key. Returns True if new."""
    stmt = insert(Notification).values(recipient_membership_id=recipient, type=type_, title=title[:200], body=body,
                                       link=link, subject_type=subject_type, subject_id=subject_id,
                                       dedupe_key=dedupe_key[:200])
    result = await db.execute(stmt.on_conflict_do_nothing(constraint="uq_notifications_dedupe")
                              .returning(Notification.id))
    return result.first() is not None


def _when(dt) -> str:
    from datetime import timedelta

    return (dt + timedelta(hours=5, minutes=30)).strftime("%d %b %Y, %I:%M %p IST")


async def _customer_name(db: AsyncSession, customer_id) -> str:
    c = await db.get(Customer, customer_id)
    return c.name if c else "a customer"


async def follow_up_customer(db: AsyncSession, f: FollowUp) -> str:
    lead = await db.get(Lead, f.lead_id)
    return await _customer_name(db, lead.customer_id) if lead else "a customer"


# ---------- events from requests ----------

def _moved_text(moved: dict | None) -> str:
    if not moved or not (moved["follow_ups"] or moved["test_rides"]):
        return ""
    return f" Open follow-ups: {moved['follow_ups']}, open test rides: {moved['test_rides']}."


async def notify_lead_assigned(ctx: Ctx, lead: Lead, previous: uuid.UUID | None, moved: dict | None = None) -> None:
    to = lead.assigned_to_membership_id
    if to == previous:
        return
    name = await _customer_name(ctx.db, lead.customer_id)
    if to is not None and to != ctx.mid:
        await push(ctx.db, recipient=to, type_="LEAD_ASSIGNED", title="A lead was assigned to you",
                   body=f"{name}" + (f" ({lead.source})" if lead.source else "") + _moved_text(moved),
                   link=f"/leads/{lead.id}", subject_type="LEAD", subject_id=lead.id,
                   dedupe_key=f"lead-assigned:{lead.id}:v{lead.version}")
    if previous is not None and previous != ctx.mid:
        await push(ctx.db, recipient=previous, type_="LEAD_REASSIGNED", title="A lead was moved off your list",
                   body=f"{name}. Its open follow-ups and test rides went with it.", subject_type="LEAD",
                   subject_id=lead.id, dedupe_key=f"lead-reassigned-away:{lead.id}:v{lead.version}")


async def notify_follow_up_assigned(ctx: Ctx, f: FollowUp) -> None:
    if f.assigned_to_membership_id in (None, ctx.mid):
        return
    await push(ctx.db, recipient=f.assigned_to_membership_id, type_="FOLLOW_UP_ASSIGNED",
               title=f"Follow-up scheduled for you: {f.type.lower()}",
               body=f"{await follow_up_customer(ctx.db, f)}, {_when(f.scheduled_at)}",
               link=f"/follow-ups/{f.id}", subject_type="FOLLOW_UP", subject_id=f.id,
               dedupe_key=f"follow-up-assigned:{f.id}")


_RIDE_TITLES = {"SCHEDULED": "Test ride assigned to you", "ASSIGNED": "Test ride assigned to you", "CONFIRMED": "Test ride confirmed",
                "RESCHEDULED": "Test ride rescheduled", "COMPLETED": "Test ride completed",
                "CANCELLED": "Test ride cancelled"}


async def notify_test_ride(ctx: Ctx, t: TestRide, event: str) -> None:
    if t.assigned_to_membership_id in (None, ctx.mid):
        return
    name = await _customer_name(ctx.db, t.customer_id)
    await push(ctx.db, recipient=t.assigned_to_membership_id,
               type_="TEST_RIDE_ASSIGNED" if event in ("SCHEDULED", "ASSIGNED") else "TEST_RIDE_STATUS",
               title=_RIDE_TITLES[event], body=f"{name}, {_when(t.scheduled_at)}", link=f"/test-rides/{t.id}",
               subject_type="TEST_RIDE", subject_id=t.id, dedupe_key=f"test-ride:{t.id}:{event}:v{t.version}")


# ---------- inbox ----------

def note_dict(n: Notification) -> dict:
    return {"id": str(n.id), "type": n.type, "title": n.title, "body": n.body, "link": n.link,
            "read_at": n.read_at, "created_at": n.created_at}


@router.get("")
async def inbox(limit: int = Query(30, ge=1, le=100), unread_only: bool = False,
                ctx: Ctx = Depends(business(*ALL_ROLES))):
    query = select(Notification).where(Notification.recipient_membership_id == ctx.mid)
    if unread_only:
        query = query.where(Notification.read_at.is_(None))
    rows = (await ctx.db.execute(query.order_by(Notification.created_at.desc()).limit(limit))).scalars().all()
    unread = (await ctx.db.execute(select(func.count()).select_from(Notification).where(
        Notification.recipient_membership_id == ctx.mid, Notification.read_at.is_(None)))).scalar_one()
    return ok({"items": [note_dict(n) for n in rows], "unread": unread})


@router.post("/{notification_id}/read")
async def mark_read(notification_id: uuid.UUID, ctx: Ctx = Depends(business(*ALL_ROLES))):
    """Marking read is allowed even while the showroom is read-only: it only changes the caller's own inbox."""
    result = await ctx.db.execute(update(Notification).where(
        Notification.id == notification_id, Notification.recipient_membership_id == ctx.mid)
        .values(read_at=func.coalesce(Notification.read_at, now())).returning(Notification.id))
    if result.first() is None:
        raise not_found("Notification")
    await ctx.db.commit()
    return ok(None)


@router.post("/read-all")
async def mark_all_read(ctx: Ctx = Depends(business(*ALL_ROLES))):
    result = await ctx.db.execute(update(Notification).where(
        Notification.recipient_membership_id == ctx.mid, Notification.read_at.is_(None)).values(read_at=now()))
    await ctx.db.commit()
    return ok({"updated": result.rowcount})
