"""Insights: leads gone quiet (Intermediate); conversion funnel, team comparison, response time and follow-up
results (Advanced).

Where the plan doesn't include one, the answer says so ("included": false) and names the plan that does. For quiet
leads, managers then still get the count (and the Owner the quotation value), never which leads they are.

A lead is QUIET when it is open, nothing has happened on it for `days`, and nothing is planned on it: no follow-up or
test ride still to come. An overdue follow-up doesn't count as planned. The 2-day default is the value of
ADR-12, approved 2026-12-15; people can look at 1 to 30 days. Work done without opening the lead counts too
(approved 2026-12-16): changing, issuing or sending a quotation linked to it, and test rides booked for the customer
without naming a lead, which count for each of that customer's open leads.

Response time runs from adding the lead to the first recorded contact: a completed follow-up or test ride, or the
lead being moved to Contacted or beyond. It is clock time, nights and closed days included: opening hours aren't
recorded. Nothing can be measured that nobody recorded.

A follow-up "led on" if its lead moved forward on the day it was done or in the 7 days after. Only follow-ups done
at least 7 days ago are judged, or recent ones would look worse than they are. This shows what went together, not
what caused what.

Money follows reports.py: totals go to Owners only, and are quotation values, not revenue.
"""
import uuid
from collections import defaultdict
from datetime import datetime, timedelta
from statistics import median

from fastapi import APIRouter, Depends, Query
from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from qq.types import Day
from qq.control.entitlements import cheapest_plan_with
from qq.errors import ok
from qq.security import now
from qq.showroom.context import ALL_ROLES, MANAGERS, OWNER
from qq.showroom.crm_common import leads_in_scope
from qq.showroom.deps import Ctx, business
from qq.showroom.ownership import OPEN_FOLLOW_UP, OPEN_LEAD, OPEN_RIDE
from qq.showroom.reports import IST, directory, money, period
from qq.showroom_db.catalogue import Customer
from qq.showroom_db.crm import CrmActivity, FollowUp, Lead, LeadQuotation, TestRide
from qq.showroom_db.messaging import OutboundMessage
from qq.showroom_db.quotations import Quotation, QuotationAuditEvent, QuotationOption

router = APIRouter(prefix="/insights", tags=["insights"])
QUIET_DAYS = 2
LIST_LIMIT = 200
STAGES = ("NEW", "CONTACTED", "TEST_RIDE", "BOOKED")
# How soon a new lead was first contacted: upper limits, then "LATER".
SPEEDS = (("HOUR", timedelta(hours=1)), ("DAY", timedelta(days=1)), ("THREE_DAYS", timedelta(days=3)))
LED_ON_WITHIN = timedelta(days=7)
# Who is told about an ignored lead, after how many days (jobs/escalation.py). Approved 2026-12-16.
ESCALATION_DAYS = (("HEAD_OF_SALES", 2), ("OWNER", 4))


async def _locked(ctx: Ctx, feature: str) -> dict:
    return {"included": False, "unlocked_by": await cheapest_plan_with(ctx.control, feature)}


def percent(part: int, whole: int) -> float | None:
    return round(100 * part / whole, 1) if whole else None


# ---------- leads gone quiet ----------

# What staff do to a quotation. Viewing or downloading one isn't work on the lead, and sending is read from the message.
QUOTATION_WORK = ("UPDATE_OPTIONS", "UPDATE_DISCOUNT", "STATUS_CHANGE", "CUSTOMER_ACCEPTANCE")
UNLINKED_RIDE = and_(TestRide.lead_id.is_(None), TestRide.customer_id == Lead.customer_id)
LEADS_RIDE = or_(TestRide.lead_id == Lead.id, UNLINKED_RIDE)


def latest(column, *where):
    """The newest of something belonging to a lead, inside a query on leads."""
    return select(func.max(column)).where(*where).correlate(Lead).scalar_subquery()


def last_action():
    """When someone last did something for a lead, including work that isn't recorded on the lead itself."""
    return func.greatest(
        Lead.last_activity_at,
        latest(QuotationAuditEvent.created_at, LeadQuotation.lead_id == Lead.id,
               QuotationAuditEvent.quotation_id == LeadQuotation.quotation_id,
               QuotationAuditEvent.actor_membership_id.is_not(None),
               QuotationAuditEvent.operation_type.in_(QUOTATION_WORK)),
        latest(OutboundMessage.created_at, LeadQuotation.lead_id == Lead.id,
               OutboundMessage.quotation_id == LeadQuotation.quotation_id,
               OutboundMessage.kind == "QUOTATION"),  # the other kinds are automatic
        latest(CrmActivity.created_at, UNLINKED_RIDE, CrmActivity.subject_type == "TEST_RIDE",
               CrmActivity.subject_id == TestRide.id, CrmActivity.actor_membership_id.is_not(None)))


def quiet_where(at: datetime, days: int) -> tuple:
    planned_call = exists().where(FollowUp.lead_id == Lead.id, FollowUp.status.in_(OPEN_FOLLOW_UP),
                                  FollowUp.scheduled_at >= at)
    planned_ride = exists().where(LEADS_RIDE, TestRide.status.in_(OPEN_RIDE), TestRide.scheduled_at >= at)
    before = at - timedelta(days=days)
    # last_action() is never before last_activity_at, which has an index: most leads are ruled out cheaply.
    return Lead.status.in_(OPEN_LEAD), Lead.last_activity_at <= before, last_action() <= before, ~planned_call, \
        ~planned_ride


async def quiet_by_assignee(db: AsyncSession, at: datetime, days: int = QUIET_DAYS) -> dict[uuid.UUID | None, int]:
    return dict((await db.execute(select(Lead.assigned_to_membership_id, func.count()).where(*quiet_where(at, days))
                                  .group_by(Lead.assigned_to_membership_id))).tuples().all())


async def _open_quotation_values(ctx: Ctx, at: datetime, days: int) -> dict[uuid.UUID, object]:
    """Each quiet lead's latest quotation still waiting for an answer (main vehicle)."""
    rows = await ctx.db.execute(
        select(Lead.id, QuotationOption.final_price).distinct(Lead.id)
        .join(LeadQuotation, LeadQuotation.lead_id == Lead.id)
        .join(Quotation, and_(Quotation.id == LeadQuotation.quotation_id, Quotation.status.in_(("ISSUED", "SENT"))))
        .join(QuotationOption, and_(QuotationOption.quotation_id == Quotation.id, QuotationOption.position == 1))
        .where(*quiet_where(at, days)).order_by(Lead.id, Quotation.created_at.desc()))
    return dict(rows.tuples().all())


@router.get("/quiet-leads")
async def quiet_leads(days: int = Query(QUIET_DAYS, ge=1, le=30), ctx: Ctx = Depends(business(*ALL_ROLES))):
    at = now()
    data = {"included": True, "days": days}
    if not ctx.plan.allows("leads.inactivity_detection"):
        data = {**await _locked(ctx, "leads.inactivity_detection"), "days": days}
        if not ctx.is_manager:
            return ok(data)
    if ctx.is_manager and ctx.plan.allows("leads.auto_escalation"):
        data["escalation_days"] = dict(ESCALATION_DAYS)
    scope = leads_in_scope(ctx, select(Lead).where(*quiet_where(at, days)))
    data["count"] = (await ctx.db.execute(select(func.count()).select_from(scope.subquery()))).scalar_one()
    if ctx.role == OWNER:
        values = await _open_quotation_values(ctx, at, days)
        data["open_quotation_value"], data["open_quotations"] = money(sum(values.values())), len(values)
    if not data["included"]:
        return ok(data)

    people = await directory(ctx)

    def name(mid: uuid.UUID | None) -> str | None:
        return people.get(mid, {}).get("name", "Former member") if mid else None

    last = last_action()
    rows = (await ctx.db.execute(scope.add_columns(Customer, last).join(Customer, Customer.id == Lead.customer_id)
                                 .order_by(last).limit(LIST_LIMIT))).tuples().all()
    data["leads"] = [{"id": str(lead.id), "customer": {"name": c.name, "phone": c.phone}, "status": lead.status,
                      "assigned_to": name(lead.assigned_to_membership_id), "last_activity_at": acted,
                      "days_quiet": (at - acted).days} for lead, c, acted in rows]
    if ctx.is_manager and ctx.plan.allows("reports.unattended_leads"):
        # Who has unattended leads, how many of those were never contacted at all, and the longest wait.
        grouped = (await ctx.db.execute(select(
            Lead.assigned_to_membership_id, func.count(), func.count().filter(Lead.status == "NEW"),
            func.min(last)).where(*quiet_where(at, days))
            .group_by(Lead.assigned_to_membership_id))).tuples().all()
        data["by_person"] = sorted(
            [{"membership_id": str(mid) if mid else None, "name": name(mid), "quiet": n, "never_contacted": new,
              "longest_days": (at - oldest).days} for mid, n, new, oldest in grouped],
            key=lambda r: (-r["quiet"], r["name"] or ""))
    return ok(data)


# ---------- conversion ----------

async def _cohort(ctx: Ctx, start: datetime, end: datetime) -> list[tuple]:
    """Leads created in the period, grouped: (assignee, source, furthest stage, outcome, count). Leads only move
    forward, so the furthest stage is the current status or, for a lost lead, the one it was lost from."""
    lost_from = (select(CrmActivity.lead_id, func.max(CrmActivity.details["from"].astext).label("stage"))
                 .where(CrmActivity.action == "LEAD_STATUS_CHANGED", CrmActivity.details["to"].astext == "LOST")
                 .group_by(CrmActivity.lead_id).subquery())
    grouped = (select(Lead.assigned_to_membership_id.label("mid"),
                      func.initcap(func.nullif(func.btrim(Lead.source), "")).label("source"),
                      Lead.status.label("status"), lost_from.c.stage.label("stage"))
               .outerjoin(lost_from, lost_from.c.lead_id == Lead.id)
               .where(Lead.created_at >= start, Lead.created_at < end).subquery())
    rows = (await ctx.db.execute(select(grouped.c.mid, grouped.c.source, grouped.c.status, grouped.c.stage,
                                        func.count())
                                 .group_by(grouped.c.mid, grouped.c.source, grouped.c.status, grouped.c.stage)))\
        .tuples().all()
    out = []
    for mid, source, status, stage, n in rows:
        furthest = status if status != "LOST" else stage if stage in STAGES else "NEW"
        out.append((mid, source, furthest, status if status in ("BOOKED", "LOST") else "OPEN", n))
    return out


def _outcomes(rows: list[tuple]) -> dict:
    by = defaultdict(int)
    for *_, outcome, n in rows:
        by[outcome] += n
    total = sum(by.values())
    return {"leads": total, "booked": by["BOOKED"], "lost": by["LOST"], "open": by["OPEN"],
            "conversion": percent(by["BOOKED"], total)}


def _before(start: datetime, end: datetime) -> tuple[datetime, datetime]:
    return start - (end - start), start


@router.get("/funnel")
async def funnel(from_: Day | None = Query(None, alias="from"), to: Day | None = None,
                 ctx: Ctx = Depends(business(*MANAGERS))):
    """How far the leads created in the period have got, where they were lost, and which sources convert."""
    d1, d2, start, end = period(from_, to, default_days=90)
    if not ctx.plan.allows("analytics.conversion_funnel"):
        return ok(await _locked(ctx, "analytics.conversion_funnel"))
    rows = await _cohort(ctx, start, end)
    result = _outcomes(rows)
    stages = []
    for i, stage in enumerate(STAGES):
        reached = sum(r[4] for r in rows if STAGES.index(r[2]) >= i)
        stages.append({"stage": stage, "reached": reached, "share": percent(reached, result["leads"]),
                       "lost_here": sum(r[4] for r in rows if r[2] == stage and r[3] == "LOST")})
    sources = defaultdict(list)
    for r in rows:
        sources[r[1]].append(r)
    return ok({"included": True, "from": d1, "to": d2, **result, "stages": stages,
               "previous": _outcomes(await _cohort(ctx, *_before(start, end))),
               "sources": sorted([{"source": s, **_outcomes(v)} for s, v in sources.items()],
                                 key=lambda s: (-s["leads"], s["source"] or ""))[:10]})


@router.get("/team-comparison")
async def team_comparison(from_: Day | None = Query(None, alias="from"), to: Day | None = None,
                          ctx: Ctx = Depends(business(*MANAGERS))):
    """Each person's results on the leads created in the period and now assigned to them, and on the quotations they
    issued in it; how soon they made first contact and did their follow-ups, where the plan includes those. Counts
    and rates only, no money."""
    d1, d2, start, end = period(from_, to, default_days=90)
    if not ctx.plan.allows("analytics.performance_comparison"):
        return ok(await _locked(ctx, "analytics.performance_comparison"))
    rows = await _cohort(ctx, start, end)
    earlier = await _cohort(ctx, *_before(start, end))
    maker = Quotation.created_by_membership_id
    quotes = {mid: (n, won) for mid, n, won in (await ctx.db.execute(
        select(maker, func.count(), func.count().filter(Quotation.accepted_at.is_not(None)))
        .where(Quotation.issued_at >= start, Quotation.issued_at < end).group_by(maker))).tuples()}
    contacts, follow_ups = defaultdict(list), defaultdict(list)
    if ctx.plan.allows("analytics.response_time"):
        for r in await _first_contacts(ctx, start, end):
            contacts[r[0]].append(r)
    if ctx.plan.allows("analytics.followup_effectiveness"):
        for r in await _follow_ups(ctx, start, end, now()):
            follow_ups[r[1]].append(r)
    people = await directory(ctx)
    ids = {r[0] for r in rows if r[0]} | set(quotes) | {m for m, p in people.items()
                                                        if p["active"] and p["role"] == "SALESPERSON"}
    out = []
    for mid in ids:
        person = people.get(mid, {"name": "Former member", "role": None, "active": False})
        issued, accepted = quotes.get(mid, (0, 0))
        out.append({"membership_id": str(mid), **person, **_outcomes([r for r in rows if r[0] == mid]),
                    "previous_conversion": _outcomes([r for r in earlier if r[0] == mid])["conversion"],
                    "quotations_issued": issued, "quotations_accepted": accepted,
                    "acceptance": percent(accepted, issued),
                    "median_minutes": _response(contacts[mid])["median_minutes"],
                    "follow_ups_due": len(follow_ups[mid]),
                    "on_time_share": _results(follow_ups[mid])["on_time_share"]})
    out.sort(key=lambda r: (-(r["conversion"] or 0), -r["booked"], -r["leads"], r["name"] or ""))
    return ok({"included": True, "from": d1, "to": d2, "showroom": _outcomes(rows), "rows": out})


# ---------- response time ----------

def _moved_forward():
    return and_(CrmActivity.action == "LEAD_STATUS_CHANGED", CrmActivity.details["to"].astext.in_(STAGES[1:]))


async def _first_contacts(ctx: Ctx, start: datetime, end: datetime) -> list[tuple]:
    """Leads created in the period: (assignee, outcome, time until first contact or None)."""
    first = (select(CrmActivity.lead_id, func.min(CrmActivity.created_at).label("at"))
             .where(or_(CrmActivity.action.in_(("FOLLOW_UP_COMPLETED", "TEST_RIDE_COMPLETED")), _moved_forward()))
             .group_by(CrmActivity.lead_id).subquery())
    rows = await ctx.db.execute(select(Lead.assigned_to_membership_id, Lead.status, Lead.created_at, first.c.at)
                                .outerjoin(first, first.c.lead_id == Lead.id)
                                .where(Lead.created_at >= start, Lead.created_at < end))
    return [(mid, status if status in ("BOOKED", "LOST") else "OPEN", max(at - made, timedelta(0)) if at else None)
            for mid, status, made, at in rows.tuples()]


def _speed(waited: timedelta | None) -> str:
    return "NONE" if waited is None else next((name for name, limit in SPEEDS if waited <= limit), "LATER")


def _response(rows: list[tuple]) -> dict:
    waits = [w for *_, w in rows if w is not None]
    return {"leads": len(rows), "contacted": len(waits),
            "median_minutes": round(median(waits).total_seconds() / 60) if waits else None,
            "within_day": percent(sum(w <= timedelta(days=1) for w in waits), len(rows)),
            "waiting": sum(w is None and outcome == "OPEN" for _, outcome, w in rows),
            "lost_uncontacted": sum(w is None and outcome == "LOST" for _, outcome, w in rows)}


@router.get("/response-time")
async def response_time(from_: Day | None = Query(None, alias="from"), to: Day | None = None,
                        ctx: Ctx = Depends(business(*MANAGERS))):
    """How soon the leads created in the period were first contacted, what became of them, and by whom."""
    d1, d2, start, end = period(from_, to, default_days=90)
    if not ctx.plan.allows("analytics.response_time"):
        return ok(await _locked(ctx, "analytics.response_time"))
    rows = await _first_contacts(ctx, start, end)
    people = await directory(ctx)
    by_speed, by_person = defaultdict(list), defaultdict(list)
    for row in rows:
        by_speed[_speed(row[2])].append(row)
        by_person[row[0]].append(row)
    speeds = [{"speed": name, "share": percent(len(by_speed[name]), len(rows)),
               **_outcomes([(outcome, 1) for _, outcome, _ in by_speed[name]])}
              for name in (*[n for n, _ in SPEEDS], "LATER", "NONE")]
    out = [{"membership_id": str(mid) if mid else None,
            "name": people.get(mid, {}).get("name", "Former member") if mid else None, **_response(v)}
           for mid, v in by_person.items()]
    # Slowest first: that's who needs attention. People who have contacted nobody come before everyone.
    out.sort(key=lambda r: (r["median_minutes"] is not None, -(r["median_minutes"] or 0), r["name"] or ""))
    return ok({"included": True, "from": d1, "to": d2, **_response(rows), "speeds": speeds, "rows": out,
               "previous_median_minutes": _response(await _first_contacts(ctx, *_before(start, end)))[
                   "median_minutes"]})


# ---------- follow-up results ----------

async def _follow_ups(ctx: Ctx, start: datetime, end: datetime, at: datetime) -> list[tuple]:
    """Follow-ups that were due in the period: (type, assignee, result, led on: True/False, or None if not judged).
    Cancelled ones don't count, nor do rescheduled ones: the follow-up that replaced them does."""
    ist = "Asia/Kolkata"
    day_done = func.timezone(ist, func.date_trunc("day", func.timezone(ist, FollowUp.completed_at)))
    led_on = exists().where(CrmActivity.lead_id == FollowUp.lead_id, _moved_forward(),
                            CrmActivity.created_at >= day_done,
                            CrmActivity.created_at <= FollowUp.completed_at + LED_ON_WITHIN)
    rows = await ctx.db.execute(
        select(FollowUp.type, FollowUp.assigned_to_membership_id, FollowUp.scheduled_at, FollowUp.completed_at, led_on)
        .where(FollowUp.status.in_(("SCHEDULED", "COMPLETED", "MISSED")),
               FollowUp.scheduled_at >= start, FollowUp.scheduled_at < end,
               or_(FollowUp.scheduled_at <= at, FollowUp.status == "COMPLETED")))
    out = []
    for kind, mid, due, done, moved in rows.tuples():
        if done is None:
            out.append((kind, mid, "NOT_DONE", None))
        else:
            on_time = (done + IST).date() <= (due + IST).date()
            out.append((kind, mid, "ON_TIME" if on_time else "LATE", moved if done <= at - LED_ON_WITHIN else None))
    return out


def _results(rows: list[tuple]) -> dict:
    count = {k: sum(r[2] == k for r in rows) for k in ("ON_TIME", "LATE", "NOT_DONE")}
    judged = [r[3] for r in rows if r[3] is not None]
    return {"due": len(rows), "on_time": count["ON_TIME"], "late": count["LATE"], "not_done": count["NOT_DONE"],
            "on_time_share": percent(count["ON_TIME"], len(rows)), "judged": len(judged), "led_on": sum(judged),
            "led_on_share": percent(sum(judged), len(judged))}


@router.get("/follow-up-results")
async def follow_up_results(from_: Day | None = Query(None, alias="from"), to: Day | None = None,
                            ctx: Ctx = Depends(business(*MANAGERS))):
    """Whether the follow-ups due in the period were done, and on their day, and whether leads moved forward after."""
    d1, d2, start, end = period(from_, to, default_days=90)
    if not ctx.plan.allows("analytics.followup_effectiveness"):
        return ok(await _locked(ctx, "analytics.followup_effectiveness"))
    at = now()
    rows = await _follow_ups(ctx, start, end, at)
    people = await directory(ctx)
    by_type, by_person = defaultdict(list), defaultdict(list)
    for row in rows:
        by_type[row[0]].append(row)
        by_person[row[1]].append(row)
    before = _results(await _follow_ups(ctx, *_before(start, end), at))
    return ok({"included": True, "from": d1, "to": d2, **_results(rows),
               "previous": {k: before[k] for k in ("on_time_share", "led_on_share")},
               "types": sorted([{"type": k, **_results(v)} for k, v in by_type.items()],
                               key=lambda r: (-r["due"], r["type"])),
               "rows": sorted([{"membership_id": str(mid) if mid else None,
                                "name": people.get(mid, {}).get("name", "Former member") if mid else None,
                                **_results(v)} for mid, v in by_person.items()],
                              key=lambda r: (r["on_time_share"], -r["due"], r["name"] or ""))})
