"""In-app notifications: assignment events, reminder job idempotency, per-member inboxes, showroom isolation."""
import asyncio

from qq.jobs.reminders import ReminderSettings, run_once
from tests.conftest import H
from tests.test_follow_ups import F, at, schedule
from tests.test_leads import L, new_lead, team
from tests.test_onboarding import A
from tests.test_team_and_plans import S
from tests.test_test_rides import T, ride

N = "/api/v1/notifications"


async def inbox(showroom, person) -> list:
    return (await showroom.get(N, headers=H(person["tok"] if isinstance(person, dict) else person))).json()["data"]["items"]


def types(items) -> list:
    return sorted(n["type"] for n in items)


async def test_assignment_notifies_the_assignee_but_not_the_actor(admin, showroom):
    s = await team(admin, showroom)
    lead = await new_lead(showroom, s.owner, s.customer["id"], assigned_to=s.sp1["mid"])
    assert types(await inbox(showroom, s.sp1)) == ["LEAD_ASSIGNED"]
    await showroom.put(f"{L}/{lead['id']}/assign", headers=H(s.head["tok"]), json={"assigned_to": s.sp2["mid"]})
    assert types(await inbox(showroom, s.sp2)) == ["LEAD_ASSIGNED"]
    # The previous assignee is told it moved off their list; the actors are told nothing.
    assert types(await inbox(showroom, s.sp1)) == ["LEAD_ASSIGNED", "LEAD_REASSIGNED"]
    assert await inbox(showroom, s.owner) == [] and await inbox(showroom, s.head) == []
    # Creating your own lead, or scheduling your own follow-up, notifies nobody.
    own_customer = (await showroom.post("/api/v1/customers", headers=H(s.sp1["tok"]),
                                        json={"name": "Own", "phone": "9844444444"})).json()["data"]
    open_ = await new_lead(showroom, s.sp1["tok"], own_customer["id"])
    await schedule(showroom, s.sp1["tok"], open_["id"])
    assert types(await inbox(showroom, s.sp1)) == ["LEAD_ASSIGNED", "LEAD_REASSIGNED"]
    # A manager scheduling for someone else does.
    await schedule(showroom, s.head["tok"], open_["id"])
    assert types(await inbox(showroom, s.sp1)) == ["FOLLOW_UP_ASSIGNED", "LEAD_ASSIGNED", "LEAD_REASSIGNED"]


async def test_reminder_job_is_idempotent_and_targets_the_assignee(admin, showroom):
    s = await team(admin, showroom)
    lead = await new_lead(showroom, s.owner, s.customer["id"], assigned_to=s.sp1["mid"])
    soon = await schedule(showroom, s.sp1["tok"], lead["id"], hours=0.5)
    await schedule(showroom, s.sp1["tok"], lead["id"], hours=-1)          # overdue
    await schedule(showroom, s.sp1["tok"], lead["id"], hours=5)           # outside the window
    await ride(showroom, s.sp1["tok"], s, lead_id=lead["id"], scheduled_at=at(0.25))
    first = await run_once()
    assert first.created == 3 and first.failed == 0
    again = await asyncio.gather(run_once(), run_once())                  # repeated and concurrent passes
    assert sum(r.created for r in again) == 0
    sp1 = await inbox(showroom, s.sp1)
    assert types(sp1) == ["FOLLOW_UP_OVERDUE", "FOLLOW_UP_UPCOMING", "LEAD_ASSIGNED", "TEST_RIDE_UPCOMING"]
    assert await inbox(showroom, s.sp2) == []
    # Rescheduling creates a new follow-up, which gets its own reminder.
    r = await showroom.post(f"{F}/{soon['id']}/reschedule", headers=H(s.sp1["tok"]), json={"scheduled_at": at(0.75)})
    assert r.status_code == 201
    assert (await run_once()).created == 1


async def test_no_reminders_for_deactivated_members_or_suspended_showrooms(admin, showroom):
    s = await team(admin, showroom)
    lead = await new_lead(showroom, s.owner, s.customer["id"], assigned_to=s.sp1["mid"])
    await schedule(showroom, s.sp1["tok"], lead["id"], hours=0.5)
    await showroom.post(f"{S}/tenants/current/members/{s.sp1['mid']}/deactivate", headers=H(s.owner))
    assert (await run_once()).created == 0
    await showroom.post(f"{S}/tenants/current/members/{s.sp1['mid']}/reactivate", headers=H(s.owner))
    await admin.post(f"{A}/showrooms/{s.tenant['id']}/suspend", headers=H(s.tok), json={"reason": "Test"})
    assert (await run_once()).showrooms == 0


async def test_automatic_missed_only_when_configured(admin, showroom):
    s = await team(admin, showroom)
    lead = await new_lead(showroom, s.owner, s.customer["id"], assigned_to=s.sp1["mid"])
    old = await schedule(showroom, s.sp1["tok"], lead["id"], hours=-3)
    await run_once()  # default: never marks MISSED
    assert (await showroom.get(f"{F}/{old['id']}", headers=H(s.owner))).json()["data"]["status"] == "SCHEDULED"
    result = await run_once(ReminderSettings(MISSED_AFTER_HOURS=2))
    assert result.marked_missed == 1
    assert (await showroom.get(f"{F}/{old['id']}", headers=H(s.owner))).json()["data"]["status"] == "MISSED"
    events = (await showroom.get(f"{F}/{old['id']}/history", headers=H(s.owner))).json()["data"]["events"]
    assert events[-1]["action"] == "FOLLOW_UP_MISSED" and events[-1]["actor"] is None
    assert (await run_once(ReminderSettings(MISSED_AFTER_HOURS=2))).marked_missed == 0


async def test_test_ride_status_changes_notify_the_assignee(admin, showroom):
    s = await team(admin, showroom)
    t = await ride(showroom, s.owner, s, assigned_to=s.sp1["mid"])
    await showroom.post(f"{T}/{t['id']}/confirm", headers=H(s.owner), json={})
    await showroom.post(f"{T}/{t['id']}/cancel", headers=H(s.sp1["tok"]), json={})  # own action: no notification
    titles = sorted(n["title"] for n in await inbox(showroom, s.sp1))
    assert titles == ["Test ride assigned to you", "Test ride confirmed"]


async def test_inbox_is_per_member_and_marking_read(admin, showroom):
    s = await team(admin, showroom)
    await new_lead(showroom, s.owner, s.customer["id"], assigned_to=s.sp1["mid"])
    await new_lead(showroom, s.owner, s.customer["id"], assigned_to=s.sp1["mid"])
    await new_lead(showroom, s.owner, s.customer["id"], assigned_to=s.sp2["mid"])
    mine = await inbox(showroom, s.sp1)
    theirs = await inbox(showroom, s.sp2)
    assert len(mine) == 2 and len(theirs) == 1
    assert (await showroom.post(f"{N}/{theirs[0]['id']}/read", headers=H(s.sp1["tok"]))).status_code == 404
    assert (await showroom.post(f"{N}/{mine[0]['id']}/read", headers=H(s.sp1["tok"]))).status_code == 200
    data = (await showroom.get(N, headers=H(s.sp1["tok"]))).json()["data"]
    assert data["unread"] == 1
    r = await showroom.post(f"{N}/read-all", headers=H(s.sp1["tok"]))
    assert r.json()["data"]["updated"] == 1
    assert (await showroom.get(N, headers=H(s.sp2["tok"]))).json()["data"]["unread"] == 1
