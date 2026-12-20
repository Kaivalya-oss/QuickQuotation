"""Test rides: associations, assignment, lifecycle, cancellation, rescheduling history, scope and concurrency."""
import asyncio
import uuid

from tests.conftest import H
from tests.test_follow_ups import at
from tests.test_leads import L, new_lead, team
from tests.test_quotations import B

T = f"{B}/test-rides"


async def ride(showroom, token, s, **extra):
    body = {"customer_id": s.customer["id"], "variant_id": s.std["id"], "scheduled_at": at(24), **extra}
    r = await showroom.post(T, headers=H(token), json=body)
    assert r.status_code == 201, r.text
    return r.json()["data"]


async def test_lifecycle_and_history(admin, showroom):
    s = await team(admin, showroom)
    lead = await new_lead(showroom, s.owner, s.customer["id"], assigned_to=s.sp1["mid"])
    t = await ride(showroom, s.sp1["tok"], s, lead_id=lead["id"])
    assert t["status"] == "REQUESTED" and t["assigned_to"] == s.sp1["mid"]
    url = f"{T}/{t['id']}"
    assert (await showroom.post(f"{url}/confirm", headers=H(s.sp1["tok"]), json={})).status_code == 200
    r = await showroom.post(f"{url}/reschedule", headers=H(s.sp1["tok"]), json={"scheduled_at": at(30),
                                                                               "reason": "Rain"})
    assert r.status_code == 200 and r.json()["data"]["status"] == "CONFIRMED"
    assert (await showroom.post(f"{url}/complete", headers=H(s.sp1["tok"]), json={})).status_code == 422
    r = await showroom.post(f"{url}/complete", headers=H(s.sp1["tok"]), json={"outcome": "Liked it, wants a quote"})
    assert r.status_code == 200 and r.json()["data"]["completed_at"]
    for action in ("confirm", "cancel"):
        assert (await showroom.post(f"{url}/{action}", headers=H(s.sp1["tok"]), json={})).status_code == 409
    hist = [h["action"] for h in (await showroom.get(f"{url}/history", headers=H(s.owner))).json()["data"]]
    assert hist == ["TEST_RIDE_SCHEDULED", "TEST_RIDE_CONFIRMED", "TEST_RIDE_RESCHEDULED", "TEST_RIDE_COMPLETED"]
    lead_hist = [h["action"] for h in (await showroom.get(f"{L}/{lead['id']}/activity", headers=H(s.owner)))
                 .json()["data"]]
    assert "TEST_RIDE_COMPLETED" in lead_hist
    # The lead's status is not changed automatically (unspecified).
    assert (await showroom.get(f"{L}/{lead['id']}", headers=H(s.owner))).json()["data"]["status"] == "NEW"


async def test_cancellation(admin, showroom):
    s = await team(admin, showroom)
    t = await ride(showroom, s.owner, s, assigned_to=s.sp2["mid"])
    url = f"{T}/{t['id']}"
    assert (await showroom.post(f"{url}/cancel", headers=H(s.sp1["tok"]), json={})).status_code == 404
    r = await showroom.post(f"{url}/cancel", headers=H(s.sp2["tok"]), json={"reason": "Customer unwell"})
    assert r.status_code == 200 and r.json()["data"]["cancelled_reason"] == "Customer unwell"
    assert (await showroom.post(f"{url}/reschedule", headers=H(s.sp2["tok"]),
                                json={"scheduled_at": at(5)})).status_code == 409


async def test_associations_are_validated(admin, showroom):
    s = await team(admin, showroom)
    other_customer = (await showroom.post(f"{B}/customers", headers=H(s.owner),
                                          json={"name": "Other", "phone": "9833333333"})).json()["data"]
    lead = await new_lead(showroom, s.owner, other_customer["id"], assigned_to=s.sp1["mid"])
    cases = [
        ({"variant_id": str(uuid.uuid4())}, 404),                    # unknown vehicle
        ({"lead_id": lead["id"]}, 422),                               # lead for another customer
        ({"lead_id": str(uuid.uuid4())}, 404),                        # unknown lead
        ({"assigned_to": str(uuid.uuid4())}, 422),                    # not a member
        ({"scheduled_at": "2030-01-01T10:00:00"}, 422),               # no timezone
    ]
    for extra, code in cases:
        body = {"customer_id": s.customer["id"], "variant_id": s.std["id"], "scheduled_at": at(24), **extra}
        r = await showroom.post(T, headers=H(s.owner), json=body)
        assert r.status_code == code, (extra, r.text)
    # A retired vehicle can't be booked.
    await showroom.delete(f"{B}/vehicles/{s.dlx['id']}", headers=H(s.owner))
    r = await showroom.post(T, headers=H(s.owner), json={"customer_id": s.customer["id"], "variant_id": s.dlx["id"],
                                                         "scheduled_at": at(24)})
    assert r.status_code == 404
    # A Salesperson can't book for a customer outside their scope, nor for someone else.
    r = await showroom.post(T, headers=H(s.sp1["tok"]), json={"customer_id": s.customer["id"],
                                                              "variant_id": s.std["id"], "scheduled_at": at(24)})
    assert r.status_code == 404
    r = await showroom.post(T, headers=H(s.sp1["tok"]), json={"customer_id": other_customer["id"],
                                                              "variant_id": s.std["id"], "scheduled_at": at(24),
                                                              "lead_id": lead["id"], "assigned_to": s.sp2["mid"]})
    assert r.status_code == 403


async def test_scope_by_role(admin, showroom):
    s = await team(admin, showroom)
    a = await ride(showroom, s.owner, s, assigned_to=s.sp1["mid"])
    b = await ride(showroom, s.owner, s, assigned_to=s.sp2["mid"])
    seen = lambda r: {x["id"] for x in r.json()["data"]["items"]}  # noqa: E731
    assert seen(await showroom.get(T, headers=H(s.sp1["tok"]))) == {a["id"]}
    assert seen(await showroom.get(T, headers=H(s.head["tok"]))) == {a["id"], b["id"]}
    assert seen(await showroom.get(T, headers=H(s.owner))) == {a["id"], b["id"]}
    assert (await showroom.post(f"{T}/{a['id']}/confirm", headers=H(s.head["tok"]), json={})).status_code == 200


async def test_concurrent_and_stale_changes(admin, showroom):
    s = await team(admin, showroom)
    t = await ride(showroom, s.owner, s)
    url = f"{T}/{t['id']}"
    assert (await showroom.post(f"{url}/confirm", headers=H(s.owner), json={})).status_code == 200
    # Completing and cancelling the same confirmed ride at once: whichever lands second is refused.
    results = await asyncio.gather(
        showroom.post(f"{url}/complete", headers=H(s.owner), json={"outcome": "Rode it"}),
        showroom.post(f"{url}/cancel", headers=H(s.head["tok"]), json={}))
    codes = sorted(r.status_code for r in results)
    assert codes[0] == 200 and codes[1] in (409, 412)  # refused as closed, or as based on an old version
    final = (await showroom.get(url, headers=H(s.owner))).json()["data"]["status"]
    assert final in ("COMPLETED", "CANCELLED")
    # A stale version is refused before anything else is checked.
    other = await ride(showroom, s.owner, s)
    await showroom.post(f"{T}/{other['id']}/confirm", headers=H(s.owner), json={})
    r = await showroom.post(f"{T}/{other['id']}/reschedule", headers={**H(s.owner), "If-Match": '"1"'},
                            json={"scheduled_at": at(3)})
    assert r.status_code == 412


async def test_a_requested_ride_can_be_completed_directly(admin, showroom):
    """Approved 2026-11-30: confirmation is optional (walk-in rides)."""
    s = await team(admin, showroom)
    t = await ride(showroom, s.owner, s, assigned_to=s.sp1["mid"])
    r = await showroom.post(f"{T}/{t['id']}/complete", headers=H(s.sp1["tok"]), json={"outcome": "Walk-in, liked it"})
    assert r.status_code == 200 and r.json()["data"]["status"] == "COMPLETED"
    hist = [h["action"] for h in (await showroom.get(f"{T}/{t['id']}/history", headers=H(s.owner))).json()["data"]]
    assert hist == ["TEST_RIDE_SCHEDULED", "TEST_RIDE_COMPLETED"]


async def test_rides_say_who_they_are_with(admin, showroom):
    s = await team(admin, showroom)
    t = await ride(showroom, s.owner, s, assigned_to=s.sp1["mid"])
    card = {"id": s.customer["id"], "name": s.customer["name"], "phone": s.customer["phone"], "deleted": False}
    assert t["customer"] == card
    assert (await showroom.get(f"{T}/{t['id']}", headers=H(s.sp1["tok"]))).json()["data"]["customer"] == card
    assert [x["customer"] for x in (await showroom.get(T, headers=H(s.sp1["tok"]))).json()["data"]["items"]] == [card]
