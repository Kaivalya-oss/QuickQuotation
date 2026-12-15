"""Insights: leads gone quiet (Intermediate), the conversion funnel and the team comparison (Advanced).

Where the plan doesn't include one, the answer says so ("included": false) and names the plan that does. For quiet
leads, managers then still get the count (and the Owner the quotation value), never which leads they are.

A lead is QUIET when it is open, nothing has happened on it for `days`, and nothing is planned on it: no follow-up or
test ride still to come. An overdue follow-up doesn't count as planned. The 2-day default is the value of
ADR-12, approved 2026-12-15; people can look at 1 to 30 days.

Money follows reports.py: totals go to Owners only, and are quotation values, not revenue.
"""
import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import and_, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from qq.control.entitlements import cheapest_plan_with
from qq.errors import ok
from qq.security import now
from qq.showroom.context import ALL_ROLES, MANAGERS, OWNER
from qq.showroom.crm_common import leads_in_scope
from qq.showroom.deps import Ctx, business
from qq.showroom.ownership import OPEN_FOLLOW_UP, OPEN_LEAD, OPEN_RIDE
from qq.showroom.reports import directory, money, period
from qq.showroom_db.catalogue import Customer
from qq.showroom_db.crm import CrmActivity, FollowUp, Lead, LeadQuotation, TestRide
from qq.showroom_db.quotations import Quotation, QuotationOption

router = APIRouter(prefix="/insights", tags=["insights"])
QUIET_DAYS = 2
LIST_LIMIT = 200
STAGES = ("NEW", "CONTACTED", "TEST_RIDE", "BOOKED")


async def _locked(ctx: Ctx, feature: str) -> dict:
    return {"included": False, "unlocked_by": await cheapest_plan_with(ctx.control, feature)}


def percent(part: int, whole: int) -> float | None:
    return round(100 * part / whole, 1) if whole else None


# ---------- leads gone quiet ----------

def quiet_where(at: datetime, days: int) -> tuple:
    planned_call = exists().where(FollowUp.lead_id == Lead.id, FollowUp.status.in_(OPEN_FOLLOW_UP),
                                  FollowUp.scheduled_at >= at)
    planned_ride = exists().where(TestRide.lead_id == Lead.id, TestRide.status.in_(OPEN_RIDE),
                                  TestRide.scheduled_at >= at)
    return (Lead.status.in_(OPEN_LEAD), Lead.last_activity_at <= at - timedelta(days=days), ~planned_call,
            ~planned_ride)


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

    rows = (await ctx.db.execute(scope.add_columns(Customer).join(Customer, Customer.id == Lead.customer_id)
                                 .order_by(Lead.last_activity_at).limit(LIST_LIMIT))).tuples().all()
    data["leads"] = [{"id": str(lead.id), "customer": {"name": c.name, "phone": c.phone}, "status": lead.status,
                      "assigned_to": name(lead.assigned_to_membership_id), "last_activity_at": lead.last_activity_at,
                      "days_quiet": (at - lead.last_activity_at).days} for lead, c in rows]
    if ctx.is_manager and ctx.plan.allows("reports.unattended_leads"):
        # Who has unattended leads, how many of those were never contacted at all, and the longest wait.
        grouped = (await ctx.db.execute(select(
            Lead.assigned_to_membership_id, func.count(), func.count().filter(Lead.status == "NEW"),
            func.min(Lead.last_activity_at)).where(*quiet_where(at, days))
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
async def funnel(from_: date | None = Query(None, alias="from"), to: date | None = None,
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
async def team_comparison(from_: date | None = Query(None, alias="from"), to: date | None = None,
                          ctx: Ctx = Depends(business(*MANAGERS))):
    """Each person's results on the leads created in the period and now assigned to them, and on the quotations they
    issued in it. Counts and rates only, no money."""
    d1, d2, start, end = period(from_, to, default_days=90)
    if not ctx.plan.allows("analytics.performance_comparison"):
        return ok(await _locked(ctx, "analytics.performance_comparison"))
    rows = await _cohort(ctx, start, end)
    earlier = await _cohort(ctx, *_before(start, end))
    maker = Quotation.created_by_membership_id
    quotes = {mid: (n, won) for mid, n, won in (await ctx.db.execute(
        select(maker, func.count(), func.count().filter(Quotation.accepted_at.is_not(None)))
        .where(Quotation.issued_at >= start, Quotation.issued_at < end).group_by(maker))).tuples()}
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
                    "acceptance": percent(accepted, issued)})
    out.sort(key=lambda r: (-(r["conversion"] or 0), -r["booked"], -r["leads"], r["name"] or ""))
    return ok({"included": True, "from": d1, "to": d2, "showroom": _outcomes(rows), "rows": out})
