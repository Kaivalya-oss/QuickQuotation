"""Leads: creation, editing, assignment, status changes, quotation links and activity history.

Visibility: Owners and Heads of Sales see every lead; Salespersons see leads assigned to them and unassigned ones
(see crm_common.leads_in_scope). Out-of-scope ids return 404. Employee ids from the client are only accepted after
checking they're active members of the caller's own showroom (Ctx.staff_member).
"""
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Header, Response
from pydantic import BaseModel, Field
from sqlalchemy import or_, select

from qq.errors import AppError, conflict, not_found, ok
from qq.security import now
from qq.showroom.context import ALL_ROLES, MANAGERS
from qq.showroom.crm_common import activity, check_version, get_lead, leads_in_scope, may_work_on, touch
from qq.showroom.customers import get_visible
from qq.showroom.deps import Ctx, Paging, business, like
from qq.showroom_db.catalogue import Customer, Variant
from qq.showroom_db.crm import LEAD_STATUSES, CrmActivity, Lead, LeadQuotation
from qq.showroom_db.quotations import Quotation

router = APIRouter(prefix="/leads", tags=["leads"])

# Approved by the product owner (2026-11-30): a lead moves forward in order (skipping steps is allowed) or, from
# any open status, to LOST. BOOKED and LOST are final; nothing moves backwards.
PIPELINE = ("NEW", "CONTACTED", "TEST_RIDE", "BOOKED")
OPEN = ("NEW", "CONTACTED", "TEST_RIDE")
FINAL = ("BOOKED", "LOST")
LEAD_TRANSITIONS = {**{s: set(PIPELINE[PIPELINE.index(s) + 1:]) | {"LOST"} for s in OPEN},
                    **{s: set() for s in FINAL}}

Urgency = Literal["HOT", "WARM", "COLD"]
STATUS_PATTERN = "^(" + "|".join(LEAD_STATUSES) + ")$"


class LeadIn(BaseModel):
    customer_id: uuid.UUID
    assigned_to: uuid.UUID | None = None
    source: str | None = Field(None, max_length=60)
    urgency: Urgency | None = None
    interested_variant_id: uuid.UUID | None = None
    notes: str | None = Field(None, max_length=4000)


class LeadEdit(BaseModel):
    source: str | None = Field(None, max_length=60)
    urgency: Urgency | None = None
    interested_variant_id: uuid.UUID | None = None
    notes: str | None = Field(None, max_length=4000)


class AssignIn(BaseModel):
    assigned_to: uuid.UUID | None


class StatusIn(BaseModel):
    to_status: str = Field(pattern=STATUS_PATTERN)
    from_status: str | None = Field(None, pattern=STATUS_PATTERN)
    reason: str | None = Field(None, max_length=1000)


class LinkIn(BaseModel):
    quotation_id: uuid.UUID


async def lead_dict(ctx: Ctx, lead: Lead, response: Response | None = None) -> dict:
    customer = await ctx.db.get(Customer, lead.customer_id)
    quotes = (await ctx.db.execute(select(LeadQuotation.quotation_id).where(LeadQuotation.lead_id == lead.id)
                                   .order_by(LeadQuotation.created_at))).scalars().all()
    if response is not None:
        response.headers["ETag"] = f'"{lead.version}"'
    return {"id": str(lead.id), "status": lead.status, "version": lead.version, "source": lead.source,
            "urgency": lead.urgency,
            "notes": lead.notes, "lost_reason": lead.lost_reason,
            "customer": {"id": str(customer.id), "name": customer.name, "phone": customer.phone},
            "assigned_to": str(lead.assigned_to_membership_id) if lead.assigned_to_membership_id else None,
            "created_by": str(lead.created_by_membership_id),
            "interested_variant_id": str(lead.interested_variant_id) if lead.interested_variant_id else None,
            "quotation_ids": [str(q) for q in quotes], "last_activity_at": lead.last_activity_at,
            "closed_at": lead.closed_at, "created_at": lead.created_at, "updated_at": lead.updated_at}


async def _variant(ctx: Ctx, variant_id: uuid.UUID | None) -> None:
    if variant_id is None:
        return
    v = await ctx.db.get(Variant, variant_id)
    if v is None or v.deleted_at is not None:
        raise not_found("Vehicle")


async def _assignee_for(ctx: Ctx, requested: uuid.UUID | None) -> uuid.UUID | None:
    """Managers may assign anyone active in the showroom, or leave the lead unassigned. A Salesperson's lead is
    always assigned to them: they only see leads assigned to them, so an unassigned one would vanish from view."""
    if not ctx.is_manager:
        if requested is not None and requested != ctx.mid:
            raise AppError("FORBIDDEN", "Only managers can assign leads to someone else.", 403)
        requested = ctx.mid
    if requested is None:
        return None
    await ctx.staff_member(requested)
    return requested


@router.get("")
async def list_leads(status: str | None = None, urgency: Urgency | None = None, assigned_to: uuid.UUID | None = None, unassigned: bool = False,
                     customer_id: uuid.UUID | None = None, alert: uuid.UUID | None = None,
                     search: str | None = None, paging: Paging = Depends(),
                     ctx: Ctx = Depends(business(*ALL_ROLES))):
    query = leads_in_scope(ctx, select(Lead)).order_by(Lead.last_activity_at.desc())
    if status:
        query = query.where(Lead.status == status)
    if urgency:
        query = query.where(Lead.urgency == urgency)
    if assigned_to:
        query = query.where(Lead.assigned_to_membership_id == assigned_to)
    if unassigned:
        query = query.where(Lead.assigned_to_membership_id.is_(None))
    if customer_id:
        query = query.where(Lead.customer_id == customer_id)
    if alert:  # exactly the leads one "leads have been ignored" alert was about
        query = query.where(Lead.id.in_(select(CrmActivity.lead_id).where(
            CrmActivity.action == "LEAD_ESCALATED", CrmActivity.details["alert"].astext == str(alert))))
    if search:
        term = like(search)
        query = query.where(or_(Lead.notes.ilike(term), Lead.source.ilike(term), Lead.customer_id.in_(
            select(Customer.id).where(or_(Customer.name.ilike(term), Customer.phone.ilike(term))))))
    page = await paging.run(ctx.db, query, lambda x: x)
    page["items"] = [await lead_dict(ctx, x) for x in page["items"]]
    return ok(page)


@router.post("", status_code=201)
async def create_lead(body: LeadIn, response: Response, ctx: Ctx = Depends(business(*ALL_ROLES, write=True))):
    await get_visible(ctx, body.customer_id, attach=True)
    await _variant(ctx, body.interested_variant_id)
    assignee = await _assignee_for(ctx, body.assigned_to)
    lead = Lead(customer_id=body.customer_id, created_by_membership_id=ctx.mid, assigned_to_membership_id=assignee,
                source=body.source, urgency=body.urgency, interested_variant_id=body.interested_variant_id, notes=body.notes)
    ctx.db.add(lead)
    await ctx.touch_profile()
    await ctx.db.flush()
    activity(ctx, subject_type="LEAD", subject_id=lead.id, lead_id=lead.id, action="LEAD_CREATED",
             details={"assigned_to": str(assignee) if assignee else None, "source": body.source,
                      "urgency": body.urgency})
    await _after_assignment(ctx, lead, None)
    await ctx.db.commit()
    return ok(await lead_dict(ctx, lead, response))


@router.get("/{lead_id}")
async def get_one(lead_id: uuid.UUID, response: Response, ctx: Ctx = Depends(business(*ALL_ROLES))):
    return ok(await lead_dict(ctx, await get_lead(ctx, lead_id), response))


@router.put("/{lead_id}")
async def edit_lead(lead_id: uuid.UUID, body: LeadEdit, response: Response, if_match: str | None = Header(None),
                    ctx: Ctx = Depends(business(*ALL_ROLES, write=True))):
    lead = await get_lead(ctx, lead_id, lock=True)
    may_work_on(ctx, lead)
    check_version(lead.version, if_match)
    if lead.status in FINAL:
        raise conflict("A closed lead can't be edited.")
    await _variant(ctx, body.interested_variant_id)
    changes = {}
    for field, value in body.model_dump().items():
        old = getattr(lead, field)
        if old != value:
            changes[field] = {"old": str(old) if old is not None else None, "new": str(value) if value is not None
                              else None}
            setattr(lead, field, value)
    if not changes:
        return ok(await lead_dict(ctx, lead, response))
    lead.version += 1
    touch(lead)
    activity(ctx, subject_type="LEAD", subject_id=lead.id, lead_id=lead.id, action="LEAD_UPDATED", details=changes)
    await ctx.db.commit()
    return ok(await lead_dict(ctx, lead, response))


@router.put("/{lead_id}/assign")
async def assign(lead_id: uuid.UUID, body: AssignIn, response: Response, if_match: str | None = Header(None),
                 ctx: Ctx = Depends(business(*MANAGERS, write=True))):
    """Managers assign, reassign or unassign. (Salespersons only see leads assigned to them, so assigning is a
    manager's job.)"""
    lead = await get_lead(ctx, lead_id, lock=True)
    check_version(lead.version, if_match)
    if lead.status in FINAL:
        raise conflict("A closed lead can't be reassigned.")
    previous = lead.assigned_to_membership_id
    if body.assigned_to == previous:
        return ok(await lead_dict(ctx, lead, response))
    if body.assigned_to is not None:
        await ctx.staff_member(body.assigned_to)
    lead.assigned_to_membership_id = body.assigned_to
    lead.version += 1
    touch(lead)
    activity(ctx, subject_type="LEAD", subject_id=lead.id, lead_id=lead.id, action="LEAD_ASSIGNED",
             details={"from": str(previous) if previous else None,
                      "to": str(body.assigned_to) if body.assigned_to else None})
    # Open follow-ups and test rides go with the lead (approved 2026-11-30).
    from qq.showroom.ownership import move_open_work_with_lead

    moved = await move_open_work_with_lead(ctx.db, lead, previous, body.assigned_to, ctx.mid)
    await _after_assignment(ctx, lead, previous, moved)
    await ctx.db.commit()
    return ok(await lead_dict(ctx, lead, response))


@router.put("/{lead_id}/status")
async def change_status(lead_id: uuid.UUID, body: StatusIn, response: Response, if_match: str | None = Header(None),
                        ctx: Ctx = Depends(business(*ALL_ROLES, write=True))):
    lead = await get_lead(ctx, lead_id, lock=True)
    may_work_on(ctx, lead)
    check_version(lead.version, if_match)
    if body.from_status is not None and body.from_status != lead.status:
        raise conflict("This lead's status was changed by someone else. Reload it and try again.", "STALE_STATUS",
                       {"current_status": lead.status})
    if body.to_status not in LEAD_TRANSITIONS[lead.status]:
        raise conflict(f"A {lead.status.lower()} lead can't move to {body.to_status.lower()}.", "INVALID_TRANSITION",
                       {"from": lead.status, "to": body.to_status})
    old = lead.status
    lead.status = body.to_status
    if body.to_status in FINAL:
        lead.closed_at = now()
    if body.to_status == "LOST":
        lead.lost_reason = body.reason
    lead.version += 1
    touch(lead)
    activity(ctx, subject_type="LEAD", subject_id=lead.id, lead_id=lead.id, action="LEAD_STATUS_CHANGED",
             details={"from": old, "to": body.to_status, "reason": body.reason})
    await ctx.db.commit()
    return ok(await lead_dict(ctx, lead, response))


@router.post("/{lead_id}/quotations", status_code=201)
async def link_quotation(lead_id: uuid.UUID, body: LinkIn, response: Response,
                         ctx: Ctx = Depends(business(*ALL_ROLES, write=True))):
    """Links one of the caller's visible quotations for the same customer to the lead."""
    lead = await get_lead(ctx, lead_id, lock=True)
    may_work_on(ctx, lead)
    query = select(Quotation).where(Quotation.id == body.quotation_id)
    if not ctx.is_manager:
        query = query.where(Quotation.created_by_membership_id == ctx.mid)
    quote = (await ctx.db.execute(query)).scalar_one_or_none()
    if quote is None:
        raise not_found("Quotation")
    if quote.customer_id != lead.customer_id:
        raise AppError("CUSTOMER_MISMATCH", "That quotation is for a different customer.", 422)
    if await ctx.db.get(LeadQuotation, (lead.id, quote.id)) is None:
        ctx.db.add(LeadQuotation(lead_id=lead.id, quotation_id=quote.id, linked_by_membership_id=ctx.mid))
        lead.version += 1
        touch(lead)
        activity(ctx, subject_type="LEAD", subject_id=lead.id, lead_id=lead.id, action="QUOTATION_LINKED",
                 details={"quotation_id": str(quote.id), "number": quote.quotation_number})
        await ctx.db.commit()
    return ok(await lead_dict(ctx, lead, response))


@router.get("/{lead_id}/activity")
async def lead_activity(lead_id: uuid.UUID, ctx: Ctx = Depends(business(*ALL_ROLES))):
    """The full history of the lead and its follow-ups and test rides, oldest first."""
    lead = await get_lead(ctx, lead_id)
    rows = (await ctx.db.execute(select(CrmActivity).where(CrmActivity.lead_id == lead.id)
                                 .order_by(CrmActivity.created_at, CrmActivity.id))).scalars().all()
    return ok([activity_dict(r) for r in rows])


def activity_dict(r: CrmActivity) -> dict:
    return {"id": str(r.id), "subject_type": r.subject_type, "subject_id": str(r.subject_id), "action": r.action,
            "actor": str(r.actor_membership_id) if r.actor_membership_id else None, "details": r.details,
            "at": r.created_at}


async def _after_assignment(ctx: Ctx, lead: Lead, previous: uuid.UUID | None, moved: dict | None = None) -> None:
    """Tells the new assignee and the previous one (neither is told about their own action)."""
    from qq.showroom.notifications import notify_lead_assigned

    await notify_lead_assigned(ctx, lead, previous, moved)
