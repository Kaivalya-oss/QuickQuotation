"""Test rides: schedule for a customer and vehicle (optionally from a lead), confirm, reschedule, complete with an
outcome, or cancel. Every change is appended to crm_activity.

Not implemented on purpose (unspecified; need product-owner decisions): required customer documents (licence),
deposits, liability terms, reserving a specific inventory unit, overlap rules for the same vehicle, and whether a
test ride should move its lead's status. Visibility and change rights follow follow-ups: managers see and change
all; a Salesperson sees rides assigned to them or on leads assigned to them, and changes only their own.
"""
import uuid
from datetime import datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, Header, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import or_, select

from qq.types import Day, Moment, Text
from qq.errors import AppError, conflict, not_found, ok
from qq.security import now
from qq.showroom.context import ALL_ROLES, MANAGERS
from qq.showroom.crm_common import activity, add_customers, check_version, get_lead, may_work_on, touch
from qq.showroom.customers import get_visible
from qq.showroom.deps import Ctx, Paging, business
from qq.showroom.leads import FINAL as LEAD_FINAL
from qq.showroom.leads import activity_dict
from qq.showroom_db.catalogue import Variant
from qq.showroom_db.crm import CrmActivity, Lead, TestRide

router = APIRouter(prefix="/test-rides", tags=["test-rides"])

# Approved 2026-11-30: a ride can be completed without being confirmed first (e.g. walk-ins); confirming is
# optional. Finished rides are final.
TRANSITIONS = {"REQUESTED": {"CONFIRMED", "COMPLETED", "CANCELLED"}, "CONFIRMED": {"COMPLETED", "CANCELLED"},
               "COMPLETED": set(), "CANCELLED": set()}
IST = timedelta(hours=5, minutes=30)


class RideIn(BaseModel):
    customer_id: uuid.UUID
    variant_id: uuid.UUID
    scheduled_at: Moment
    lead_id: uuid.UUID | None = None
    assigned_to: uuid.UUID | None = None
    notes: str | None = Field(None, max_length=2000)


class NotesIn(BaseModel):
    notes: str | None = Field(None, max_length=2000)


class CompleteIn(BaseModel):
    outcome: Text(2000)
    notes: str | None = Field(None, max_length=2000)


class CancelIn(BaseModel):
    reason: str | None = Field(None, max_length=1000)


class AssignIn(BaseModel):
    assigned_to: uuid.UUID


class RescheduleIn(BaseModel):
    scheduled_at: Moment
    reason: str | None = Field(None, max_length=1000)


async def _out(ctx: Ctx, t, response: Response | None = None) -> dict:
    return (await add_customers(ctx.db, [ride_dict(t, response)]))[0]


def ride_dict(t: TestRide, response: Response | None = None) -> dict:
    if response is not None:
        response.headers["ETag"] = f'"{t.version}"'
    return {"id": str(t.id), "customer_id": str(t.customer_id), "lead_id": str(t.lead_id) if t.lead_id else None,
            "variant_id": str(t.variant_id), "assigned_to": str(t.assigned_to_membership_id) if t.assigned_to_membership_id else None, "status": t.status,
            "version": t.version, "scheduled_at": t.scheduled_at, "notes": t.notes, "outcome": t.outcome,
            "completed_at": t.completed_at, "cancelled_reason": t.cancelled_reason,
            "created_by": str(t.created_by_membership_id), "created_at": t.created_at}


def in_scope(ctx: Ctx, query):
    if ctx.is_manager:
        return query
    mine = select(Lead.id).where(Lead.assigned_to_membership_id == ctx.mid)
    return query.where(or_(TestRide.assigned_to_membership_id == ctx.mid, TestRide.lead_id.in_(mine)))


async def _get(ctx: Ctx, ride_id: uuid.UUID, lock: bool = False) -> TestRide:
    query = in_scope(ctx, select(TestRide).where(TestRide.id == ride_id))
    if lock:
        query = query.with_for_update()
    t = (await ctx.db.execute(query)).scalar_one_or_none()
    if t is None:
        raise not_found("Test ride")
    return t


def _aware(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        raise AppError("VALIDATION_ERROR", "Times must include a timezone offset.", 422)
    return dt


def _may_change(ctx: Ctx, t: TestRide, if_match: str | None) -> None:
    if not ctx.is_manager and t.assigned_to_membership_id != ctx.mid:
        raise AppError("FORBIDDEN", "Only the person it's assigned to, or a manager, can change this test ride.", 403)
    check_version(t.version, if_match)


def _move(t: TestRide, to: str) -> str:
    if to not in TRANSITIONS[t.status]:
        raise conflict(f"A {t.status.lower()} test ride can't become {to.lower()}.", "INVALID_TRANSITION",
                       {"from": t.status, "to": to})
    old, t.status = t.status, to
    t.version += 1
    return old


def _log(ctx: Ctx, t: TestRide, action: str, details: dict | None = None) -> None:
    activity(ctx, subject_type="TEST_RIDE", subject_id=t.id, lead_id=t.lead_id, action=action, details=details)


@router.get("")
async def list_rides(date_: Day | None = Query(None, alias="date"), status: str | None = None, lead_id: uuid.UUID | None = None,
                     customer_id: uuid.UUID | None = None, assigned_to: uuid.UUID | None = None,
                     paging: Paging = Depends(), ctx: Ctx = Depends(business(*ALL_ROLES))):
    query = in_scope(ctx, select(TestRide)).order_by(TestRide.scheduled_at)
    if date_:  # a calendar day in IST
        start = datetime.combine(date_, time.min, tzinfo=timezone.utc) - IST
        query = query.where(TestRide.scheduled_at >= start, TestRide.scheduled_at < start + timedelta(days=1))
    for column, value in ((TestRide.status, status), (TestRide.lead_id, lead_id),
                          (TestRide.customer_id, customer_id), (TestRide.assigned_to_membership_id, assigned_to)):
        if value:
            query = query.where(column == value)
    page = await paging.run(ctx.db, query, ride_dict)
    await add_customers(ctx.db, page["items"])
    return ok(page)


@router.post("", status_code=201)
async def schedule(body: RideIn, response: Response, ctx: Ctx = Depends(business(*ALL_ROLES, write=True))):
    await get_visible(ctx, body.customer_id, attach=True)
    variant = await ctx.db.get(Variant, body.variant_id)
    if variant is None or variant.deleted_at is not None or not variant.is_active:
        raise not_found("Vehicle")
    lead = None
    if body.lead_id:
        lead = await get_lead(ctx, body.lead_id, lock=True)
        may_work_on(ctx, lead)
        if lead.customer_id != body.customer_id:
            raise AppError("CUSTOMER_MISMATCH", "That lead is for a different customer.", 422)
        if lead.status in LEAD_FINAL:
            raise conflict("Test rides can't be added to a closed lead.")
    target = body.assigned_to or (lead.assigned_to_membership_id if lead else None) or ctx.mid
    if not ctx.is_manager and target != ctx.mid:
        raise AppError("FORBIDDEN", "Only managers can assign test rides to someone else.", 403)
    await ctx.staff_member(target)
    t = TestRide(customer_id=body.customer_id, lead_id=body.lead_id, variant_id=body.variant_id,
                 assigned_to_membership_id=target, created_by_membership_id=ctx.mid,
                 scheduled_at=_aware(body.scheduled_at), notes=body.notes)
    ctx.db.add(t)
    await ctx.touch_profile()
    await ctx.db.flush()
    _log(ctx, t, "TEST_RIDE_SCHEDULED", {"scheduled_at": t.scheduled_at.isoformat(), "variant_id": str(t.variant_id),
                                         "assigned_to": str(target)})
    if lead:
        touch(lead)
    await _after_change(ctx, t, "SCHEDULED")
    await ctx.db.commit()
    return ok(await _out(ctx, t, response))


@router.get("/{ride_id}")
async def get_one(ride_id: uuid.UUID, response: Response, ctx: Ctx = Depends(business(*ALL_ROLES))):
    return ok(await _out(ctx, await _get(ctx, ride_id), response))


@router.post("/{ride_id}/confirm")
async def confirm(ride_id: uuid.UUID, body: NotesIn, response: Response, if_match: str | None = Header(None),
                  ctx: Ctx = Depends(business(*ALL_ROLES, write=True))):
    t = await _get(ctx, ride_id, lock=True)
    _may_change(ctx, t, if_match)
    old = _move(t, "CONFIRMED")
    _log(ctx, t, "TEST_RIDE_CONFIRMED", {"from": old, "notes": body.notes})
    await _after_change(ctx, t, "CONFIRMED")
    await ctx.db.commit()
    return ok(await _out(ctx, t, response))


@router.post("/{ride_id}/reschedule")
async def reschedule(ride_id: uuid.UUID, body: RescheduleIn, response: Response, if_match: str | None = Header(None),
                     ctx: Ctx = Depends(business(*ALL_ROLES, write=True))):
    """Moves an open ride to a new time. The previous time is kept in the activity history."""
    t = await _get(ctx, ride_id, lock=True)
    _may_change(ctx, t, if_match)
    if t.status not in ("REQUESTED", "CONFIRMED"):
        raise conflict(f"A {t.status.lower()} test ride can't be rescheduled.", "INVALID_TRANSITION")
    old = t.scheduled_at
    t.scheduled_at = _aware(body.scheduled_at)
    t.version += 1
    _log(ctx, t, "TEST_RIDE_RESCHEDULED", {"from": old.isoformat(), "to": t.scheduled_at.isoformat(),
                                           "reason": body.reason})
    await _after_change(ctx, t, "RESCHEDULED")
    await ctx.db.commit()
    return ok(await _out(ctx, t, response))


@router.post("/{ride_id}/complete")
async def complete(ride_id: uuid.UUID, body: CompleteIn, response: Response, if_match: str | None = Header(None),
                   ctx: Ctx = Depends(business(*ALL_ROLES, write=True))):
    t = await _get(ctx, ride_id, lock=True)
    _may_change(ctx, t, if_match)
    _move(t, "COMPLETED")
    t.outcome, t.completed_at = body.outcome, now()
    if body.notes:
        t.notes = body.notes
    _log(ctx, t, "TEST_RIDE_COMPLETED", {"outcome": body.outcome, "notes": body.notes})
    if t.lead_id:
        lead = await ctx.db.get(Lead, t.lead_id, with_for_update=True)
        touch(lead)
    await _after_change(ctx, t, "COMPLETED")
    await ctx.db.commit()
    return ok(await _out(ctx, t, response))


@router.post("/{ride_id}/cancel")
async def cancel(ride_id: uuid.UUID, body: CancelIn, response: Response, if_match: str | None = Header(None),
                 ctx: Ctx = Depends(business(*ALL_ROLES, write=True))):
    t = await _get(ctx, ride_id, lock=True)
    _may_change(ctx, t, if_match)
    old = _move(t, "CANCELLED")
    t.cancelled_reason = body.reason
    _log(ctx, t, "TEST_RIDE_CANCELLED", {"from": old, "reason": body.reason})
    await _after_change(ctx, t, "CANCELLED")
    await ctx.db.commit()
    return ok(await _out(ctx, t, response))


@router.put("/{ride_id}/assign")
async def assign(ride_id: uuid.UUID, body: AssignIn, response: Response, if_match: str | None = Header(None),
                 ctx: Ctx = Depends(business(*MANAGERS, write=True))):
    """Managers hand an open test ride to an active member."""
    t = await _get(ctx, ride_id, lock=True)
    _may_change(ctx, t, if_match)
    if t.status not in ("REQUESTED", "CONFIRMED"):
        raise conflict(f"A {t.status.lower()} test ride can't be reassigned.", "INVALID_TRANSITION")
    await ctx.staff_member(body.assigned_to)
    if t.assigned_to_membership_id != body.assigned_to:
        old, t.assigned_to_membership_id = t.assigned_to_membership_id, body.assigned_to
        t.version += 1
        _log(ctx, t, "TEST_RIDE_REASSIGNED", {"from": str(old) if old else None, "to": str(body.assigned_to)})
        await _after_change(ctx, t, "ASSIGNED")
        await ctx.db.commit()
    return ok(await _out(ctx, t, response))


@router.get("/{ride_id}/history")
async def history(ride_id: uuid.UUID, ctx: Ctx = Depends(business(*ALL_ROLES))):
    t = await _get(ctx, ride_id)
    rows = (await ctx.db.execute(select(CrmActivity).where(CrmActivity.subject_type == "TEST_RIDE",
                                                           CrmActivity.subject_id == t.id)
                                 .order_by(CrmActivity.created_at, CrmActivity.id))).scalars().all()
    return ok([activity_dict(r) for r in rows])


async def _after_change(ctx: Ctx, t: TestRide, event: str) -> None:
    """Tells the assignee about changes someone else made."""
    from qq.showroom.notifications import notify_test_ride

    await notify_test_ride(ctx, t, event)
