"""Follow-ups on leads: schedule, complete (outcome and next action), cancel, reschedule, mark missed.

History is never overwritten: rescheduling closes the old follow-up as RESCHEDULED and creates a new one linked to
it; every change is also appended to crm_activity. Visibility: managers see all; a Salesperson sees follow-ups
assigned to them or on leads assigned to them. Changing one: managers any, a Salesperson only their own.
"""
import uuid
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Header, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import and_, or_, select

from qq.types import Moment, Text
from qq.errors import AppError, conflict, not_found, ok
from qq.security import now
from qq.showroom.context import ALL_ROLES, MANAGERS
from qq.showroom.crm_common import activity, add_customers, check_version, get_lead, may_work_on, touch
from qq.showroom.deps import Ctx, Paging, business
from qq.showroom.leads import FINAL as LEAD_FINAL
from qq.showroom.leads import activity_dict
from qq.showroom_db.crm import FOLLOW_UP_TYPES, CrmActivity, FollowUp, Lead

router = APIRouter(prefix="/follow-ups", tags=["follow-ups"])
TYPE_PATTERN = "^(" + "|".join(FOLLOW_UP_TYPES) + ")$"


class FollowUpIn(BaseModel):
    lead_id: uuid.UUID
    scheduled_at: Moment
    type: str = Field(pattern=TYPE_PATTERN)
    notes: str | None = Field(None, max_length=2000)
    assigned_to: uuid.UUID | None = None


class NextFollowUp(BaseModel):
    scheduled_at: Moment
    type: str = Field(pattern=TYPE_PATTERN)
    notes: str | None = Field(None, max_length=2000)


class CompleteIn(BaseModel):
    outcome: Text(2000)
    next_action: str | None = Field(None, max_length=1000)
    next_follow_up: NextFollowUp | None = None


class ReasonIn(BaseModel):
    reason: str | None = Field(None, max_length=1000)


class AssignIn(BaseModel):
    assigned_to: uuid.UUID


class RescheduleIn(BaseModel):
    scheduled_at: Moment
    reason: str | None = Field(None, max_length=1000)


def _aware(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        raise AppError("VALIDATION_ERROR", "Times must include a timezone offset.", 422)
    return dt


async def _out(ctx: Ctx, f, response: Response | None = None) -> dict:
    return (await add_customers(ctx.db, [fu_dict(f, response)]))[0]


def fu_dict(f: FollowUp, response: Response | None = None) -> dict:
    if response is not None:
        response.headers["ETag"] = f'"{f.version}"'
    return {"id": str(f.id), "lead_id": str(f.lead_id), "type": f.type, "status": f.status, "version": f.version,
            "scheduled_at": f.scheduled_at, "assigned_to": str(f.assigned_to_membership_id) if f.assigned_to_membership_id else None, "notes": f.notes,
            "outcome": f.outcome, "next_action": f.next_action, "completed_at": f.completed_at,
            "closed_reason": f.closed_reason, "overdue": f.status == "SCHEDULED" and f.scheduled_at < now(),
            "rescheduled_from": str(f.rescheduled_from_id) if f.rescheduled_from_id else None,
            "rescheduled_to": str(f.rescheduled_to_id) if f.rescheduled_to_id else None,
            "created_by": str(f.created_by_membership_id), "created_at": f.created_at}


def in_scope(ctx: Ctx, query):
    if ctx.is_manager:
        return query
    mine = select(Lead.id).where(Lead.assigned_to_membership_id == ctx.mid)
    return query.where(or_(FollowUp.assigned_to_membership_id == ctx.mid, FollowUp.lead_id.in_(mine)))


async def _get(ctx: Ctx, follow_up_id: uuid.UUID, lock: bool = False) -> FollowUp:
    query = in_scope(ctx, select(FollowUp).where(FollowUp.id == follow_up_id))
    if lock:
        query = query.with_for_update()
    f = (await ctx.db.execute(query)).scalar_one_or_none()
    if f is None:
        raise not_found("Follow-up")
    return f


def _may_change(ctx: Ctx, f: FollowUp, if_match: str | None) -> None:
    if not ctx.is_manager and f.assigned_to_membership_id != ctx.mid:
        raise AppError("FORBIDDEN", "Only the person it's assigned to, or a manager, can change this follow-up.", 403)
    check_version(f.version, if_match)
    if f.status != "SCHEDULED":
        raise conflict(f"This follow-up is already {f.status.lower()}.", "INVALID_TRANSITION",
                       {"status": f.status})


async def _lead_for_work(ctx: Ctx, lead_id: uuid.UUID) -> Lead:
    lead = await get_lead(ctx, lead_id, lock=True)
    may_work_on(ctx, lead)
    if lead.status in LEAD_FINAL:
        raise conflict("Follow-ups can't be scheduled on a closed lead.")
    return lead


async def _assignee(ctx: Ctx, requested: uuid.UUID | None, lead: Lead) -> uuid.UUID:
    """Default: the lead's assignee, else the caller. A Salesperson can only assign follow-ups to themselves."""
    target = requested or lead.assigned_to_membership_id or ctx.mid
    if not ctx.is_manager and target != ctx.mid:
        raise AppError("FORBIDDEN", "Only managers can schedule follow-ups for someone else.", 403)
    await ctx.staff_member(target)
    return target


async def _schedule(ctx: Ctx, lead: Lead, *, when: datetime, type_: str, notes: str | None,
                    assignee: uuid.UUID, rescheduled_from: uuid.UUID | None = None) -> FollowUp:
    f = FollowUp(lead_id=lead.id, assigned_to_membership_id=assignee, created_by_membership_id=ctx.mid,
                 type=type_, scheduled_at=_aware(when), notes=notes, rescheduled_from_id=rescheduled_from)
    ctx.db.add(f)
    await ctx.db.flush()
    activity(ctx, subject_type="FOLLOW_UP", subject_id=f.id, lead_id=lead.id, action="FOLLOW_UP_SCHEDULED",
             details={"scheduled_at": f.scheduled_at.isoformat(), "type": f.type, "assigned_to": str(assignee),
                      "rescheduled_from": str(rescheduled_from) if rescheduled_from else None})
    touch(lead)
    await _after_schedule(ctx, f)
    return f


@router.get("")
async def list_follow_ups(lead_id: uuid.UUID | None = None, status: str | None = None,
                          assigned_to: uuid.UUID | None = None,
                          due: str | None = Query(None, pattern="^(overdue|today|upcoming)$"),
                          paging: Paging = Depends(), ctx: Ctx = Depends(business(*ALL_ROLES))):
    query = in_scope(ctx, select(FollowUp)).order_by(FollowUp.scheduled_at)
    if lead_id:
        query = query.where(FollowUp.lead_id == lead_id)
    if status:
        query = query.where(FollowUp.status == status)
    if assigned_to:
        query = query.where(FollowUp.assigned_to_membership_id == assigned_to)
    current = now()
    if due == "overdue":
        query = query.where(FollowUp.status == "SCHEDULED", FollowUp.scheduled_at < current)
    elif due == "today":
        # The day in IST, the showrooms' timezone.
        ist = current + timedelta(hours=5, minutes=30)
        start = ist.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(hours=5, minutes=30)
        query = query.where(FollowUp.status == "SCHEDULED",
                            and_(FollowUp.scheduled_at >= start, FollowUp.scheduled_at < start + timedelta(days=1)))
    elif due == "upcoming":
        query = query.where(FollowUp.status == "SCHEDULED", FollowUp.scheduled_at >= current)
    page = await paging.run(ctx.db, query, fu_dict)
    await add_customers(ctx.db, page["items"])
    return ok(page)


@router.post("", status_code=201)
async def schedule(body: FollowUpIn, response: Response, ctx: Ctx = Depends(business(*ALL_ROLES, write=True))):
    lead = await _lead_for_work(ctx, body.lead_id)
    assignee = await _assignee(ctx, body.assigned_to, lead)
    f = await _schedule(ctx, lead, when=body.scheduled_at, type_=body.type, notes=body.notes, assignee=assignee)
    await ctx.db.commit()
    return ok(await _out(ctx, f, response))


@router.get("/{follow_up_id}")
async def get_one(follow_up_id: uuid.UUID, response: Response, ctx: Ctx = Depends(business(*ALL_ROLES))):
    return ok(await _out(ctx, await _get(ctx, follow_up_id), response))


@router.post("/{follow_up_id}/complete")
async def complete(follow_up_id: uuid.UUID, body: CompleteIn, response: Response,
                   if_match: str | None = Header(None), ctx: Ctx = Depends(business(*ALL_ROLES, write=True))):
    f = await _get(ctx, follow_up_id, lock=True)
    _may_change(ctx, f, if_match)
    lead = await ctx.db.get(Lead, f.lead_id, with_for_update=True)
    f.status, f.outcome, f.next_action, f.completed_at = "COMPLETED", body.outcome, body.next_action, now()
    f.version += 1
    activity(ctx, subject_type="FOLLOW_UP", subject_id=f.id, lead_id=f.lead_id, action="FOLLOW_UP_COMPLETED",
             details={"outcome": body.outcome, "next_action": body.next_action})
    touch(lead)
    nxt = None
    if body.next_follow_up:
        if lead.status in LEAD_FINAL:
            raise conflict("The lead is closed, so no next follow-up can be scheduled.")
        nxt = await _schedule(ctx, lead, when=body.next_follow_up.scheduled_at, type_=body.next_follow_up.type,
                              notes=body.next_follow_up.notes, assignee=f.assigned_to_membership_id)
    await ctx.db.commit()
    return ok({**await _out(ctx, f, response), "next_follow_up": await _out(ctx, nxt) if nxt else None})


@router.post("/{follow_up_id}/cancel")
async def cancel(follow_up_id: uuid.UUID, body: ReasonIn, response: Response, if_match: str | None = Header(None),
                 ctx: Ctx = Depends(business(*ALL_ROLES, write=True))):
    f = await _get(ctx, follow_up_id, lock=True)
    _may_change(ctx, f, if_match)
    f.status, f.closed_reason = "CANCELLED", body.reason
    f.version += 1
    activity(ctx, subject_type="FOLLOW_UP", subject_id=f.id, lead_id=f.lead_id, action="FOLLOW_UP_CANCELLED",
             details={"reason": body.reason})
    await ctx.db.commit()
    return ok(await _out(ctx, f, response))


@router.post("/{follow_up_id}/reschedule", status_code=201)
async def reschedule(follow_up_id: uuid.UUID, body: RescheduleIn, response: Response,
                     if_match: str | None = Header(None), ctx: Ctx = Depends(business(*ALL_ROLES, write=True))):
    """Closes this follow-up as RESCHEDULED (its original time is kept) and creates the replacement."""
    f = await _get(ctx, follow_up_id, lock=True)
    _may_change(ctx, f, if_match)
    lead = await ctx.db.get(Lead, f.lead_id, with_for_update=True)
    if lead.status in LEAD_FINAL:
        raise conflict("The lead is closed, so this follow-up can only be completed or cancelled.")
    new = await _schedule(ctx, lead, when=body.scheduled_at, type_=f.type, notes=f.notes,
                          assignee=f.assigned_to_membership_id, rescheduled_from=f.id)
    f.status, f.rescheduled_to_id, f.closed_reason = "RESCHEDULED", new.id, body.reason
    f.version += 1
    activity(ctx, subject_type="FOLLOW_UP", subject_id=f.id, lead_id=f.lead_id, action="FOLLOW_UP_RESCHEDULED",
             details={"from": f.scheduled_at.isoformat(), "to": new.scheduled_at.isoformat(),
                      "new_follow_up_id": str(new.id), "reason": body.reason})
    await ctx.db.commit()
    return ok({"previous": await _out(ctx, f), "follow_up": await _out(ctx, new, response)})


@router.post("/{follow_up_id}/missed")
async def mark_missed(follow_up_id: uuid.UUID, body: ReasonIn, response: Response,
                      if_match: str | None = Header(None), ctx: Ctx = Depends(business(*ALL_ROLES, write=True))):
    """Records that an overdue follow-up didn't happen. Only possible once its time has passed."""
    f = await _get(ctx, follow_up_id, lock=True)
    _may_change(ctx, f, if_match)
    if f.scheduled_at > now():
        raise conflict("A follow-up can only be marked missed after its scheduled time.", "NOT_YET_DUE")
    f.status, f.closed_reason = "MISSED", body.reason
    f.version += 1
    activity(ctx, subject_type="FOLLOW_UP", subject_id=f.id, lead_id=f.lead_id, action="FOLLOW_UP_MISSED",
             details={"reason": body.reason, "by": "staff"})
    await ctx.db.commit()
    return ok(await _out(ctx, f, response))


@router.put("/{follow_up_id}/assign")
async def assign(follow_up_id: uuid.UUID, body: AssignIn, response: Response, if_match: str | None = Header(None),
                 ctx: Ctx = Depends(business(*MANAGERS, write=True))):
    """Managers hand an open follow-up to an active member (e.g. one left unassigned by a deactivation)."""
    f = await _get(ctx, follow_up_id, lock=True)
    _may_change(ctx, f, if_match)
    await ctx.staff_member(body.assigned_to)
    if f.assigned_to_membership_id != body.assigned_to:
        old, f.assigned_to_membership_id = f.assigned_to_membership_id, body.assigned_to
        f.version += 1
        activity(ctx, subject_type="FOLLOW_UP", subject_id=f.id, lead_id=f.lead_id, action="FOLLOW_UP_REASSIGNED",
                 details={"from": str(old) if old else None, "to": str(body.assigned_to)})
        await _after_schedule(ctx, f)
        await ctx.db.commit()
    return ok(await _out(ctx, f, response))


@router.get("/{follow_up_id}/history")
async def history(follow_up_id: uuid.UUID, ctx: Ctx = Depends(business(*ALL_ROLES))):
    """This follow-up's history, including the follow-ups it was rescheduled from and to."""
    f = await _get(ctx, follow_up_id)
    chain, seen = [f.id], {f.id}
    cursor = f
    while cursor.rescheduled_from_id and cursor.rescheduled_from_id not in seen:
        cursor = await ctx.db.get(FollowUp, cursor.rescheduled_from_id)
        chain.insert(0, cursor.id)
        seen.add(cursor.id)
    cursor = f
    while cursor.rescheduled_to_id and cursor.rescheduled_to_id not in seen:
        cursor = await ctx.db.get(FollowUp, cursor.rescheduled_to_id)
        chain.append(cursor.id)
        seen.add(cursor.id)
    rows = (await ctx.db.execute(select(CrmActivity).where(CrmActivity.subject_type == "FOLLOW_UP",
                                                           CrmActivity.subject_id.in_(chain))
                                 .order_by(CrmActivity.created_at, CrmActivity.id))).scalars().all()
    return ok({"chain": [str(x) for x in chain], "events": [activity_dict(r) for r in rows]})


async def _after_schedule(ctx: Ctx, f: FollowUp) -> None:
    """Tells the assignee when someone else scheduled it for them."""
    from qq.showroom.notifications import notify_follow_up_assigned

    await notify_follow_up_assigned(ctx, f)
