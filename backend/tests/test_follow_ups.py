"""Follow-ups: scheduling rights, completion with outcome and next action, cancellation, rescheduling that keeps
history, missed handling, transitions and concurrency."""
import asyncio
from datetime import datetime, timedelta, timezone

from tests.conftest import H
from tests.test_leads import L, new_lead, team
from tests.test_quotations import B

F = f"{B}/follow-ups"


def at(hours: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()


async def schedule(showroom, token, lead_id, hours=24, **extra):
    r = await showroom.post(F, headers=H(token), json={"lead_id": lead_id, "scheduled_at": at(hours), "type": "CALL",
                                                       **extra})
    assert r.status_code == 201, r.text
    return r.json()["data"]


async def lead_for(showroom, s, person):
    return await new_lead(showroom, s.owner, s.customer["id"], assigned_to=person["mid"])


async def test_scheduling_rights_follow_lead_scope(admin, showroom):
    s = await team(admin, showroom)
    mine, theirs = await lead_for(showroom, s, s.sp1), await lead_for(showroom, s, s.sp2)
    f = await schedule(showroom, s.sp1["tok"], mine["id"])
    assert f["assigned_to"] == s.sp1["mid"] and f["status"] == "SCHEDULED" and not f["overdue"]
    # Not on someone else's lead, and not for someone else.
    r = await showroom.post(F, headers=H(s.sp1["tok"]), json={"lead_id": theirs["id"], "scheduled_at": at(1),
                                                              "type": "CALL"})
    assert r.status_code == 404
    r = await showroom.post(F, headers=H(s.sp1["tok"]), json={"lead_id": mine["id"], "scheduled_at": at(1),
                                                              "type": "CALL", "assigned_to": s.sp2["mid"]})
    assert r.status_code == 403
    # Managers can schedule for anyone; the default assignee is the lead's.
    g = await schedule(showroom, s.head["tok"], theirs["id"])
    assert g["assigned_to"] == s.sp2["mid"]
    assert (await showroom.get(f"{F}/{g['id']}", headers=H(s.sp1["tok"]))).status_code == 404
    seen = {x["id"] for x in (await showroom.get(F, headers=H(s.sp1["tok"]))).json()["data"]["items"]}
    assert seen == {f["id"]}
    assert {x["id"] for x in (await showroom.get(F, headers=H(s.owner))).json()["data"]["items"]} == {f["id"], g["id"]}
    # Times need a timezone; types are validated.
    r = await showroom.post(F, headers=H(s.owner), json={"lead_id": mine["id"], "type": "CALL",
                                                         "scheduled_at": "2030-01-01T10:00:00"})
    assert r.status_code == 422
    r = await showroom.post(F, headers=H(s.owner), json={"lead_id": mine["id"], "scheduled_at": at(1), "type": "SMS"})
    assert r.status_code == 422


async def test_complete_with_outcome_and_next_follow_up(admin, showroom):
    s = await team(admin, showroom)
    lead = await lead_for(showroom, s, s.sp1)
    f = await schedule(showroom, s.sp1["tok"], lead["id"])
    assert (await showroom.post(f"{F}/{f['id']}/complete", headers=H(s.sp1["tok"]), json={})).status_code == 422
    r = await showroom.post(f"{F}/{f['id']}/complete", headers=H(s.sp1["tok"]), json={
        "outcome": "Interested, wants a test ride", "next_action": "Book a test ride",
        "next_follow_up": {"scheduled_at": at(48), "type": "VISIT"}})
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["status"] == "COMPLETED" and data["outcome"].startswith("Interested")
    assert data["next_follow_up"]["type"] == "VISIT" and data["next_follow_up"]["assigned_to"] == s.sp1["mid"]
    # Another Salesperson can't touch it; finished follow-ups can't change again.
    r = await showroom.post(f"{F}/{data['next_follow_up']['id']}/cancel", headers=H(s.sp2["tok"]), json={})
    assert r.status_code == 404
    r = await showroom.post(f"{F}/{f['id']}/cancel", headers=H(s.sp1["tok"]), json={})
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_TRANSITION"
    actions = [a["action"] for a in (await showroom.get(f"{L}/{lead['id']}/activity", headers=H(s.owner))).json()["data"]]
    assert actions[-3:] == ["FOLLOW_UP_SCHEDULED", "FOLLOW_UP_COMPLETED", "FOLLOW_UP_SCHEDULED"]


async def test_rescheduling_keeps_the_original_and_its_history(admin, showroom):
    s = await team(admin, showroom)
    lead = await lead_for(showroom, s, s.sp1)
    first = await schedule(showroom, s.sp1["tok"], lead["id"], hours=2, notes="Ask about finance")
    r = await showroom.post(f"{F}/{first['id']}/reschedule", headers=H(s.sp1["tok"]),
                            json={"scheduled_at": at(26), "reason": "Customer travelling"})
    assert r.status_code == 201
    second = r.json()["data"]["follow_up"]
    r = await showroom.post(f"{F}/{second['id']}/reschedule", headers=H(s.sp1["tok"]), json={"scheduled_at": at(50)})
    third = r.json()["data"]["follow_up"]

    old = (await showroom.get(f"{F}/{first['id']}", headers=H(s.owner))).json()["data"]
    assert old["status"] == "RESCHEDULED" and old["scheduled_at"] == first["scheduled_at"]  # time not overwritten
    assert old["rescheduled_to"] == second["id"] and old["closed_reason"] == "Customer travelling"
    assert third["rescheduled_from"] == second["id"] and third["notes"] == "Ask about finance"
    hist = (await showroom.get(f"{F}/{third['id']}/history", headers=H(s.owner))).json()["data"]
    assert hist["chain"] == [first["id"], second["id"], third["id"]]
    assert [e["action"] for e in hist["events"]].count("FOLLOW_UP_RESCHEDULED") == 2
    assert len((await showroom.get(f"{F}?lead_id={lead['id']}", headers=H(s.owner))).json()["data"]["items"]) == 3


async def test_overdue_and_missed(admin, showroom):
    s = await team(admin, showroom)
    lead = await lead_for(showroom, s, s.sp1)
    late = await schedule(showroom, s.sp1["tok"], lead["id"], hours=-2)
    soon = await schedule(showroom, s.sp1["tok"], lead["id"], hours=3)
    assert late["overdue"] and not soon["overdue"]
    overdue = (await showroom.get(f"{F}?due=overdue", headers=H(s.sp1["tok"]))).json()["data"]["items"]
    assert [x["id"] for x in overdue] == [late["id"]]
    r = await showroom.post(f"{F}/{soon['id']}/missed", headers=H(s.sp1["tok"]), json={})
    assert r.status_code == 409 and r.json()["error"]["code"] == "NOT_YET_DUE"
    r = await showroom.post(f"{F}/{late['id']}/missed", headers=H(s.sp1["tok"]), json={"reason": "No answer"})
    assert r.status_code == 200 and r.json()["data"]["status"] == "MISSED" and not r.json()["data"]["overdue"]


async def test_closed_leads_take_no_new_follow_ups(admin, showroom):
    s = await team(admin, showroom)
    lead = await lead_for(showroom, s, s.sp1)
    f = await schedule(showroom, s.sp1["tok"], lead["id"])
    await showroom.put(f"{L}/{lead['id']}/status", headers=H(s.owner), json={"to_status": "LOST"})
    r = await showroom.post(F, headers=H(s.sp1["tok"]), json={"lead_id": lead["id"], "scheduled_at": at(1),
                                                              "type": "CALL"})
    assert r.status_code == 409
    assert (await showroom.post(f"{F}/{f['id']}/reschedule", headers=H(s.sp1["tok"]),
                                json={"scheduled_at": at(5)})).status_code == 409
    # Existing ones can still be closed out.
    assert (await showroom.post(f"{F}/{f['id']}/cancel", headers=H(s.sp1["tok"]), json={})).status_code == 200


async def test_concurrent_and_stale_follow_up_changes(admin, showroom):
    s = await team(admin, showroom)
    lead = await lead_for(showroom, s, s.sp1)
    f = await schedule(showroom, s.sp1["tok"], lead["id"])
    results = await asyncio.gather(
        showroom.post(f"{F}/{f['id']}/complete", headers=H(s.sp1["tok"]), json={"outcome": "Spoke"}),
        showroom.post(f"{F}/{f['id']}/cancel", headers=H(s.owner), json={}),
        showroom.post(f"{F}/{f['id']}/reschedule", headers=H(s.head["tok"]), json={"scheduled_at": at(9)}))
    codes = sorted(r.status_code for r in results)
    # One wins; the others are refused, as closed or as based on an old version.
    assert codes[0] in (200, 201) and all(c in (409, 412) for c in codes[1:])
    g = await schedule(showroom, s.sp1["tok"], lead["id"])
    r = await showroom.post(f"{F}/{g['id']}/cancel", headers={**H(s.sp1["tok"]), "If-Match": '"7"'}, json={})
    assert r.status_code == 412


async def test_follow_ups_say_who_they_are_with(admin, showroom):
    """A Salesperson given a follow-up on someone else's lead can't open the lead, so the follow-up itself, its
    list and its alert carry the customer's name."""
    s = await team(admin, showroom)
    theirs = await lead_for(showroom, s, s.sp2)
    f = await schedule(showroom, s.head["tok"], theirs["id"], assigned_to=s.sp1["mid"])
    card = {"id": s.customer["id"], "name": s.customer["name"], "phone": s.customer["phone"], "deleted": False}
    assert f["customer"] == card
    assert (await showroom.get(f"{L}/{theirs['id']}", headers=H(s.sp1["tok"]))).status_code == 404
    assert (await showroom.get(f"{F}/{f['id']}", headers=H(s.sp1["tok"]))).json()["data"]["customer"] == card
    items = (await showroom.get(F, headers=H(s.sp1["tok"]))).json()["data"]["items"]
    assert [x["customer"] for x in items] == [card]
    alert = (await showroom.get("/api/v1/notifications", headers=H(s.sp1["tok"]))).json()["data"]["items"]
    assert any(n["type"] == "FOLLOW_UP_ASSIGNED" and n["body"].startswith(s.customer["name"] + ", ") for n in alert)
