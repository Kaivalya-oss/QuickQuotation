"""Reassigning a lead moves its open follow-ups and test rides (approved 2026-11-30); deactivating a member
returns their open work to the unassigned pool."""
from tests.conftest import H
from tests.test_follow_ups import F, at, schedule
from tests.test_leads import L, new_lead, team
from tests.test_test_rides import T, ride

N = "/api/v1/notifications"


async def notes(showroom, person) -> list:
    return (await showroom.get(N, headers=H(person["tok"]))).json()["data"]["items"]


async def test_open_work_moves_with_the_lead(admin, showroom):
    s = await team(admin, showroom)
    lead = await new_lead(showroom, s.owner, s.customer["id"], assigned_to=s.sp1["mid"])
    open_fu = await schedule(showroom, s.sp1["tok"], lead["id"])
    done_fu = await schedule(showroom, s.sp1["tok"], lead["id"])
    await showroom.post(f"{F}/{done_fu['id']}/complete", headers=H(s.sp1["tok"]), json={"outcome": "Called"})
    heads_fu = await schedule(showroom, s.owner, lead["id"], assigned_to=s.head["mid"])  # a third person's
    open_ride = await ride(showroom, s.sp1["tok"], s, lead_id=lead["id"])

    r = await showroom.put(f"{L}/{lead['id']}/assign", headers=H(s.owner), json={"assigned_to": s.sp2["mid"]})
    assert r.status_code == 200
    get = lambda path: showroom.get(path, headers=H(s.owner))  # noqa: E731
    assert (await get(f"{F}/{open_fu['id']}")).json()["data"]["assigned_to"] == s.sp2["mid"]
    assert (await get(f"{T}/{open_ride['id']}")).json()["data"]["assigned_to"] == s.sp2["mid"]
    assert (await get(f"{F}/{done_fu['id']}")).json()["data"]["assigned_to"] == s.sp1["mid"]   # history kept
    assert (await get(f"{F}/{heads_fu['id']}")).json()["data"]["assigned_to"] == s.head["mid"]  # not the holder's

    # The previous assignee loses sight of all of it; the new one has it.
    for path in (f"{L}/{lead['id']}", f"{F}/{open_fu['id']}", f"{T}/{open_ride['id']}"):
        assert (await showroom.get(path, headers=H(s.sp1["tok"]))).status_code == 404, path
        assert (await showroom.get(path, headers=H(s.sp2["tok"]))).status_code == 200, path
    r = await showroom.post(f"{F}/{open_fu['id']}/complete", headers=H(s.sp2["tok"]), json={"outcome": "Spoke"})
    assert r.status_code == 200

    # Both people are told.
    assert any(n["type"] == "LEAD_REASSIGNED" for n in await notes(showroom, s.sp1))
    new = [n for n in await notes(showroom, s.sp2) if n["type"] == "LEAD_ASSIGNED"]
    assert len(new) == 1 and "follow-ups: 1, open test rides: 1" in new[0]["body"]
    history = [h["action"] for h in (await get(f"{L}/{lead['id']}/activity")).json()["data"]]
    assert history.count("FOLLOW_UP_REASSIGNED") == 1 and history.count("TEST_RIDE_REASSIGNED") == 1


async def test_unassigning_a_lead_unassigns_its_open_work_for_managers_to_hand_out(admin, showroom):
    s = await team(admin, showroom)
    lead = await new_lead(showroom, s.owner, s.customer["id"], assigned_to=s.sp1["mid"])
    fu = await schedule(showroom, s.sp1["tok"], lead["id"])
    tr = await ride(showroom, s.sp1["tok"], s, lead_id=lead["id"])
    await showroom.put(f"{L}/{lead['id']}/assign", headers=H(s.head["tok"]), json={"assigned_to": None})
    for path in (f"{F}/{fu['id']}", f"{T}/{tr['id']}"):
        data = (await showroom.get(path, headers=H(s.owner))).json()["data"]
        assert data["assigned_to"] is None
    # Only managers can hand them out, and only to active members.
    for path in (f"{F}/{fu['id']}/assign", f"{T}/{tr['id']}/assign"):
        assert (await showroom.put(path, headers=H(s.sp1["tok"]), json={"assigned_to": s.sp1["mid"]})).status_code \
            in (403, 404)
        r = await showroom.put(path, headers=H(s.head["tok"]), json={"assigned_to": s.sp2["mid"]})
        assert r.status_code == 200 and r.json()["data"]["assigned_to"] == s.sp2["mid"]
    types = sorted(n["type"] for n in await notes(showroom, s.sp2))
    assert types == ["FOLLOW_UP_ASSIGNED", "TEST_RIDE_ASSIGNED"]


async def test_finished_items_cant_be_reassigned(admin, showroom):
    s = await team(admin, showroom)
    lead = await new_lead(showroom, s.owner, s.customer["id"], assigned_to=s.sp1["mid"])
    tr = await ride(showroom, s.sp1["tok"], s, lead_id=lead["id"])
    await showroom.post(f"{T}/{tr['id']}/cancel", headers=H(s.sp1["tok"]), json={})
    r = await showroom.put(f"{T}/{tr['id']}/assign", headers=H(s.owner), json={"assigned_to": s.sp2["mid"]})
    assert r.status_code == 409


async def _holdings(showroom, s, person):
    lead = await new_lead(showroom, s.owner, s.customer["id"], assigned_to=person["mid"])
    fu = await schedule(showroom, person["tok"], lead["id"])
    done = await schedule(showroom, person["tok"], lead["id"])
    await showroom.post(f"{F}/{done['id']}/complete", headers=H(person["tok"]), json={"outcome": "Called"})
    tr = await ride(showroom, person["tok"], s, lead_id=lead["id"])
    return lead, fu, done, tr


async def test_deactivation_returns_open_work_to_the_pool(admin, showroom):
    from tests.test_team_and_plans import S

    s = await team(admin, showroom)
    lead, fu, done, tr = await _holdings(showroom, s, s.sp1)
    r = await showroom.post(f"{S}/tenants/current/members/{s.sp1['mid']}/deactivate", headers=H(s.owner))
    assert r.status_code == 200 and r.json()["data"]["released"] == {"leads": 1, "follow_ups": 1, "test_rides": 1}
    get = lambda path: showroom.get(path, headers=H(s.owner))  # noqa: E731
    assert (await get(f"{L}/{lead['id']}")).json()["data"]["assigned_to"] is None
    assert (await get(f"{F}/{fu['id']}")).json()["data"]["assigned_to"] is None
    assert (await get(f"{T}/{tr['id']}")).json()["data"]["assigned_to"] is None
    assert (await get(f"{F}/{done['id']}")).json()["data"]["assigned_to"] == s.sp1["mid"]  # finished work keeps it
    assert lead["id"] in {x["id"] for x in (await get(f"{L}?unassigned=true")).json()["data"]["items"]}
    # The other manager is told; the Owner who did it isn't.
    head = [n for n in await notes(showroom, s.head) if n["type"] == "WORK_UNASSIGNED"]
    assert len(head) == 1 and "1 leads, 1 follow-ups and 1 test rides" in head[0]["body"]
    assert not [n for n in (await showroom.get(N, headers=H(s.owner))).json()["data"]["items"]
                if n["type"] == "WORK_UNASSIGNED"]
    history = [h for h in (await get(f"{L}/{lead['id']}/activity")).json()["data"]
               if (h["details"] or {}).get("because") == "MEMBER_DEACTIVATED"]
    assert len(history) == 3
    # Nothing is left for the repair pass, and nobody is told twice.
    from qq.jobs.reminders import run_once

    assert (await run_once()).released == 0
    assert len([n for n in await notes(showroom, s.head) if n["type"] == "WORK_UNASSIGNED"]) == 1


async def test_repair_pass_finishes_a_release_that_failed(admin, showroom, monkeypatch):
    from qq.jobs.reminders import run_once
    from qq.showroom import ownership
    from tests.test_team_and_plans import S

    s = await team(admin, showroom)
    lead, fu, _, tr = await _holdings(showroom, s, s.sp1)
    real = ownership.release_and_tell_managers

    async def broken(*args, **kwargs):
        raise RuntimeError("showroom database unavailable")

    monkeypatch.setattr(ownership, "release_and_tell_managers", broken)
    r = await showroom.post(f"{S}/tenants/current/members/{s.sp1['mid']}/deactivate", headers=H(s.owner))
    assert r.status_code == 200 and r.json()["data"]["released"] is None  # the deactivation itself stands
    assert (await showroom.get(f"{F}/{fu['id']}", headers=H(s.owner))).json()["data"]["assigned_to"] == s.sp1["mid"]
    monkeypatch.setattr(ownership, "release_and_tell_managers", real)

    assert (await run_once()).released == 3
    for path in (f"{L}/{lead['id']}", f"{F}/{fu['id']}", f"{T}/{tr['id']}"):
        assert (await showroom.get(path, headers=H(s.owner))).json()["data"]["assigned_to"] is None, path
    assert (await run_once()).released == 0
    managers = [n for p in (s.head,) for n in await notes(showroom, p) if n["type"] == "WORK_UNASSIGNED"]
    owner = [n for n in (await showroom.get(N, headers=H(s.owner))).json()["data"]["items"]
             if n["type"] == "WORK_UNASSIGNED"]
    assert len(managers) == 1 and len(owner) == 1  # the job acts as the system, so both managers hear once
    # Repaired items record the system as the actor.
    events = (await showroom.get(f"{F}/{fu['id']}/history", headers=H(s.owner))).json()["data"]["events"]
    assert events[-1]["action"] == "FOLLOW_UP_REASSIGNED" and events[-1]["actor"] is None
