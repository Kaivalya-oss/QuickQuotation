"""What higher plans add: leads gone quiet, the conversion funnel, the team comparison; and asking for a plan."""
import uuid
from datetime import datetime, timedelta, timezone

from qq.jobs.reminders import ReminderSettings
from qq.jobs.reminders import run_once as remind
from qq.jobs.subscriptions import run_once as bill
from tests.conftest import H
from tests.test_leads import L, new_lead, team
from tests.test_onboarding import A
from tests.test_quotations import B, quote, runtime_conn
from tests.test_team_and_plans import assign, plan

I = f"{B}/insights"
P = "/api/v1/showroom/plans"
N = f"{B}/notifications"
QUIET = {"leads.inactivity_detection": True, "reports.unattended_leads": True}
ANALYTICS = {"analytics.conversion_funnel": True, "analytics.performance_comparison": True}


async def data(client, path, token) -> dict:
    r = await client.get(path, headers=H(token))
    assert r.status_code == 200, r.text
    return r.json()["data"]


async def on_plan(admin, s, features, price="1850.00") -> str:
    code = await plan(admin, s.tok, features, price=price)
    await assign(admin, s.tok, s.tenant["id"], code)
    return code


async def age(s, lead, days, created=False) -> None:
    conn = await runtime_conn(s)
    try:
        column = "created_at" if created else "last_activity_at"
        await conn.execute(f"UPDATE leads SET {column} = now() - $1::interval WHERE id = $2", timedelta(days=days),
                           uuid.UUID(lead["id"]))
    finally:
        await conn.close()


async def move(showroom, token, lead, *statuses) -> None:
    for status in statuses:
        r = await showroom.put(f"{L}/{lead['id']}/status", headers=H(token), json={"to_status": status, "reason": "x"})
        assert r.status_code == 200, r.text


async def test_quiet_leads_for_those_whose_plan_includes_them(admin, showroom):
    s = await team(admin, showroom)
    await on_plan(admin, s, QUIET)
    cid = s.customer["id"]
    quiet = await new_lead(showroom, s.owner, cid, assigned_to=s.sp1["mid"])
    contacted = await new_lead(showroom, s.owner, cid, assigned_to=s.sp2["mid"])
    unassigned = await new_lead(showroom, s.owner, cid)
    fresh = await new_lead(showroom, s.owner, cid, assigned_to=s.sp1["mid"])
    planned = await new_lead(showroom, s.owner, cid, assigned_to=s.sp1["mid"])
    overdue = await new_lead(showroom, s.owner, cid, assigned_to=s.sp1["mid"])
    closed = await new_lead(showroom, s.owner, cid, assigned_to=s.sp1["mid"])
    await move(showroom, s.owner, contacted, "CONTACTED")
    await move(showroom, s.owner, closed, "LOST")
    for lead, offset in ((planned, 3), (overdue, -1)):
        r = await showroom.post(f"{B}/follow-ups", headers=H(s.owner), json={
            "lead_id": lead["id"], "type": "CALL",
            "scheduled_at": (datetime.now(timezone.utc) + timedelta(days=offset)).isoformat()})
        assert r.status_code == 201, r.text
    for lead, days in ((quiet, 9), (contacted, 3), (unassigned, 5), (planned, 9), (overdue, 4), (closed, 9),
                       (fresh, 1)):
        await age(s, lead, days)

    got = await data(showroom, f"{I}/quiet-leads", s.owner)
    # Oldest first. A planned follow-up, recent activity or a closed lead keeps it off; an overdue follow-up doesn't.
    assert [x["id"] for x in got["leads"]] == [quiet["id"], unassigned["id"], overdue["id"], contacted["id"]]
    assert got["included"] and got["count"] == 4 and got["leads"][0]["days_quiet"] == 9
    by = {r["membership_id"]: r for r in got["by_person"]}
    assert by[s.sp1["mid"]]["quiet"] == 2 and by[s.sp1["mid"]]["longest_days"] == 9
    assert by[s.sp2["mid"]]["never_contacted"] == 0 and by[None]["never_contacted"] == 1
    assert (await data(showroom, f"{I}/quiet-leads?days=7", s.owner))["count"] == 1
    # A Salesperson sees only their own, and no team breakdown; only the Owner gets money.
    mine = await data(showroom, f"{I}/quiet-leads", s.sp2["tok"])
    assert [x["id"] for x in mine["leads"]] == [contacted["id"]] and "by_person" not in mine
    assert "open_quotation_value" not in await data(showroom, f"{I}/quiet-leads", s.head["tok"])

    # Told once a day: each person their own number, managers the showroom's.
    cfg = ReminderSettings(QUIET_DIGEST_HOUR=0)
    await remind(cfg)
    await remind(cfg)

    async def alerts(token):
        return [n["title"] for n in (await data(showroom, N, token))["items"] if n["type"] == "LEADS_QUIET"]

    assert await alerts(s.owner) == ["4 leads have gone quiet in the showroom"]
    assert await alerts(s.sp1["tok"]) == ["2 leads have gone quiet"]
    assert await alerts(s.sp2["tok"]) == ["1 lead has gone quiet"]


async def test_without_the_feature_managers_get_a_count_and_never_the_leads(admin, showroom):
    s = await team(admin, showroom)
    await on_plan(admin, s, {}, price="1500.00")
    await plan(admin, s.tok, QUIET, price="1.00")  # the cheapest plan on offer that has it
    lead = await new_lead(showroom, s.owner, s.customer["id"], assigned_to=s.sp1["mid"])
    q = await quote(showroom, s.owner, s)
    assert (await showroom.post(f"{L}/{lead['id']}/quotations", headers=H(s.owner),
                                json={"quotation_id": q["id"]})).status_code == 201
    r = await showroom.put(f"{B}/quotations/{q['id']}/status", headers=H(s.owner), json={"status": "ISSUED"})
    assert r.status_code == 200, r.text
    await age(s, lead, 5)

    owner = await data(showroom, f"{I}/quiet-leads", s.owner)
    assert owner["included"] is False and owner["count"] == 1 and owner["unlocked_by"]
    assert owner["open_quotations"] == 1 and float(owner["open_quotation_value"]) > 0
    assert "leads" not in owner and "by_person" not in owner and s.customer["name"] not in str(owner)
    head = await data(showroom, f"{I}/quiet-leads", s.head["tok"])
    assert head["count"] == 1 and "open_quotation_value" not in head
    assert "count" not in await data(showroom, f"{I}/quiet-leads", s.sp1["tok"])
    for path in ("funnel", "team-comparison"):
        got = await data(showroom, f"{I}/{path}", s.owner)
        assert got["included"] is False and set(got) == {"included", "unlocked_by"}
    await remind(ReminderSettings(QUIET_DIGEST_HOUR=0))
    assert not [n for n in (await data(showroom, N, s.owner))["items"] if n["type"] == "LEADS_QUIET"]


async def test_funnel_and_team_comparison(admin, showroom):
    s = await team(admin, showroom)
    await on_plan(admin, s, ANALYTICS, price="2000.00")
    cid = s.customer["id"]

    async def lead(who, source, *statuses):
        x = await new_lead(showroom, s.owner, cid, assigned_to=who["mid"], source=source)
        await move(showroom, s.owner, x, *statuses)
        return x

    await lead(s.sp1, "Walk-in", "CONTACTED", "TEST_RIDE", "BOOKED")
    await lead(s.sp1, "walk-in ", "BOOKED")                        # skipped steps count as passed
    await lead(s.sp1, "Phone", "CONTACTED", "LOST")
    await lead(s.sp2, "Phone", "LOST")
    await lead(s.sp2, None, "CONTACTED", "TEST_RIDE")
    old = await lead(s.sp2, "Phone", "BOOKED")
    await age(s, old, 100, created=True)                           # in the period before

    got = await data(showroom, f"{I}/funnel", s.owner)
    assert [(x["stage"], x["reached"], x["lost_here"]) for x in got["stages"]] == [
        ("NEW", 5, 1), ("CONTACTED", 4, 1), ("TEST_RIDE", 3, 0), ("BOOKED", 2, 0)]
    assert (got["leads"], got["booked"], got["lost"], got["open"], got["conversion"]) == (5, 2, 2, 1, 40.0)
    assert got["previous"]["leads"] == 1 and got["previous"]["conversion"] == 100.0
    assert [(x["source"], x["leads"], x["booked"]) for x in got["sources"]] == [
        ("Phone", 2, 0), ("Walk-In", 2, 2), (None, 1, 0)]

    got = await data(showroom, f"{I}/team-comparison", s.head["tok"])
    rows = {r["membership_id"]: r for r in got["rows"]}
    assert got["rows"][0]["membership_id"] == s.sp1["mid"]         # best conversion first
    assert (rows[s.sp1["mid"]]["leads"], rows[s.sp1["mid"]]["conversion"]) == (3, 66.7)
    assert rows[s.sp2["mid"]]["conversion"] == 0.0 and rows[s.sp2["mid"]]["previous_conversion"] == 100.0
    assert got["showroom"]["conversion"] == 40.0 and "price" not in str(got) and "value" not in str(got)
    for path in ("funnel", "team-comparison"):                     # managers only
        assert (await showroom.get(f"{I}/{path}", headers=H(s.sp1["tok"]))).status_code == 403
    empty = await data(showroom, f"{I}/funnel?from=2020-01-01&to=2020-02-01", s.owner)
    assert empty["leads"] == 0 and empty["conversion"] is None


async def test_owner_asks_for_a_plan_and_the_admin_decides(admin, showroom):
    s = await team(admin, showroom)
    basic = await on_plan(admin, s, {}, price="1500.00")
    better = await plan(admin, s.tok, {**QUIET, "leads.auto_escalation": True}, price="1850.00")
    view = await data(showroom, P, s.owner)
    assert view["current_plan"] == basic and view["paid"] and view["request"] is None
    offered = {p["code"]: p for p in view["plans"]}
    assert offered[better]["values"]["leads.inactivity_detection"] is True
    assert offered[basic]["values"]["leads.inactivity_detection"] is False
    assert offered[basic]["values"]["quotations.core"] is True
    # Promised but unbuilt features are marked, so nobody is sold something that isn't there.
    assert {f["key"] for f in view["features"] if not f["available"]} >= {"leads.auto_escalation"}
    assert (await showroom.get(P, headers=H(s.head["tok"]))).status_code == 403

    ask = f"{P}/requests"
    assert (await showroom.post(ask, headers=H(s.head["tok"]), json={"plan_code": better})).status_code == 403
    assert (await showroom.post(ask, headers=H(s.owner), json={"plan_code": basic})).status_code == 409
    assert (await showroom.post(ask, headers=H(s.owner), json={"plan_code": "NOPE"})).status_code == 404
    first = (await showroom.post(ask, headers=H(s.owner), json={"plan_code": better})).json()["data"]
    assert (await showroom.post(ask, headers=H(s.owner), json={"plan_code": better})).status_code == 409
    assert (await showroom.post(f"{ask}/{first['id']}/withdraw", headers=H(s.owner))).status_code == 200
    assert (await admin.post(f"{A}/plan-requests/{first['id']}/approve", headers=H(s.tok))).status_code == 409

    second = (await showroom.post(ask, headers=H(s.owner), json={"plan_code": better, "note": "Call me"})).json()["data"]
    r = await admin.post(f"{A}/plan-requests/{second['id']}/reject", headers=H(s.tok), json={"reason": "Pay first"})
    assert r.status_code == 200
    assert (await data(showroom, P, s.owner))["request"]["decided_reason"] == "Pay first"

    # Also possible once the showroom is read-only, which is when it matters most.
    r = await admin.put(f"{A}/showrooms/{s.tenant['id']}/subscription/status", headers=H(s.tok),
                        json={"status": "CANCELLED"})
    assert r.status_code == 200
    third = (await showroom.post(ask, headers=H(s.owner), json={"plan_code": better})).json()["data"]
    waiting = (await admin.get(f"{A}/plan-requests", headers=H(s.tok))).json()["data"]
    assert [(w["id"], w["from_plan"], w["to_plan"]) for w in waiting] == [(third["id"], basic, better)]
    assert (await admin.post(f"{A}/plan-requests/{third['id']}/approve", headers=H(s.tok))).status_code == 200
    view = await data(showroom, P, s.owner)
    assert view["current_plan"] == better and view["request"]["status"] == "APPROVED"
    await bill()
    kinds = [n["type"] for n in (await data(showroom, N, s.owner))["items"] if "PLAN" in n["type"]]
    assert sorted(kinds) == ["BILLING_PLAN_APPROVED", "BILLING_PLAN_REJECTED"]


async def test_another_showrooms_request_cannot_be_withdrawn(admin, showroom):
    s = await team(admin, showroom)
    code = await plan(admin, s.tok, {}, price="1500.00")
    mine = (await showroom.post(f"{P}/requests", headers=H(s.owner), json={"plan_code": code})).json()["data"]
    other = await team(admin, showroom, s.tok)
    r = await showroom.post(f"{P}/requests/{mine['id']}/withdraw", headers=H(other.owner))
    assert r.status_code == 404
