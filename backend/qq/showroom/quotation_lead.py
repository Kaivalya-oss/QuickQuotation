"""Making a quotation also starts or updates the customer's lead, so nothing is entered twice.

Which lead: the one the caller chose (lead_id); otherwise the customer's open lead that the caller can see,
preferring one assigned to the caller; otherwise a new lead assigned to the caller. The quotation is linked to
it, a NEW lead moves to CONTACTED (a quotation means the customer was spoken to), and an optional call-back
and test ride are booked on it in the same step."""
import uuid
from datetime import datetime

from sqlalchemy import case, select

from qq.errors import AppError, conflict
from qq.security import now
from qq.showroom.crm_common import activity, get_lead, leads_in_scope, may_work_on, touch
from qq.showroom.deps import Ctx
from qq.showroom_db.crm import Lead, LeadQuotation, TestRide
from qq.showroom_db.quotations import Quotation

OPEN = ("NEW", "CONTACTED", "TEST_RIDE")


def _future(when: datetime | None, what: str) -> datetime | None:
    if when is None:
        return None
    if when.tzinfo is None:
        raise AppError("VALIDATION_ERROR", "Times must include a timezone offset.", 422)
    if when < now():
        raise AppError("VALIDATION_ERROR", f"The {what} time has already passed. Choose a later time.", 422)
    return when


async def _find_or_start(ctx: Ctx, quote: Quotation, variant_id: uuid.UUID, lead_id: uuid.UUID | None,
                         source: str | None, urgency: str | None) -> tuple[Lead, bool]:
    if lead_id is not None:
        lead = await get_lead(ctx, lead_id, lock=True)
        may_work_on(ctx, lead)
        if lead.customer_id != quote.customer_id:
            raise AppError("CUSTOMER_MISMATCH", "That lead is for a different customer.", 422)
        if lead.status not in OPEN:
            raise conflict("That lead is closed, so a quotation can't be added to it.")
        return lead, False
    lead = (await ctx.db.execute(
        leads_in_scope(ctx, select(Lead).where(Lead.customer_id == quote.customer_id, Lead.status.in_(OPEN)))
        .order_by(case((Lead.assigned_to_membership_id == ctx.mid, 0), else_=1), Lead.last_activity_at.desc())
        .limit(1).with_for_update())).scalar_one_or_none()
    if lead is not None:
        return lead, False
    lead = Lead(customer_id=quote.customer_id, created_by_membership_id=ctx.mid, assigned_to_membership_id=ctx.mid,
                status="NEW", source=source, urgency=urgency, interested_variant_id=variant_id)
    ctx.db.add(lead)
    await ctx.db.flush()
    activity(ctx, subject_type="LEAD", subject_id=lead.id, lead_id=lead.id, action="LEAD_CREATED",
             details={"assigned_to": str(ctx.mid), "source": source, "urgency": urgency,
                      "from_quotation": quote.quotation_number})
    return lead, True


async def attach(ctx: Ctx, quote: Quotation, variant_id: uuid.UUID, *, lead_id: uuid.UUID | None = None,
                 call_back_at: datetime | None = None, test_ride_at: datetime | None = None,
                 source: str | None = None, urgency: str | None = None) -> dict:
    call_back_at = _future(call_back_at, "call-back")
    test_ride_at = _future(test_ride_at, "test ride")
    source = (source or "").strip() or None
    lead, created = await _find_or_start(ctx, quote, variant_id, lead_id, source, urgency)
    # Recorded as a status change for new leads too: response-time figures read the first contact from it.
    if lead.status == "NEW":
        lead.status = "CONTACTED"
        activity(ctx, subject_type="LEAD", subject_id=lead.id, lead_id=lead.id, action="LEAD_STATUS_CHANGED",
                 details={"from": "NEW", "to": "CONTACTED", "reason": f"Quotation {quote.quotation_number} made"})
    if not created:
        if lead.interested_variant_id is None:
            lead.interested_variant_id = variant_id
        if not (lead.source or "").strip():
            lead.source = source  # a source already recorded is never replaced
        if urgency and urgency != lead.urgency:  # unlike the source, this changes: the latest answer counts
            activity(ctx, subject_type="LEAD", subject_id=lead.id, lead_id=lead.id, action="LEAD_UPDATED",
                     details={"urgency": {"old": lead.urgency, "new": urgency}})
            lead.urgency = urgency
        lead.version += 1
    ctx.db.add(LeadQuotation(lead_id=lead.id, quotation_id=quote.id, linked_by_membership_id=ctx.mid))
    activity(ctx, subject_type="LEAD", subject_id=lead.id, lead_id=lead.id, action="QUOTATION_LINKED",
             details={"quotation_id": str(quote.id), "number": quote.quotation_number, "automatic": True})
    touch(lead)
    result = {"id": str(lead.id), "created": created, "status": lead.status, "follow_up_id": None,
              "test_ride_id": None}
    if call_back_at:
        from qq.showroom.follow_ups import _assignee, _schedule

        f = await _schedule(ctx, lead, when=call_back_at, type_="CALL", notes=f"About quotation {quote.quotation_number}",
                            assignee=await _assignee(ctx, None, lead))
        result["follow_up_id"] = str(f.id)
    if test_ride_at:
        from qq.showroom.test_rides import _after_change, _log

        target = lead.assigned_to_membership_id or ctx.mid
        await ctx.staff_member(target)
        t = TestRide(customer_id=quote.customer_id, lead_id=lead.id, variant_id=variant_id,
                     assigned_to_membership_id=target, created_by_membership_id=ctx.mid, scheduled_at=test_ride_at)
        ctx.db.add(t)
        await ctx.db.flush()
        _log(ctx, t, "TEST_RIDE_SCHEDULED", {"scheduled_at": t.scheduled_at.isoformat(), "variant_id": str(variant_id),
                                             "assigned_to": str(target)})
        await _after_change(ctx, t, "SCHEDULED")
        result["test_ride_id"] = str(t.id)
    if created:
        from qq.showroom.leads import _after_assignment

        await _after_assignment(ctx, lead, None)
    return result


async def book_leads(ctx: Ctx, quote: Quotation) -> None:
    """An accepted quotation books every open lead it is linked to (approved by the product owner, 2026-12-20)."""
    leads = (await ctx.db.execute(select(Lead).join(LeadQuotation, LeadQuotation.lead_id == Lead.id).where(
        LeadQuotation.quotation_id == quote.id, Lead.status.in_(OPEN)).with_for_update(of=Lead))).scalars().all()
    for lead in leads:
        old, lead.status, lead.closed_at = lead.status, "BOOKED", now()
        lead.version += 1
        touch(lead)
        activity(ctx, subject_type="LEAD", subject_id=lead.id, lead_id=lead.id, action="LEAD_STATUS_CHANGED",
                 details={"from": old, "to": "BOOKED", "reason": f"Quotation {quote.quotation_number} accepted"})
