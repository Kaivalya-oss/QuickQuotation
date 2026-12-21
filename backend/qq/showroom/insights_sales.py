"""Insights about sales and stock (Advanced): expected bookings, demand against stock, discounts against results,
and ageing stock. Approved 2026-12-21. Managers only, and discounts Owners only.

A booking here is an accepted quotation that wasn't cancelled afterwards. Days are Indian days.

Expected bookings: what is booked this month, plus what the quotations still open are likely to add by month end.
Each open quotation gets the share of earlier quotations that, still unanswered at the same age, were accepted within
the days left in the month. Only the likeliest open quotation of each customer counts. Quotations made later in the
month aren't foreseen. With fewer than MIN_HISTORY earlier quotations no estimate is given.

Discounts are the showroom's own: offers and company discount, not the government's. Discounts are often raised
because a customer hesitates, so this shows what went together, not what caused what.
"""
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import and_, func, select

from qq.errors import ok
from qq.security import now
from qq.showroom.context import MANAGERS, OWNER
from qq.showroom.deps import Ctx, business
from qq.showroom.insights import _locked, percent
from qq.showroom.reports import add_months, ist_start, ist_today, month_start, period
from qq.showroom_db.catalogue import Brand, InventoryUnit, Variant, VehicleModel
from qq.showroom_db.quotations import Quotation, QuotationOption
from qq.types import Day

router = APIRouter(prefix="/insights", tags=["insights"])

MIN_HISTORY = 20
HISTORY_DAYS = 180  # quotations issued in these days, ending 31 days ago so each had a full month to be answered
JUDGED_AFTER = 31
DEMAND_DAYS = 30
PACE_DAYS = 90
MIN_PACE_BOOKINGS = 10  # fewer bookings than this in PACE_DAYS say nothing about how fast stock sells
MIN_OVERSTOCK = 5
VEHICLES = 15
OLDEST = 10
BANDS = (("NONE", Decimal(0)), ("UP_TO_2000", Decimal(2000)), ("UP_TO_5000", Decimal(5000)))
AGES = (("DAYS_30", 30), ("DAYS_60", 60), ("DAYS_90", 90))
BOOKED = and_(Quotation.accepted_at.is_not(None), Quotation.status != "CANCELLED")
VEHICLE_NAME = Brand.name + " " + VehicleModel.name + " " + Variant.name


# ---------- expected bookings ----------

def chance(age: float, left: float, history: list[float | None]) -> float:
    """history: for each earlier quotation, the days it took to be accepted, or None if it wasn't."""
    waiting = [d for d in history if d is None or d > age]
    return sum(d is not None and d <= age + left for d in waiting) / len(waiting) if waiting else 0.0


@router.get("/booking-forecast")
async def booking_forecast(ctx: Ctx = Depends(business(*MANAGERS))):
    """Bookings so far this month, and how many more the open quotations are likely to bring."""
    if not ctx.plan.allows("analytics.booking_forecast"):
        return ok(await _locked(ctx, "analytics.booking_forecast"))
    at, today = now(), ist_today()
    this_month, next_month = month_start(today), add_months(month_start(today), 1)

    async def booked(first, after) -> int:
        return (await ctx.db.execute(select(func.count(Quotation.id)).where(
            BOOKED, Quotation.accepted_at >= ist_start(first), Quotation.accepted_at < ist_start(after)))).scalar_one()

    judged_to = at - timedelta(days=JUDGED_AFTER)
    history = [(accepted - issued) / timedelta(days=1) if accepted else None for issued, accepted in (
        await ctx.db.execute(select(Quotation.issued_at, Quotation.accepted_at).where(
            Quotation.issued_at >= judged_to - timedelta(days=HISTORY_DAYS), Quotation.issued_at < judged_to)))
        .tuples()]
    # Quotations still waiting for an answer, unless the customer has since accepted another one.
    rows = (await ctx.db.execute(select(Quotation.customer_id, Quotation.issued_at).where(
        Quotation.status.in_(("ISSUED", "SENT")), Quotation.issued_at.is_not(None),
        Quotation.valid_until.is_(None) | (Quotation.valid_until >= today)))).tuples().all()
    accepted = dict((await ctx.db.execute(select(Quotation.customer_id, func.max(Quotation.accepted_at)).where(BOOKED)
                                          .group_by(Quotation.customer_id))).tuples().all())
    left = (ist_start(next_month) - at) / timedelta(days=1)
    best: dict = {}
    for customer, issued in rows:
        if customer in accepted and accepted[customer] >= issued:
            continue
        best[customer] = max(best.get(customer, 0.0), chance((at - issued) / timedelta(days=1), left, history))
    so_far = await booked(this_month, next_month)
    likely = round(sum(best.values())) if len(history) >= MIN_HISTORY else None
    return ok({"included": True, "month": this_month.strftime("%Y-%m"), "booked": so_far, "likely": likely,
               "expected": so_far + likely if likely is not None else None, "open_customers": len(best),
               "last_month": await booked(add_months(this_month, -1), this_month),
               "history": len(history), "history_needed": MIN_HISTORY})


# ---------- demand against stock ----------

def stock_flag(quoted: int, available: int, pace: float, known: bool) -> str | None:
    """pace: bookings a month. known: enough bookings in the showroom to say how fast stock sells."""
    if available == 0:
        return "NONE_LEFT" if quoted else None
    if available < pace:
        return "RUNNING_OUT"
    return "OVERSTOCKED" if known and available >= MIN_OVERSTOCK and available > 3 * pace else None


@router.get("/demand-stock")
async def demand_stock(ctx: Ctx = Depends(business(*MANAGERS))):
    """For each vehicle, how many customers were quoted it in the last 30 days and how many units are available."""
    if not ctx.plan.allows("analytics.demand_stock"):
        return ok(await _locked(ctx, "analytics.demand_stock"))
    at = now()
    quoted = dict((await ctx.db.execute(
        select(QuotationOption.variant_id, func.count(func.distinct(Quotation.customer_id)))
        .join(Quotation, Quotation.id == QuotationOption.quotation_id)
        .where(Quotation.created_at >= at - timedelta(days=DEMAND_DAYS), Quotation.status != "CANCELLED")
        .group_by(QuotationOption.variant_id))).tuples().all())
    booked = dict((await ctx.db.execute(
        select(QuotationOption.variant_id, func.count()).join(Quotation, Quotation.id == QuotationOption.quotation_id)
        .where(QuotationOption.position == 1, BOOKED, Quotation.accepted_at >= at - timedelta(days=PACE_DAYS))
        .group_by(QuotationOption.variant_id))).tuples().all())
    available = dict((await ctx.db.execute(select(InventoryUnit.variant_id, func.count()).where(
        InventoryUnit.status == "AVAILABLE").group_by(InventoryUnit.variant_id))).tuples().all())
    ids = set(quoted) | set(available)
    names = dict((await ctx.db.execute(
        select(Variant.id, VEHICLE_NAME).join(VehicleModel, VehicleModel.id == Variant.model_id)
        .join(Brand, Brand.id == VehicleModel.brand_id).where(Variant.id.in_(ids)))).tuples().all())
    known = sum(booked.values()) >= MIN_PACE_BOOKINGS
    rows = [{"variant_id": str(v), "vehicle": names[v], "quoted": quoted.get(v, 0), "available": available.get(v, 0),
             "flag": stock_flag(quoted.get(v, 0), available.get(v, 0), booked.get(v, 0) * DEMAND_DAYS / PACE_DAYS,
                                known)} for v in ids]
    rows.sort(key=lambda r: (-r["quoted"], -r["available"], r["vehicle"].lower()))
    # Vehicles that need a decision are never cut off, however rarely they are quoted.
    shown = [r for i, r in enumerate(rows) if i < VEHICLES or r["flag"]]
    return ok({"included": True, "days": DEMAND_DAYS, "rows": shown, "more": len(rows) - len(shown)})


# ---------- discounts against results ----------

@router.get("/discount-results")
async def discount_results(from_: Day | None = Query(None, alias="from"), to: Day | None = None,
                           ctx: Ctx = Depends(business(OWNER))):
    """Quotations issued in the period and how many were accepted, by the discount given on the main vehicle."""
    d1, d2, start, end = period(from_, to, default_days=90)
    if not ctx.plan.allows("analytics.discount_results"):
        return ok(await _locked(ctx, "analytics.discount_results"))
    rows = (await ctx.db.execute(
        select(QuotationOption.offer_discount + QuotationOption.company_discount, BOOKED,
               Quotation.status.in_(("ISSUED", "SENT")))
        .join(Quotation, and_(Quotation.id == QuotationOption.quotation_id, QuotationOption.position == 1))
        .where(Quotation.issued_at >= start, Quotation.issued_at < end))).tuples().all()
    by = defaultdict(list)
    for discount, won, waiting in rows:
        by[next((name for name, top in BANDS if discount <= top), "OVER_5000")].append((won, waiting))

    def result(items: list[tuple]) -> dict:
        won = sum(w for w, _ in items)
        return {"issued": len(items), "accepted": won, "waiting": sum(o for _, o in items),
                "acceptance": percent(won, len(items))}

    return ok({"included": True, "from": d1, "to": d2, **result([x for v in by.values() for x in v]),
               "bands": [{"band": name, **result(by[name])} for name in (*[n for n, _ in BANDS], "OVER_5000")]})


# ---------- ageing stock ----------

@router.get("/stock-ageing")
async def stock_ageing(ctx: Ctx = Depends(business(*MANAGERS))):
    """Unsold units, reserved ones included, by the days since they arrived. Units without an arrival date are
    counted apart, never guessed."""
    if not ctx.plan.allows("analytics.stock_ageing"):
        return ok(await _locked(ctx, "analytics.stock_ageing"))
    today = ist_today()
    unsold = InventoryUnit.status != "SOLD"
    counts = dict.fromkeys((*[n for n, _ in AGES], "OVER_90"), 0)
    missing = 0
    for arrived, n in (await ctx.db.execute(select(InventoryUnit.arrived_on, func.count()).where(unsold)
                                            .group_by(InventoryUnit.arrived_on))).tuples():
        if arrived is None:
            missing = n
        else:
            days = (today - arrived).days
            counts[next((name for name, top in AGES if days <= top), "OVER_90")] += n
    oldest = (await ctx.db.execute(
        select(InventoryUnit, VEHICLE_NAME).join(Variant, Variant.id == InventoryUnit.variant_id)
        .join(VehicleModel, VehicleModel.id == Variant.model_id).join(Brand, Brand.id == VehicleModel.brand_id)
        .where(unsold, InventoryUnit.arrived_on.is_not(None))
        .order_by(InventoryUnit.arrived_on, InventoryUnit.chassis_number).limit(OLDEST))).tuples().all()
    return ok({"included": True, "units": sum(counts.values()) + missing, "missing": missing,
               "ages": [{"age": k, "units": n} for k, n in counts.items()],
               "oldest": [{"id": str(u.id), "vehicle": name, "chassis_number": u.chassis_number, "colour": u.colour,
                           "status": u.status, "days": (today - u.arrived_on).days} for u, name in oldest]})
