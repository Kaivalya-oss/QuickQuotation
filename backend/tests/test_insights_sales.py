"""Expected bookings, demand against stock, discounts against results, ageing stock, and marking units sold."""
import io
import uuid
from datetime import datetime, timedelta, timezone

from openpyxl import Workbook

from qq.showroom.insights_sales import chance, stock_flag
from qq.showroom.reports import add_months, ist_start, ist_today, month_start
from tests.conftest import H
from tests.test_insights import I, data, on_plan
from tests.test_leads import team
from tests.test_quotations import B, quote, runtime_conn

ALL = {f"analytics.{k}": True for k in ("booking_forecast", "demand_stock", "discount_results", "stock_ageing")}
PATHS = ("booking-forecast", "demand-stock", "discount-results", "stock-ageing")
DAY = timedelta(days=1)


async def sql(s, query, *args):
    conn = await runtime_conn(s)
    try:
        await conn.execute(query, *args)
    finally:
        await conn.close()


async def customer(showroom, s, n) -> dict:
    r = await showroom.post(f"{B}/customers", headers=H(s.owner), json={"name": f"C{n}", "phone": f"98220{n:05d}"})
    assert r.status_code == 201, r.text
    return r.json()["data"]


async def quoted(showroom, s, who, status="ISSUED", issued=None, accepted=None, **extra) -> dict:
    """A quotation put straight into a state and time, as if it had happened then."""
    q = await quote(showroom, s.owner, type("X", (), {"customer": who, "std": s.std}), **extra)
    await sql(s, "UPDATE quotations SET status = $1, issued_at = $2, accepted_at = $3 WHERE id = $4", status,
              issued or datetime.now(timezone.utc), accepted, uuid.UUID(q["id"]))
    return q


async def unit(showroom, s, chassis, variant=None, **extra) -> dict:
    r = await showroom.post(f"{B}/inventory", headers=H(s.owner),
                            json={"variant_id": (variant or s.std)["id"], "chassis_number": chassis, **extra})
    assert r.status_code == 201, r.text
    return r.json()["data"]


def test_the_arithmetic():
    # Of ten earlier quotations: two accepted on day 1, two on day 10, six never.
    history = [1.0, 1.0, 10.0, 10.0] + [None] * 6
    assert chance(0, 5, history) == 0.2 and chance(0, 20, history) == 0.4
    assert chance(5, 10, history) == 0.25      # the eight still unanswered on day 5, two of them accepted by day 15
    assert chance(12, 30, history) == 0.0 and chance(0, 30, []) == 0.0
    assert stock_flag(3, 0, 0, False) == "NONE_LEFT" and stock_flag(0, 0, 0, True) is None
    assert stock_flag(9, 2, 4, True) == "RUNNING_OUT"
    assert stock_flag(1, 14, 2, True) == "OVERSTOCKED"
    assert stock_flag(1, 14, 2, False) is None and stock_flag(0, 4, 0, True) is None and stock_flag(5, 6, 2, True) is None


async def test_who_sees_the_views(admin, showroom):
    s = await team(admin, showroom)
    s2 = [s.owner, s.head["tok"]]
    for path in PATHS:
        assert (await showroom.get(f"{I}/{path}", headers=H(s.sp1["tok"]))).status_code == 403
    assert (await showroom.get(f"{I}/discount-results", headers=H(s.head["tok"]))).status_code == 403  # Owner only
    await on_plan(admin, s, {}, price="1500.00")
    for path in PATHS:
        got = await data(showroom, f"{I}/{path}", s.owner)
        assert got["included"] is False and set(got) == {"included", "unlocked_by"}
    await on_plan(admin, s, ALL, price="2000.00")
    for path in PATHS:
        assert (await data(showroom, f"{I}/{path}", s.owner))["included"] is True
        if path != "discount-results":
            got = await data(showroom, f"{I}/{path}", s2[1])
            assert got["included"] is True and "price" not in str(got) and "value" not in str(got)


async def test_expected_bookings(admin, showroom):
    s = await team(admin, showroom)
    await on_plan(admin, s, ALL, price="2000.00")
    at = datetime.now(timezone.utc)
    a, b, c = [await customer(showroom, s, n) for n in range(3)]
    this_month = ist_start(month_start(ist_today()))
    last_month = ist_start(add_months(month_start(ist_today()), -1))
    await quoted(showroom, s, a, "ACCEPTED", this_month, this_month + timedelta(seconds=1))
    await quoted(showroom, s, b, "CANCELLED", this_month, this_month + timedelta(seconds=1))   # cancelled after
    await quoted(showroom, s, c, "ACCEPTED", last_month, last_month + timedelta(hours=1))
    got = await data(showroom, f"{I}/booking-forecast", s.head["tok"])
    assert (got["booked"], got["last_month"], got["likely"], got["expected"]) == (1, 1, None, None)  # too little history

    # Twenty earlier quotations, all accepted within seconds of being 1 second old: an open one is sure to follow.
    old = await customer(showroom, s, 3)
    q = await quoted(showroom, s, old, "ACCEPTED", at - 60 * DAY, at - 60 * DAY + timedelta(minutes=1))
    for i in range(19):
        await sql(s, "INSERT INTO quotations (id, quotation_number, customer_id, created_by_membership_id, status, "
                     "issued_at, accepted_at) SELECT gen_random_uuid(), $1, customer_id, created_by_membership_id, status,"
                     " issued_at, accepted_at FROM quotations WHERE id = $2", f"OLD-{i}", uuid.UUID(q["id"]))
    d, e, f = [await customer(showroom, s, n) for n in range(4, 7)]
    fresh = at + timedelta(seconds=50)
    await quoted(showroom, s, d, "ISSUED", fresh)
    await quoted(showroom, s, d, "SENT", fresh)                       # the same customer counts once
    await quoted(showroom, s, e, "ISSUED", at - 40 * DAY)             # nobody ever accepted one this old
    await quoted(showroom, s, f, "ISSUED", at - 2 * DAY)
    await quoted(showroom, s, f, "ACCEPTED", at - 1 * DAY, at - 1 * DAY)  # chose another: no longer open
    got = await data(showroom, f"{I}/booking-forecast", s.owner)
    assert got["history"] >= 20 and got["open_customers"] == 2
    left = ist_start(add_months(month_start(ist_today()), 1)) - at
    if left > timedelta(minutes=5):
        assert got["likely"] == 1 and got["expected"] == got["booked"] + 1


async def test_demand_and_stock(admin, showroom):
    s = await team(admin, showroom)
    await on_plan(admin, s, ALL, price="2000.00")
    a, b = await customer(showroom, s, 1), await customer(showroom, s, 2)
    await quoted(showroom, s, a)
    await quoted(showroom, s, a)                                                      # the same customer again
    await quoted(showroom, s, b, compare_variant_id=s.dlx["id"])
    gone = await quoted(showroom, s, await customer(showroom, s, 3), "CANCELLED")
    old = await quoted(showroom, s, await customer(showroom, s, 4))
    await sql(s, "UPDATE quotations SET created_at = now() - interval '40 days' WHERE id = $1", uuid.UUID(old["id"]))
    await unit(showroom, s, "AV1")
    held = await unit(showroom, s, "AV2")
    await showroom.post(f"{B}/inventory/{held['id']}/reserve", headers=H(s.owner), json={})
    got = await data(showroom, f"{I}/demand-stock", s.owner)
    assert gone and [(r["variant_id"], r["quoted"], r["available"], r["flag"]) for r in got["rows"]] == [
        (s.std["id"], 2, 1, None), (s.dlx["id"], 1, 0, "NONE_LEFT")]
    assert got["rows"][0]["vehicle"] == "Velo Sprint 125 Standard" and got["more"] == 0


async def test_discounts_and_results(admin, showroom):
    s = await team(admin, showroom)
    await on_plan(admin, s, ALL, price="2000.00")
    c, at = await customer(showroom, s, 1), datetime.now(timezone.utc)
    amount = lambda v: {"type": "AMOUNT", "value": v}  # noqa: E731
    # The government's discount isn't the showroom's.
    await quoted(showroom, s, c, "ACCEPTED", at, at, government_discount=amount("9000"))
    await quoted(showroom, s, c, "REJECTED")
    await quoted(showroom, s, c, "ISSUED", company_discount=amount("2000"))
    await quoted(showroom, s, c, "ACCEPTED", at, at, company_discount=amount("2000.01"))
    await quoted(showroom, s, c, "CANCELLED", at, at, offer_id=s.offer["id"], company_discount=amount("1000.01"))  # 4,000 + 1,000.01
    await quoted(showroom, s, c, "ACCEPTED", at - 100 * DAY, at)                      # issued before the period
    got = await data(showroom, f"{I}/discount-results", s.owner)
    assert [(b["band"], b["issued"], b["accepted"], b["waiting"], b["acceptance"]) for b in got["bands"]] == [
        ("NONE", 2, 1, 0, 50.0), ("UP_TO_2000", 1, 0, 1, 0.0), ("UP_TO_5000", 1, 1, 0, 100.0), ("OVER_5000", 1, 0, 0, 0.0)]
    assert (got["issued"], got["accepted"]) == (5, 2)
    empty = await data(showroom, f"{I}/discount-results?from=2020-01-01&to=2020-02-01", s.owner)
    assert empty["issued"] == 0 and empty["bands"][0]["acceptance"] is None


async def test_ageing_stock_and_marking_sold(admin, showroom):
    s = await team(admin, showroom)
    await on_plan(admin, s, ALL, price="2000.00")
    ago = lambda n: str(ist_today() - timedelta(days=n))  # noqa: E731
    units = [await unit(showroom, s, f"AGE{n}", arrived_on=ago(n)) for n in (0, 30, 31, 90, 91)]
    unknown = await unit(showroom, s, "NODATE")
    assert unknown["arrived_on"] is None
    r = await showroom.post(f"{B}/inventory", headers=H(s.owner), json={
        "variant_id": s.std["id"], "chassis_number": "SOON", "arrived_on": ago(-1)})
    assert r.status_code == 422
    got = await data(showroom, f"{I}/stock-ageing", s.head["tok"])
    assert [(a["age"], a["units"]) for a in got["ages"]] == [("DAYS_30", 2), ("DAYS_60", 1), ("DAYS_90", 1), ("OVER_90", 1)]
    assert (got["units"], got["missing"]) == (6, 1)
    assert [(u["chassis_number"], u["days"]) for u in got["oldest"]][:2] == [("AGE91", 91), ("AGE90", 90)]

    # Correcting a unit fills in the missing date.
    r = await showroom.put(f"{B}/inventory/{unknown['id']}", headers=H(s.owner), json={
        "variant_id": s.std["id"], "chassis_number": "NODATE", "arrived_on": ago(5)})
    assert r.status_code == 200 and r.json()["data"]["arrived_on"] == ago(5)
    # Sold units leave the ageing list. Only managers sell, once; a mistake can be undone.
    url = f"{B}/inventory/{units[4]['id']}"
    assert (await showroom.post(f"{url}/sell", headers=H(s.sp1["tok"]))).status_code == 403
    assert (await showroom.post(f"{url}/unsell", headers=H(s.owner))).status_code == 409
    await showroom.post(f"{url}/reserve", headers=H(s.sp1["tok"]), json={})
    r = await showroom.post(f"{url}/sell", headers=H(s.head["tok"]))
    assert r.status_code == 200 and r.json()["data"]["status"] == "SOLD" and r.json()["data"]["sold_at"]
    assert (await showroom.post(f"{url}/sell", headers=H(s.owner))).status_code == 409
    assert (await showroom.post(f"{url}/reserve", headers=H(s.owner), json={})).status_code == 409
    got = await data(showroom, f"{I}/stock-ageing", s.owner)
    assert (got["units"], got["missing"], got["ages"][3]["units"]) == (5, 0, 0)
    r = await showroom.post(f"{url}/unsell", headers=H(s.owner))
    back = r.json()["data"]
    assert (back["status"], back["sold_at"], back["reserved_at"], back["arrived_on"]) == ("AVAILABLE", None, None, ago(91))
    assert (await showroom.post(f"{B}/inventory/{uuid.uuid4()}/sell", headers=H(s.owner))).status_code == 404


async def test_import_reads_arrival_dates(admin, showroom):
    s = await team(admin, showroom)
    v = "Velo Sprint 125 Standard"
    text = ("Vehicle,Chassis number,Arrived on\n" + f"{v},D1,05/11/2025\n{v},D2,5-Nov-2025\n{v},D3,2025-11-05\n{v},D4,\n"
            f"{v},D55,31/02/2025\n{v},D66,12/25/2025\n{v},D77,05/11/2099\n").replace(",D", ",DDD")
    up = lambda d, name: showroom.post(f"{B}/inventory/import", headers=H(s.owner), files={"file": (name, d, "x/y")})  # noqa: E731
    rows = (await up(text.encode(), "s.csv")).json()["data"]["rows"]
    assert [r["arrived_on"] for r in rows[:4]] == ["2025-11-05"] * 3 + [None]
    assert [r["ok"] for r in rows] == [True] * 4 + [False] * 3
    assert "isn't clear" in rows[4]["problem"] and "isn't clear" in rows[5]["problem"] and "future" in rows[6]["problem"]
    wb = Workbook()
    wb.active.append(["Vehicle", "Chassis number", "Date received"])
    wb.active.append([v, "XLS001", datetime(2025, 11, 5)])  # a real Excel date
    out = io.BytesIO()
    wb.save(out)
    assert (await up(out.getvalue(), "s.xlsx")).status_code == 200
    units = (await showroom.get(f"{B}/inventory", headers=H(s.owner))).json()["data"]["items"]
    assert {u["chassis_number"]: u["arrived_on"] for u in units}["XLS001"] == "2025-11-05"


async def test_performance_adds_contact_speed_and_follow_ups_only_with_the_plan(admin, showroom):
    s = await team(admin, showroom)
    await on_plan(admin, s, {"analytics.performance_comparison": True}, price="1800.00")
    q = await quote(showroom, s.owner, s)
    row = lambda got: next(r for r in got["rows"] if r["leads"])  # noqa: E731
    assert q["lead"]["created"]
    got = row(await data(showroom, f"{I}/team-comparison", s.owner))
    assert (got["median_minutes"], got["on_time_share"], got["follow_ups_due"]) == (None, None, 0)
    await on_plan(admin, s, {"analytics.performance_comparison": True, "analytics.response_time": True,
                             "analytics.followup_effectiveness": True}, price="2000.00")
    r = await showroom.post(f"{B}/follow-ups", headers=H(s.owner), json={
        "lead_id": q["lead"]["id"], "type": "CALL",
        "scheduled_at": (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat()})
    assert r.status_code == 201, r.text
    f = r.json()["data"]
    await showroom.post(f"{B}/follow-ups/{f['id']}/complete", headers=H(s.owner), json={"outcome": "Spoke"})
    got = row(await data(showroom, f"{I}/team-comparison", s.head["tok"]))
    assert (got["median_minutes"], got["on_time_share"], got["follow_ups_due"]) == (0, 100.0, 1)
