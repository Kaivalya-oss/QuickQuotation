"""Dashboard, salesperson activity report and exports (Basic plan: reports.salesperson_activity is CORE).

Rules (ARCHITECTURE §2.2, §4.7; API contract "Dashboard and reports"):
- Every figure is scoped exactly as the underlying records are: a Salesperson's numbers cover only their own work.
- The team section goes to Owners and Heads of Sales. Money totals and averages go to Owners only; nobody else gets
  an aggregate of money, in any response or export.
- Money figures are quotation values (what customers were quoted or accepted), not invoiced revenue: QuickQuotation
  records no sales or payments. For a two-vehicle quotation the main vehicle (option 1) is counted.
- Exports: Owners export everything; everyone else exports only their own records (Head of Sales exporting all
  records is an OPEN DECISION, so it defaults to own). Reports and exports stay available while a showroom is
  read-only.
- Days and months are calendar days/months in IST. Ranges are inclusive and at most 366 days.
"""
import csv
import io
import uuid
from datetime import date, datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import and_, func, or_, select

from qq.types import Day
from qq.errors import AppError, ok
from qq.security import now
from qq.showroom.context import ALL_ROLES, OWNER
from qq.showroom.crm_common import leads_in_scope
from qq.showroom.customers import visible as customers_visible
from qq.showroom.deps import Ctx, business
from qq.showroom.ownership import OPEN_FOLLOW_UP, OPEN_LEAD, OPEN_RIDE
from qq.showroom_db.catalogue import Customer
from qq.showroom_db.crm import CrmActivity, FollowUp, Lead, TestRide
from qq.showroom_db.models import StaffProfile
from qq.showroom_db.quotations import Quotation, QuotationAuditEvent, QuotationOption

router = APIRouter(tags=["reports"])
IST = timedelta(hours=5, minutes=30)
MAX_DAYS = 366


# ---------- time helpers ----------

def ist_today() -> date:
    return (now() + IST).date()


def ist_start(d: date) -> datetime:
    return datetime.combine(d, time.min, tzinfo=timezone.utc) - IST


def period(from_: date | None, to: date | None, default_days: int = 30) -> tuple[date, date, datetime, datetime]:
    to = to or ist_today()
    from_ = from_ or to - timedelta(days=default_days - 1)
    if from_ > to:
        raise AppError("VALIDATION_ERROR", "The start date must be on or before the end date.", 422)
    if (to - from_).days + 1 > MAX_DAYS:
        raise AppError("VALIDATION_ERROR", f"Choose a range of at most {MAX_DAYS} days.", 422)
    return from_, to, ist_start(from_), ist_start(to + timedelta(days=1))


def month_start(d: date) -> date:
    return d.replace(day=1)


def add_months(d: date, n: int) -> date:
    y, m = divmod(d.month - 1 + n, 12)
    return date(d.year + y, m + 1, 1)


def money(v) -> str:
    return f"{(v or 0):.2f}"


# ---------- scope helpers ----------

def own_quotations(ctx: Ctx, query):
    """Quotations the caller's figures may cover: all for managers (individual prices are visible to Heads of
    Sales), own for Salespersons."""
    return query if ctx.is_manager else query.where(Quotation.created_by_membership_id == ctx.mid)


def follow_ups_scope(ctx: Ctx, query):
    if ctx.is_manager:
        return query
    mine = select(Lead.id).where(Lead.assigned_to_membership_id == ctx.mid)
    return query.where(or_(FollowUp.assigned_to_membership_id == ctx.mid, FollowUp.lead_id.in_(mine)))


def rides_scope(ctx: Ctx, query):
    if ctx.is_manager:
        return query
    mine = select(Lead.id).where(Lead.assigned_to_membership_id == ctx.mid)
    return query.where(or_(TestRide.assigned_to_membership_id == ctx.mid, TestRide.lead_id.in_(mine)))


async def directory(ctx: Ctx) -> dict[uuid.UUID, dict]:
    """Names and roles: the control plane for current members, the showroom's display mirror for anyone else."""
    from qq.control.models import TenantMembership, UserAccount

    people = {}
    for p in (await ctx.db.execute(select(StaffProfile))).scalars():
        people[p.membership_id] = {"name": p.display_name, "role": p.role, "active": False}
    rows = await ctx.control.execute(
        select(TenantMembership, UserAccount.full_name).outerjoin(UserAccount, UserAccount.id == TenantMembership.user_id)
        .where(TenantMembership.tenant_id == ctx.caller.tenant_id, TenantMembership.status != "INVITED"))
    for m, name in rows.tuples():
        people[m.id] = {"name": name or m.email, "role": m.role, "active": m.status == "ACTIVE"}
    return people


async def _count(ctx: Ctx, query) -> int:
    return (await ctx.db.execute(query)).scalar_one()


# ---------- dashboard ----------

@router.get("/dashboard/overview")
async def overview(months: int = Query(6, ge=1, le=24), ctx: Ctx = Depends(business(*ALL_ROLES))):
    today = ist_today()
    first_month = add_months(month_start(today), -(months - 1))
    since = ist_start(first_month)
    current = now()
    day_start, day_end = ist_start(today), ist_start(today + timedelta(days=1))

    q = own_quotations(ctx, select(func.count(Quotation.id)))
    counts = {
        "customers": await _count(ctx, customers_visible(ctx, select(func.count(Customer.id)))),
        "open_leads": await _count(ctx, leads_in_scope(ctx, select(func.count(Lead.id))
                                                       .where(Lead.status.in_(OPEN_LEAD)))),
        "quotations": await _count(ctx, q.where(Quotation.created_at >= since)),
        "follow_ups_due_today": await _count(ctx, follow_ups_scope(ctx, select(func.count(FollowUp.id)).where(
            FollowUp.status == "SCHEDULED", FollowUp.scheduled_at >= day_start, FollowUp.scheduled_at < day_end))),
        "follow_ups_overdue": await _count(ctx, follow_ups_scope(ctx, select(func.count(FollowUp.id)).where(
            FollowUp.status == "SCHEDULED", FollowUp.scheduled_at < current))),
        "upcoming_test_rides": await _count(ctx, rides_scope(ctx, select(func.count(TestRide.id)).where(
            TestRide.status.in_(OPEN_RIDE), TestRide.scheduled_at >= current))),
    }
    by_status = dict((await ctx.db.execute(own_quotations(ctx, select(Quotation.status, func.count())
                                                          .where(Quotation.created_at >= since)
                                                          .group_by(Quotation.status)))).tuples().all())
    leads_by_status = dict((await ctx.db.execute(leads_in_scope(ctx, select(Lead.status, func.count())
                                                                .group_by(Lead.status)))).tuples().all())

    # Calendar months in IST: convert to Indian local time, then truncate.
    month_of = lambda col: func.date_trunc("month", func.timezone("Asia/Kolkata", col))  # noqa: E731
    created_m, accepted_m = month_of(Quotation.created_at).label("m"), month_of(Quotation.accepted_at).label("m")
    created = dict((await ctx.db.execute(own_quotations(ctx, select(created_m, func.count())
                                                        .where(Quotation.created_at >= since)
                                                        .group_by(created_m)))).tuples().all())
    accepted = dict((await ctx.db.execute(own_quotations(ctx, select(accepted_m, func.count())
                                                         .where(Quotation.accepted_at >= since)
                                                         .group_by(accepted_m)))).tuples().all())
    trend = []
    for i in range(months):
        m = add_months(first_month, i)
        key = datetime.combine(m, time.min)
        trend.append({"month": m.strftime("%Y-%m"), "quotations": _lookup(created, key),
                      "accepted": _lookup(accepted, key)})

    data = {"period": {"from": first_month, "to": today, "months": months}, "counts": counts,
            "quotations_by_status": by_status, "leads_by_status": leads_by_status, "trend": trend}
    if ctx.is_manager:
        data["team"] = await _team(ctx, since, ist_start(today + timedelta(days=1)))
    if ctx.role == OWNER:
        data["financials"] = await _financials(ctx, since)
    return ok(data)


def _lookup(rows: dict, key: datetime) -> int:
    return next((v for k, v in rows.items() if k is not None and k.replace(tzinfo=None) == key), 0)


async def _financials(ctx: Ctx, since: datetime) -> dict:
    """Owner only. Quotation values for the main vehicle (option 1); not invoiced revenue."""
    main = and_(QuotationOption.quotation_id == Quotation.id, QuotationOption.position == 1)
    accepted = (await ctx.db.execute(select(func.coalesce(func.sum(QuotationOption.final_price), 0),
                                            func.coalesce(func.sum(QuotationOption.total_discount), 0),
                                            func.count(Quotation.id))
                                     .select_from(Quotation).join(QuotationOption, main)
                                     .where(Quotation.accepted_at >= since))).one()
    issued_avg = (await ctx.db.execute(select(func.avg(QuotationOption.final_price)).select_from(Quotation)
                                       .join(QuotationOption, main).where(Quotation.issued_at >= since))).scalar_one()
    return {"basis": "quotation values for the main vehicle; not invoiced revenue",
            "accepted_quotation_value": money(accepted[0]), "accepted_discount_total": money(accepted[1]),
            "accepted_count": accepted[2], "average_issued_quotation_value": money(issued_avg)}


async def _team(ctx: Ctx, start: datetime, end: datetime) -> list[dict]:
    """Per-person counts for managers. Counts only, no money."""
    rows = await activity_rows(ctx, start, end, only=None)
    return [{k: r[k] for k in ("membership_id", "name", "role", "active", "quotations_created",
                               "quotations_accepted", "open_leads", "follow_ups_completed",
                               "follow_ups_overdue")} for r in rows]


# ---------- salesperson activity report ----------

METRICS = ("customers_created", "leads_created", "leads_booked", "leads_lost", "open_leads",
           "follow_ups_scheduled", "follow_ups_completed", "follow_ups_missed", "follow_ups_overdue",
           "test_rides_scheduled", "test_rides_completed", "test_rides_cancelled",
           "quotations_created", "quotations_issued", "quotations_accepted", "quotations_rejected")


async def _grouped(ctx: Ctx, column, query) -> dict:
    return dict((await ctx.db.execute(query.add_columns(func.count()).group_by(column))).tuples().all())


async def activity_rows(ctx: Ctx, start: datetime, end: datetime, only: uuid.UUID | None) -> list[dict]:
    """Counts per person for the period. Credit goes to the record's owner: the creator of a customer, lead or
    quotation; the assignee of a follow-up or test ride; whoever recorded a lead's status change."""
    in_ = lambda col: and_(col >= start, col < end)  # noqa: E731
    g = {}
    g["customers_created"] = await _grouped(ctx, Customer.created_by_membership_id, select(
        Customer.created_by_membership_id).where(in_(Customer.created_at)))
    g["leads_created"] = await _grouped(ctx, Lead.created_by_membership_id, select(
        Lead.created_by_membership_id).where(in_(Lead.created_at)))
    for metric, status in (("leads_booked", "BOOKED"), ("leads_lost", "LOST")):
        g[metric] = await _grouped(ctx, CrmActivity.actor_membership_id, select(CrmActivity.actor_membership_id).where(
            CrmActivity.action == "LEAD_STATUS_CHANGED", CrmActivity.details["to"].astext == status,
            in_(CrmActivity.created_at)))
    g["open_leads"] = await _grouped(ctx, Lead.assigned_to_membership_id, select(Lead.assigned_to_membership_id)
                                     .where(Lead.status.in_(OPEN_LEAD)))
    who = FollowUp.assigned_to_membership_id
    g["follow_ups_scheduled"] = await _grouped(ctx, who, select(who).where(in_(FollowUp.created_at)))
    g["follow_ups_completed"] = await _grouped(ctx, who, select(who).where(FollowUp.status == "COMPLETED",
                                                                          in_(FollowUp.completed_at)))
    g["follow_ups_missed"] = await _grouped(ctx, who, select(who).where(FollowUp.status == "MISSED",
                                                                       in_(FollowUp.updated_at)))
    g["follow_ups_overdue"] = await _grouped(ctx, who, select(who).where(FollowUp.status.in_(OPEN_FOLLOW_UP),
                                                                        FollowUp.scheduled_at < now()))
    rider = TestRide.assigned_to_membership_id
    g["test_rides_scheduled"] = await _grouped(ctx, rider, select(rider).where(in_(TestRide.created_at)))
    g["test_rides_completed"] = await _grouped(ctx, rider, select(rider).where(TestRide.status == "COMPLETED",
                                                                              in_(TestRide.completed_at)))
    g["test_rides_cancelled"] = await _grouped(ctx, rider, select(rider).where(TestRide.status == "CANCELLED",
                                                                              in_(TestRide.updated_at)))
    maker = Quotation.created_by_membership_id
    g["quotations_created"] = await _grouped(ctx, maker, select(maker).where(in_(Quotation.created_at)))
    g["quotations_issued"] = await _grouped(ctx, maker, select(maker).where(in_(Quotation.issued_at)))
    g["quotations_accepted"] = await _grouped(ctx, maker, select(maker).where(in_(Quotation.accepted_at)))
    g["quotations_rejected"] = await _grouped(ctx, maker, select(maker).join(
        QuotationAuditEvent, QuotationAuditEvent.quotation_id == Quotation.id).where(
        QuotationAuditEvent.operation_type == "STATUS_CHANGE",
        QuotationAuditEvent.commercial_data["state"]["status"].astext == "REJECTED",
        in_(QuotationAuditEvent.created_at)))

    people = await directory(ctx)
    ids = {mid for counts in g.values() for mid in counts if mid} | {
        mid for mid, p in people.items() if p["active"] and p["role"] != OWNER}
    if only is not None:
        ids = {only}
    rows = []
    for mid in ids:
        person = people.get(mid, {"name": "Former member", "role": None, "active": False})
        rows.append({"membership_id": str(mid), "name": person["name"], "role": person["role"],
                     "active": person["active"], **{m: g[m].get(mid, 0) for m in METRICS}})
    rows.sort(key=lambda r: (not r["active"], -r["quotations_created"], r["name"] or ""))
    return rows


@router.get("/reports/salesperson-activity")
async def salesperson_activity(from_: Day | None = Query(None, alias="from"), to: Day | None = None,
                               ctx: Ctx = Depends(business(*ALL_ROLES, feature="reports.salesperson_activity"))):
    """Managers see everyone's row; a Salesperson sees only their own. Counts only, no money."""
    d1, d2, start, end = period(from_, to)
    rows = await activity_rows(ctx, start, end, only=None if ctx.is_manager else ctx.mid)
    return ok({"from": d1, "to": d2, "timezone": "Asia/Kolkata", "metrics": list(METRICS), "rows": rows})


# ---------- exports ----------

def _safe(value) -> str:
    """Neutralises spreadsheet formula injection in exported text."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _file(name: str, header: list[str], rows: list[list], fmt: str) -> Response:
    if fmt == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(header)
        writer.writerows([[_safe(v) for v in r] for r in rows])
        data, mime = ("﻿" + buf.getvalue()).encode("utf-8"), "text/csv; charset=utf-8"
    else:
        from openpyxl import Workbook

        wb = Workbook(write_only=True)
        ws = wb.create_sheet(name[:31])
        ws.append(header)
        for r in rows:
            ws.append([_safe(v) if isinstance(v, str) else v for v in r])
        out = io.BytesIO()
        wb.save(out)
        data, mime = out.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return Response(data, media_type=mime, headers={"Content-Disposition": f'attachment; filename="{name}.{fmt}"'})


FORMAT = Query("csv", pattern="^(csv|xlsx)$")


@router.get("/reports/salesperson-activity/export")
async def export_activity(from_: Day | None = Query(None, alias="from"), to: Day | None = None, format: str = FORMAT,
                          ctx: Ctx = Depends(business(*ALL_ROLES, feature="reports.salesperson_activity"))):
    d1, d2, start, end = period(from_, to)
    rows = await activity_rows(ctx, start, end, only=None if ctx.is_manager else ctx.mid)
    header = ["Name", "Role", "Active"] + [m.replace("_", " ").capitalize() for m in METRICS]
    return _file(f"salesperson-activity_{d1}_{d2}", header,
                 [[r["name"], r["role"], "yes" if r["active"] else "no"] + [r[m] for m in METRICS] for r in rows],
                 format)


def _export_scope_quotations(ctx: Ctx, query):
    """Owner: everything. Everyone else: their own (Head of Sales all-records export is an open decision)."""
    return query if ctx.role == OWNER else query.where(Quotation.created_by_membership_id == ctx.mid)


async def _quotation_rows(ctx: Ctx, start: datetime, end: datetime) -> list[list]:
    people = await directory(ctx)
    query = _export_scope_quotations(ctx, select(Quotation, Customer, QuotationOption)
                                     .join(Customer, Customer.id == Quotation.customer_id)
                                     .join(QuotationOption, and_(QuotationOption.quotation_id == Quotation.id,
                                                                 QuotationOption.position == 1))
                                     .where(Quotation.created_at >= start, Quotation.created_at < end)
                                     .order_by(Quotation.created_at))
    out = []
    for qte, cust, opt in (await ctx.db.execute(query)).tuples():
        out.append([qte.quotation_number, (qte.created_at + IST).strftime("%Y-%m-%d %H:%M"), qte.status,
                    qte.payment_mode, cust.name, cust.phone, opt.vehicle_label, money(opt.on_road_price),
                    money(opt.total_discount), money(opt.final_price),
                    people.get(qte.created_by_membership_id, {}).get("name", "Former member"), qte.version])
    return out


QUOTATION_HEADER = ["Quotation", "Created (IST)", "Status", "Payment", "Customer", "Phone", "Vehicle",
                    "On-road price", "Discount", "Final price", "Created by", "Version"]


@router.get("/reports/quotations/export")
async def export_quotations(from_: Day | None = Query(None, alias="from"), to: Day | None = None,
                            format: str = FORMAT, ctx: Ctx = Depends(business(*ALL_ROLES))):
    """One row per quotation (main vehicle). Individual figures only: no totals row for anyone."""
    d1, d2, start, end = period(from_, to)
    return _file(f"quotations_{d1}_{d2}", QUOTATION_HEADER, await _quotation_rows(ctx, start, end), format)


@router.get("/reports/daily-export")
async def daily_export(date_: Day | None = Query(None, alias="date"), format: str = FORMAT,
                       ctx: Ctx = Depends(business(*ALL_ROLES))):
    """The quotations export for one IST day (default today)."""
    d1, d2, start, end = period(date_ or ist_today(), date_ or ist_today())
    return _file(f"quotations_{d1}", QUOTATION_HEADER, await _quotation_rows(ctx, start, end), format)


@router.get("/reports/leads/export")
async def export_leads(from_: Day | None = Query(None, alias="from"), to: Day | None = None, format: str = FORMAT,
                       ctx: Ctx = Depends(business(*ALL_ROLES))):
    """Leads created in the period. Owner: all; everyone else: leads assigned to them."""
    d1, d2, start, end = period(from_, to)
    people = await directory(ctx)
    query = select(Lead, Customer).join(Customer, Customer.id == Lead.customer_id).where(
        Lead.created_at >= start, Lead.created_at < end).order_by(Lead.created_at)
    if ctx.role != OWNER:
        query = query.where(Lead.assigned_to_membership_id == ctx.mid)
    rows = [[(lead.created_at + IST).strftime("%Y-%m-%d %H:%M"), lead.status, cust.name, cust.phone, lead.source,
             people.get(lead.assigned_to_membership_id, {}).get("name") if lead.assigned_to_membership_id else
             "Unassigned", (lead.last_activity_at + IST).strftime("%Y-%m-%d %H:%M"), lead.lost_reason,
             (lead.urgency or "").title()]
            for lead, cust in (await ctx.db.execute(query)).tuples()]
    return _file(f"leads_{d1}_{d2}", ["Created (IST)", "Status", "Customer", "Phone", "Source", "Assigned to",
                                      "Last activity (IST)", "Lost reason", "Urgency"], rows, format)
