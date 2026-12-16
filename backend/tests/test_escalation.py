"""Ignored leads: the Head of Sales is told after 2 days, the Owner after 4, once each, and nothing else changes."""
import asyncio
import uuid
from datetime import timedelta

from qq.jobs.reminders import ReminderSettings
from qq.jobs.reminders import run_once as remind
from tests.conftest import H
from tests.test_insights import N, I, data, follow_up, move, on_plan, sql
from tests.test_leads import L, new_lead, team
from tests.test_quotations import B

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
