"""Ignored leads: the Head of Sales is told after 2 days, the Owner after 4, once each, and nothing else changes."""
import asyncio
import uuid
from datetime import datetime, timedelta, timezone

from qq.jobs import escalation, reminders
from qq.jobs.reminders import ReminderSettings
from qq.jobs.reminders import run_once as remind
from qq.security import now
from qq.showroom.tenant_db import session_for
from scripts.seed_plans import seed
from tests.conftest import H
from tests.test_insights import QUIET, N, I, data, follow_up, move, on_plan, owner_conn, sql
from tests.test_leads import L, new_lead, team
from tests.test_messaging import key
from tests.test_onboarding import A
from tests.test_quotations import B, quote
from tests.test_team_and_plans import join

ON = {"leads.auto_escalation": True}
CFG = ReminderSettings(QUIET_DIGEST_HOUR=0)
DAY = timedelta(days=1)


async def alerts(client, token) -> list[str]:
    items = (await data(client, f"{N}?limit=100", token))["items"]
    return sorted(n["title"] for n in items if n["type"] == "LEAD_ESCALATED")


async def ignored_for(s, lead, days) -> None:
    """Moves everything that has happened on the lead back in time."""
    by = timedelta(days=days)
    await sql(s, "UPDATE leads SET last_activity_at = last_activity_at - $1::interval WHERE id = $2", by, uuid.UUID(lead["id"]))
    await sql(s, "UPDATE crm_activity SET created_at = created_at - $1::interval WHERE lead_id = $2", by, uuid.UUID(lead["id"]))
    await sql(s, """UPDATE crm_activity SET details = jsonb_set(details, '{since}', to_jsonb(
        (details->>'since')::timestamptz - $1::interval)) WHERE lead_id = $2 AND details ? 'since'""", by, uuid.UUID(lead["id"]))


def ago(days: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


async def send(client, s, method, url, body, code=200, **headers) -> dict:
    r = await client.request(method, url, headers={**H(s.owner), **headers}, json=body)
    assert r.status_code == code, r.text
    return r.json()["data"]


async def assigned_lead(client, s, days=0.0) -> dict:
    lead = await new_lead(client, s.owner, s.customer["id"], assigned_to=s.sp1["mid"])
    if days:
        await ignored_for(s, lead, days)
    return lead


async def waits(s) -> dict[str, float]:
    """How long each ignored lead has waited, in days, as the job sees it."""
    async with await session_for(uuid.UUID(s.tenant["id"])) as db:
        at = now()
        return {str(lead.id): round((at - began).total_seconds() / 86400, 1)
                for lead, _, _, began, _ in await escalation._ignored(db, at)}


async def test_head_of_sales_after_two_days_and_owner_after_four(admin, showroom):
    s = await team(admin, showroom)
    await on_plan(admin, s, ON)
    cid, name = s.customer["id"], s.customer["name"]
    lead = await new_lead(showroom, s.owner, cid, assigned_to=s.sp1["mid"])
    before = await data(showroom, f"{L}/{lead['id']}", s.owner)
    await ignored_for(s, lead, 1.9)
    await remind(CFG)
    assert await alerts(showroom, s.head["tok"]) == []

    await ignored_for(s, lead, 0.2)
    await asyncio.gather(remind(CFG), remind(CFG))
    await remind(CFG)
    assert await alerts(showroom, s.head["tok"]) == [f"{name} has been ignored for 2 days"]
    assert await alerts(showroom, s.owner) == [] and await alerts(showroom, s.sp1["tok"]) == []

    await ignored_for(s, lead, 2)
    await remind(CFG)
    await remind(CFG)
    assert await alerts(showroom, s.owner) == [f"{name} has been ignored for 4 days"]
    assert len(await alerts(showroom, s.head["tok"])) == 1
    # It only tells people: the lead itself is untouched, and its history says who was told.
    after = await data(showroom, f"{L}/{lead['id']}", s.owner)
    assert {k: v for k, v in after.items() if k != "last_activity_at"} == \
        {k: v for k, v in before.items() if k != "last_activity_at"}
    history = await data(showroom, f"{L}/{lead['id']}/activity", s.owner)
    assert [(e["details"]["to"], e["actor"]) for e in history if e["action"] == "LEAD_ESCALATED"] == [
        ("HEAD_OF_SALES", None), ("OWNER", None)]

    # Once someone acts, the time starts again.
    await move(showroom, s.owner, lead, "CONTACTED")
    await remind(CFG)
    assert len(await alerts(showroom, s.head["tok"])) == 1
    await ignored_for(s, lead, 2.5)
    await remind(CFG)
    assert len(await alerts(showroom, s.head["tok"])) == 2 and len(await alerts(showroom, s.owner)) == 1


async def test_planned_work_closed_leads_and_the_plan(admin, showroom):
    s = await team(admin, showroom)
    await on_plan(admin, s, {})
    cid = s.customer["id"]
    planned, missed, long_missed, cancelled, closed, nobodys = [
        await new_lead(showroom, s.owner, cid, **({"assigned_to": s.sp1["mid"]} if i < 5 else {})) for i in range(6)]
    await follow_up(showroom, s, planned, -3 * DAY)
    await follow_up(showroom, s, missed, 1 * DAY)          # the call was due yesterday: not ignored for long yet
    await follow_up(showroom, s, long_missed, 3 * DAY)
    dropped = await follow_up(showroom, s, cancelled, -3 * DAY)
    await move(showroom, s.owner, closed, "LOST")
    for lead in (planned, missed, long_missed, cancelled, closed, nobodys):
        await ignored_for(s, lead, 10)
    r = await showroom.post(f"{B}/follow-ups/{dropped}/cancel", headers=H(s.owner), json={})
    assert r.status_code == 200                            # someone looked at it just now
    await remind(CFG)
    assert await alerts(showroom, s.head["tok"]) == []      # not in this plan
    assert "escalation_days" not in await data(showroom, f"{I}/quiet-leads", s.owner)

    await on_plan(admin, s, ON, price="2000.00")
    await remind(CFG)
    items = (await data(showroom, f"{N}?limit=100", s.head["tok"]))["items"]
    got = {n["link"]: (n["title"], n["body"]) for n in items if n["type"] == "LEAD_ESCALATED"}
    assert set(got) == {f"/leads/{long_missed['id']}", f"/leads/{nobodys['id']}"}
    assert got[f"/leads/{long_missed['id']}"][0].endswith("ignored for 3 days")
    assert got[f"/leads/{nobodys['id']}"][0].endswith("ignored for 10 days")
    assert got[f"/leads/{nobodys['id']}"][1].startswith("Assigned to nobody.")
    assert len(await alerts(showroom, s.owner)) == 1       # only the one past 4 days
    assert (await data(showroom, f"{I}/quiet-leads", s.owner))["escalation_days"] == {"HEAD_OF_SALES": 2, "OWNER": 4}
    assert "escalation_days" not in await data(showroom, f"{I}/quiet-leads", s.sp1["tok"])


async def test_many_at_once_make_one_alert(admin, showroom):
    s = await team(admin, showroom)
    await on_plan(admin, s, ON)
    for _ in range(6):
        await ignored_for(s, await new_lead(showroom, s.owner, s.customer["id"], assigned_to=s.sp2["mid"]), 3)
    await remind(CFG)
    await remind(CFG)
    assert await alerts(showroom, s.head["tok"]) == ["6 leads have been ignored for 2 days or more"]
    assert await alerts(showroom, s.owner) == []


async def test_deleting_the_customer_removes_the_alerts(admin, showroom):
    s = await team(admin, showroom)
    await on_plan(admin, s, ON)
    await ignored_for(s, await new_lead(showroom, s.owner, s.customer["id"], assigned_to=s.sp1["mid"]), 5)
    await remind(CFG)
    assert len(await alerts(showroom, s.owner)) == 1
    name = s.customer["name"]
    r = await showroom.delete(f"{B}/customers/{s.customer['id']}", headers=H(s.owner))
    assert r.status_code == 200, r.text
    assert name not in str(await data(showroom, f"{N}?limit=100", s.owner))


async def test_what_starts_the_time_again(admin, showroom):
    s = await team(admin, showroom)
    await on_plan(admin, s, ON)
    leads, expected = {}, {}

    async def case(name, wait, before=None, after=None):
        """A new customer's lead, with `before` done on it, left for 10 days, then `after` done now."""
        s.customer = await send(showroom, s, "POST", f"{B}/customers", {"name": name, "phone": f"98765{len(leads):05}"}, 201)
        lead = await assigned_lead(showroom, s)
        made = await before(lead) if before else None
        await ignored_for(s, lead, 10)
        if after:
            await after(lead, made)
        leads[name], expected[name] = lead["id"], wait

    def call(days):
        return lambda lead: follow_up(showroom, s, lead, timedelta(days=days))

    def ride(days, linked=True):
        async def book(lead):
            t = await send(showroom, s, "POST", f"{B}/test-rides", {
                "customer_id": s.customer["id"], "variant_id": s.std["id"], "scheduled_at": ago(days),
                **({"lead_id": lead["id"]} if linked else {})}, 201)
            # ignored_for() moves the lead's own history; a ride without a lead has its own.
            await sql(s, "UPDATE crm_activity SET created_at = created_at - interval '10 days' WHERE subject_id = $1 "
                         "AND lead_id IS NULL", uuid.UUID(t["id"]))
            return t["id"]
        return book

    def then(kind, step, code=200, **body):
        return lambda lead, made: send(showroom, s, "POST", f"{B}/{kind}/{made}/{step}", body, code)

    async def job_marks_missed(lead, made):
        await sql(s, "UPDATE follow_ups SET status = 'MISSED' WHERE id = $1", uuid.UUID(made))

    async def linked_quotation(lead):
        q = await quote(showroom, s.owner, s)
        await send(showroom, s, "POST", f"{L}/{lead['id']}/quotations", {"quotation_id": q["id"]}, 201)
        return q["id"]

    await case("nothing", 10.0)
    await case("call ahead", None, call(-3))
    await case("call overdue", 3.0, call(3))
    await case("call missed, says staff", 3.0, call(3), then("follow-ups", "missed"))
    await case("call missed, says the job", 3.0, call(3), job_marks_missed)
    await case("call done", None, call(3), then("follow-ups", "complete", outcome="Spoke"))
    await case("call cancelled", None, call(-3), then("follow-ups", "cancel"))
    await case("call moved", None, call(3), then("follow-ups", "reschedule", 201, scheduled_at=ago(-3)))
    await case("ride ahead", None, ride(-3))
    await case("ride overdue", 3.0, ride(3))
    await case("ride done", None, ride(3), then("test-rides", "complete", outcome="Liked it"))
    await case("ride cancelled", None, ride(-3), then("test-rides", "cancel", reason="Rain"))
    await case("ride moved", None, ride(3), then("test-rides", "reschedule", scheduled_at=ago(-3)))
    # Booked from the Test rides page, without naming the lead.
    await case("other ride ahead", None, ride(-3, linked=False))
    await case("other ride overdue", 3.0, ride(3, linked=False))
    await case("other ride done", None, ride(3, linked=False), then("test-rides", "complete", outcome="Liked it"))
    await case("other ride cancelled", None, ride(-3, linked=False), then("test-rides", "cancel", reason="Rain"))
    await case("quotation linked", 10.0, linked_quotation)
    await case("quotation issued", None, linked_quotation, lambda lead, q: send(
        showroom, s, "PUT", f"{B}/quotations/{q}/status", {"status": "ISSUED"}))
    got = await waits(s)
    assert {name: got.get(lead) for name, lead in leads.items()} == expected


async def test_sending_a_quotation_is_work_and_the_quiet_list_agrees(admin, showroom):
    s = await team(admin, showroom)
    await on_plan(admin, s, {**ON, **QUIET, "comm.email": True, "comm.email_monthly_messages": 10})
    lead, other = await assigned_lead(showroom, s), await assigned_lead(showroom, s, 10)
    q = await quote(showroom, s.owner, s)
    await send(showroom, s, "POST", f"{L}/{lead['id']}/quotations", {"quotation_id": q["id"]}, 201)
    await send(showroom, s, "PUT", f"{B}/quotations/{q['id']}/status", {"status": "ISSUED"})
    await ignored_for(s, lead, 10)
    await sql(s, "UPDATE quotation_audit_events SET created_at = created_at - interval '5 days'")  # put back below
    assert await waits(s) == {lead["id"]: 5.0, other["id"]: 10.0}
    listed = (await data(showroom, f"{I}/quiet-leads", s.owner))["leads"]
    assert [(x["id"], x["days_quiet"]) for x in listed] == [(other["id"], 10), (lead["id"], 5)]
    # A quotation whose history was altered can't be sent, so its real times come back for that.
    await sql(s, "UPDATE quotation_audit_events SET created_at = created_at + interval '5 days'")
    await send(showroom, s, "POST", f"{B}/quotations/{q['id']}/send-email", {"email": "a@example.com"}, 202, **key())
    await sql(s, "UPDATE quotation_audit_events SET created_at = created_at - interval '5 days'")
    assert await waits(s) == {other["id"]: 10.0}
    assert [x["id"] for x in (await data(showroom, f"{I}/quiet-leads", s.owner))["leads"]] == [other["id"]]


async def test_everyone_in_the_role_is_told_once(admin, showroom):
    s = await team(admin, showroom)
    await on_plan(admin, s, ON)
    owners = [s.owner, (await join(showroom, s.owner, "OWNER"))["access_token"]]
    heads = [s.head["tok"], (await join(showroom, s.owner, "HEAD_OF_SALES"))["access_token"]]
    await assigned_lead(showroom, s, 5)
    await asyncio.gather(*(remind(CFG) for _ in range(4)))
    await remind(CFG)
    one = f"{s.customer['name']} has been ignored for 5 days"
    for token in owners + heads:
        assert await alerts(showroom, token) == [one]

    for _ in range(6):
        await assigned_lead(showroom, s, 5)
    await asyncio.gather(*(remind(CFG) for _ in range(4)))
    await remind(CFG)
    for tokens, days in ((owners, 4), (heads, 2)):
        for token in tokens:
            assert await alerts(showroom, token) == [f"6 leads have been ignored for {days} days or more", one]
    assert await alerts(showroom, s.sp1["tok"]) == []
    # Someone who becomes an Owner later isn't told about waits already reported.
    assert await alerts(showroom, (await join(showroom, s.owner, "OWNER"))["access_token"]) == []


async def test_the_owner_is_told_again_after_a_second_wait(admin, showroom):
    s = await team(admin, showroom)
    await on_plan(admin, s, ON)
    lead = await assigned_lead(showroom, s, 4.1)
    await remind(CFG)
    await move(showroom, s.owner, lead, "CONTACTED")
    await ignored_for(s, lead, 3.9)
    await remind(CFG)
    assert (len(await alerts(showroom, s.head["tok"])), len(await alerts(showroom, s.owner))) == (2, 1)
    await ignored_for(s, lead, 0.2)
    await remind(CFG)
    await remind(CFG)
    assert (len(await alerts(showroom, s.head["tok"])), len(await alerts(showroom, s.owner))) == (2, 2)


async def test_exactly_48_hours_and_five_leads_are_still_named(admin, showroom, monkeypatch):
    s = await team(admin, showroom)
    await on_plan(admin, s, ON)
    leads = [await assigned_lead(showroom, s) for _ in range(5)]
    at = now()
    for lead in leads:
        await sql(s, "UPDATE leads SET last_activity_at = $1 WHERE id = $2", at - 2 * DAY, uuid.UUID(lead["id"]))
        await sql(s, "UPDATE crm_activity SET created_at = $1 WHERE lead_id = $2", at - 2 * DAY, uuid.UUID(lead["id"]))
    monkeypatch.setattr(escalation, "now", lambda: at - timedelta(seconds=1))
    await remind(CFG)
    assert await alerts(showroom, s.head["tok"]) == []
    monkeypatch.setattr(escalation, "now", lambda: at)
    await remind(CFG)
    assert await alerts(showroom, s.head["tok"]) == [f"{s.customer['name']} has been ignored for 2 days"] * 5


async def test_an_action_during_the_pass_waits_and_counts(admin, showroom, monkeypatch):
    """The alert must not be recorded after the action, or the next wait would look already reported."""
    s = await team(admin, showroom)
    await on_plan(admin, s, ON)
    lead = await assigned_lead(showroom, s, 2.5)
    real, acting = escalation.push, []

    async def push(db, **alert):
        if not acting:
            acting.append(asyncio.create_task(move(showroom, s.owner, lead, "CONTACTED")))
            await asyncio.sleep(1)
            assert not acting[0].done()
        return await real(db, **alert)

    monkeypatch.setattr(escalation, "push", push)
    await remind(CFG)
    await acting[0]
    assert len(await alerts(showroom, s.head["tok"])) == 1
    await ignored_for(s, lead, 2.5)
    await remind(CFG)
    assert len(await alerts(showroom, s.head["tok"])) == 2


async def test_a_lead_being_changed_is_left_for_the_next_pass(admin, showroom):
    s = await team(admin, showroom)
    await on_plan(admin, s, ON)
    lead = await assigned_lead(showroom, s, 2.5)
    conn = await owner_conn(s)
    try:
        async with conn.transaction():  # what adding to a lead's history holds until it is saved
            await conn.execute("SELECT 1 FROM leads WHERE id = $1 FOR KEY SHARE", uuid.UUID(lead["id"]))
            await asyncio.wait_for(remind(CFG), 20)
            assert await alerts(showroom, s.head["tok"]) == []
    finally:
        await conn.close()
    await remind(CFG)
    assert len(await alerts(showroom, s.head["tok"])) == 1


async def test_deleting_the_customer_during_the_pass(admin, showroom, monkeypatch):
    s = await team(admin, showroom)
    await on_plan(admin, s, ON)
    await assigned_lead(showroom, s, 2.5)
    real, deleting = escalation.push, []

    async def push(db, **alert):
        if not deleting:
            deleting.append(asyncio.create_task(send(showroom, s, "DELETE", f"{B}/customers/{s.customer['id']}", None)))
            await asyncio.sleep(1)
            assert not deleting[0].done()
        return await real(db, **alert)

    monkeypatch.setattr(escalation, "push", push)
    assert (await remind(CFG)).failed == 0
    await deleting[0]
    for token in (s.owner, s.head["tok"]):
        assert s.customer["name"] not in str(await data(showroom, f"{N}?limit=100", token))
    await remind(CFG)
    assert await alerts(showroom, s.head["tok"]) == []


async def test_only_after_nine_in_india(admin, showroom, monkeypatch):
    s = await team(admin, showroom)
    await on_plan(admin, s, ON)
    await assigned_lead(showroom, s, 3)
    today = datetime.now(timezone.utc).replace(hour=3, minute=29, second=0)  # 08:59 in India
    for at, told in ((today, 0), (today + timedelta(minutes=1), 1)):
        monkeypatch.setattr(reminders, "now", lambda: at)
        await remind(ReminderSettings(QUIET_DIGEST_HOUR=9))
        assert len(await alerts(showroom, s.head["tok"])) == told


async def test_only_while_the_plan_includes_it(admin, showroom):
    s = await team(admin, showroom)
    await seed()
    lead = await assigned_lead(showroom, s, 2.5)           # on the free trial, which has the Advanced features
    await remind(CFG)
    assert len(await alerts(showroom, s.head["tok"])) == 1
    await ignored_for(s, lead, 2)
    await on_plan(admin, s, {}, price="1500.00")
    await remind(CFG)
    await on_plan(admin, s, ON, price="2000.00")
    status = f"{A}/showrooms/{s.tenant['id']}/subscription/status"
    assert (await admin.put(status, headers=H(s.tok), json={"status": "CANCELLED"})).status_code == 200
    await remind(CFG)
    assert await alerts(showroom, s.owner) == []
    assert (await admin.put(status, headers=H(s.tok), json={"status": "ACTIVE"})).status_code == 200
    await remind(CFG)
    assert len(await alerts(showroom, s.owner)) == 1


async def test_a_pass_that_fails_halfway_leaves_nothing(admin, showroom, monkeypatch):
    s = await team(admin, showroom)
    await on_plan(admin, s, ON)
    lead = await assigned_lead(showroom, s, 2.5)

    def stop(*args, **kwargs):
        raise RuntimeError("stopped halfway")

    with monkeypatch.context() as m:
        m.setattr(escalation, "activity", stop)
        assert (await remind(CFG)).failed == 1
    assert await alerts(showroom, s.head["tok"]) == []
    await remind(CFG)
    assert len(await alerts(showroom, s.head["tok"])) == 1
    history = await data(showroom, f"{L}/{lead['id']}/activity", s.owner)
    assert len([e for e in history if e["action"] == "LEAD_ESCALATED"]) == 1


async def test_one_alert_for_many_opens_exactly_those_leads(admin, showroom):
    s = await team(admin, showroom)
    await on_plan(admin, s, ON)
    reported = {(await assigned_lead(showroom, s, 3))["id"] for _ in range(6)}
    await remind(CFG)
    await assigned_lead(showroom, s, 3)                    # reported by itself, later
    await remind(CFG)
    items = (await data(showroom, f"{N}?limit=100", s.head["tok"]))["items"]
    link = next(n["link"] for n in items if n["title"].startswith("6 leads"))
    assert link.startswith("/leads?alert=")

    async def opened(token):
        return {x["id"] for x in (await data(showroom, f"{L}?page_size=50&{link.split('?')[1]}", token))["items"]}

    assert await opened(s.head["tok"]) == reported
    assert await opened(s.sp2["tok"]) == set()             # a salesperson still sees only their own leads
    assert (await showroom.get(f"{L}?alert=x", headers=H(s.owner))).status_code == 422

    # The alert names nobody, so it stays when the customer is deleted; it just no longer leads to them.
    await send(showroom, s, "DELETE", f"{B}/customers/{s.customer['id']}", None)
    assert "6 leads have been ignored for 2 days or more" in await alerts(showroom, s.head["tok"])
    assert await opened(s.head["tok"]) == set()
    history = await data(showroom, f"{L}/{next(iter(reported))}/activity", s.owner)
    assert [e["details"] for e in history if e["action"] == "LEAD_ESCALATED"] == [
        {"to": "HEAD_OF_SALES", "because": "IGNORED"}]
