"""Leads: role-scoped visibility, assignment rules, customer/vehicle/quotation associations, status transitions,
concurrency and append-only history."""
import asyncio
import uuid

import asyncpg
import pytest

from tests.conftest import H
from tests.test_quotations import B, quote, runtime_conn, setup
from tests.test_team_and_plans import S, join

L = f"{B}/leads"


async def team(admin, showroom, tok=None):
    """A showroom with an Owner, a Head of Sales and two Salespersons."""
    s = await setup(admin, showroom, tok)
    s.head = await join(showroom, s.owner, "HEAD_OF_SALES")
    s.sp1 = await join(showroom, s.owner)
    s.sp2 = await join(showroom, s.owner)
    for p in (s.head, s.sp1, s.sp2):
        p["mid"], p["tok"] = p["active_tenant"]["membership_id"], p["access_token"]
    return s


async def new_lead(showroom, token, customer_id, **extra):
    r = await showroom.post(L, headers=H(token), json={"customer_id": customer_id, **extra})
    assert r.status_code == 201, r.text
    return r.json()["data"]


def ids(r) -> set:
    return {x["id"] for x in r.json()["data"]["items"]}


async def test_salesperson_sees_only_leads_assigned_to_them(admin, showroom):
    s = await team(admin, showroom)
    mine = await new_lead(showroom, s.owner, s.customer["id"], assigned_to=s.sp1["mid"])
    theirs = await new_lead(showroom, s.owner, s.customer["id"], assigned_to=s.sp2["mid"])
    open_ = await new_lead(showroom, s.owner, s.customer["id"])
    assert ids(await showroom.get(L, headers=H(s.sp1["tok"]))) == {mine["id"]}
    # Another Salesperson's lead and an unassigned lead are both invisible (404, nothing confirmed).
    for lead in (theirs, open_):
        for method, path, body in (("GET", f"{L}/{lead['id']}", None),
                                   ("PUT", f"{L}/{lead['id']}", {"notes": "x"}),
                                   ("PUT", f"{L}/{lead['id']}/status", {"to_status": "CONTACTED"}),
                                   ("GET", f"{L}/{lead['id']}/activity", None)):
            r = await showroom.request(method, path, headers=H(s.sp1["tok"]), json=body)
            assert r.status_code == 404, (method, path, r.text)
    # Holding a lead makes its customer visible to the Salesperson.
    assert (await showroom.get(f"{B}/customers/{s.customer['id']}", headers=H(s.sp1["tok"]))).status_code == 200


async def test_only_managers_assign_and_salesperson_leads_are_their_own(admin, showroom):
    s = await team(admin, showroom)
    own_customer = (await showroom.post(f"{B}/customers", headers=H(s.sp1["tok"]),
                                        json={"name": "Kiran", "phone": "9811111111"})).json()["data"]
    r = await showroom.post(L, headers=H(s.sp1["tok"]), json={"customer_id": own_customer["id"],
                                                              "assigned_to": s.sp2["mid"]})
    assert r.status_code == 403
    # A Salesperson's new lead is assigned to them even if they leave the assignee out.
    lead = await new_lead(showroom, s.sp1["tok"], own_customer["id"])
    assert lead["assigned_to"] == s.sp1["mid"]
    for target in (s.sp2["mid"], s.sp1["mid"], None):
        r = await showroom.put(f"{L}/{lead['id']}/assign", headers=H(s.sp1["tok"]), json={"assigned_to": target})
        assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN"
    # A manager can leave a lead unassigned.
    assert (await new_lead(showroom, s.head["tok"], s.customer["id"]))["assigned_to"] is None


async def test_head_of_sales_has_team_visibility_and_assigns(admin, showroom):
    s = await team(admin, showroom)
    a = await new_lead(showroom, s.owner, s.customer["id"], assigned_to=s.sp1["mid"])
    b = await new_lead(showroom, s.owner, s.customer["id"], assigned_to=s.sp2["mid"])
    h = s.head["tok"]
    assert ids(await showroom.get(L, headers=H(h))) >= {a["id"], b["id"]}
    r = await showroom.put(f"{L}/{a['id']}/assign", headers=H(h), json={"assigned_to": s.sp2["mid"]})
    assert r.status_code == 200 and r.json()["data"]["assigned_to"] == s.sp2["mid"]
    r = await showroom.put(f"{L}/{b['id']}/status", headers=H(h), json={"to_status": "CONTACTED"})
    assert r.status_code == 200
    assert ids(await showroom.get(f"{L}?assigned_to={s.sp2['mid']}", headers=H(h))) == {a["id"], b["id"]}


async def test_owner_sees_everything_and_assignees_are_validated(admin, showroom):
    s = await team(admin, showroom)
    other = await team(admin, showroom, s.tok)
    created = [await new_lead(showroom, x["tok"], (await showroom.post(f"{B}/customers", headers=H(x["tok"]), json={
        "name": f"C{i}", "phone": f"98{i}0000000"})).json()["data"]["id"], assigned_to=x["mid"])
        for i, x in enumerate((s.sp1, s.sp2))]
    assert ids(await showroom.get(L, headers=H(s.owner))) == {c["id"] for c in created}
    lead = created[0]
    # Unknown ids, another showroom's member and a deactivated member are all refused.
    await showroom.post(f"{S}/tenants/current/members/{s.sp2['mid']}/deactivate", headers=H(s.owner))
    for bad in (str(uuid.uuid4()), other.sp1["mid"], s.sp2["mid"]):
        r = await showroom.put(f"{L}/{lead['id']}/assign", headers=H(s.owner), json={"assigned_to": bad})
        assert r.status_code == 422 and r.json()["error"]["code"] == "INVALID_ASSIGNEE", bad
        r = await showroom.post(L, headers=H(s.owner), json={"customer_id": s.customer["id"], "assigned_to": bad})
        assert r.status_code == 422


async def test_customer_vehicle_and_quotation_associations_are_validated(admin, showroom):
    s = await team(admin, showroom)
    sp = s.sp1["tok"]
    # A Salesperson can't open a lead for a customer outside their scope, or with an unknown vehicle.
    assert (await showroom.post(L, headers=H(sp), json={"customer_id": s.customer["id"]})).status_code == 404
    r = await showroom.post(L, headers=H(s.owner), json={"customer_id": s.customer["id"],
                                                         "interested_variant_id": str(uuid.uuid4())})
    assert r.status_code == 404
    lead = await new_lead(showroom, s.owner, s.customer["id"], interested_variant_id=s.std["id"],
                          assigned_to=s.sp1["mid"])
    assert lead["interested_variant_id"] == s.std["id"]

    q_same = await quote(showroom, s.owner, s)
    other_customer = (await showroom.post(f"{B}/customers", headers=H(s.owner),
                                          json={"name": "Other", "phone": "9822222222"})).json()["data"]
    q_other = await quote(showroom, s.owner, type("X", (), {"customer": other_customer, "std": s.std}))
    r = await showroom.post(f"{L}/{lead['id']}/quotations", headers=H(s.owner), json={"quotation_id": q_other["id"]})
    assert r.status_code == 422 and r.json()["error"]["code"] == "CUSTOMER_MISMATCH"
    # The Salesperson can't link the Owner's quotation (not theirs).
    r = await showroom.post(f"{L}/{lead['id']}/quotations", headers=H(sp), json={"quotation_id": q_same["id"]})
    assert r.status_code == 404
    r = await showroom.post(f"{L}/{lead['id']}/quotations", headers=H(s.owner), json={"quotation_id": q_same["id"]})
    assert r.status_code == 201 and r.json()["data"]["quotation_ids"] == [q_same["id"]]


async def test_status_transitions_are_validated(admin, showroom):
    s = await team(admin, showroom)
    lead = await new_lead(showroom, s.owner, s.customer["id"])
    url = f"{L}/{lead['id']}/status"
    assert (await showroom.put(url, headers=H(s.owner), json={"to_status": "NEW"})).status_code == 409
    # Only the five approved statuses exist.
    for retired in ("INVENTED", "INTERESTED", "NEGOTIATION", "PURCHASED"):
        assert (await showroom.put(url, headers=H(s.owner), json={"to_status": retired})).status_code == 422
    # Forward only; skipping is fine; never backwards.
    assert (await showroom.put(url, headers=H(s.owner), json={"to_status": "TEST_RIDE"})).status_code == 200
    r = await showroom.put(url, headers=H(s.owner), json={"to_status": "CONTACTED"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_TRANSITION"
    # BOOKED is final.
    booked = await new_lead(showroom, s.owner, s.customer["id"])
    burl = f"{L}/{booked['id']}/status"
    r = await showroom.put(burl, headers=H(s.owner), json={"to_status": "BOOKED"})
    assert r.status_code == 200 and r.json()["data"]["closed_at"]
    assert (await showroom.put(burl, headers=H(s.owner), json={"to_status": "LOST"})).status_code == 409
    # Any open lead can be lost; LOST is final.
    r = await showroom.put(url, headers=H(s.owner), json={"to_status": "LOST", "reason": "Bought elsewhere"})
    assert r.status_code == 200 and r.json()["data"]["lost_reason"] == "Bought elsewhere" and r.json()["data"]["closed_at"]
    r = await showroom.put(url, headers=H(s.owner), json={"to_status": "CONTACTED"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_TRANSITION"
    assert (await showroom.put(f"{L}/{lead['id']}", headers=H(s.owner), json={"notes": "x"})).status_code == 409


async def test_concurrent_and_stale_updates_are_refused(admin, showroom):
    s = await team(admin, showroom)
    lead = await new_lead(showroom, s.owner, s.customer["id"])
    url = f"{L}/{lead['id']}"
    # Two people move the same lead from NEW at once: one wins, the other is told it's stale.
    results = await asyncio.gather(
        showroom.put(f"{url}/status", headers=H(s.owner), json={"to_status": "CONTACTED", "from_status": "NEW"}),
        showroom.put(f"{url}/status", headers=H(s.head["tok"]), json={"to_status": "LOST", "from_status": "NEW"}))
    codes = sorted(r.status_code for r in results)
    assert codes[0] == 200 and codes[1] in (409, 412)  # refused as closed, or as based on an old version
    # A stale version is refused with 412.
    r = await showroom.put(url, headers={**H(s.owner), "If-Match": '"1"'}, json={"notes": "late edit"})
    assert r.status_code == 412
    # Two managers assigning the same lead at once from the same version: exactly one wins, the other gets 412.
    fresh = await new_lead(showroom, s.owner, s.customer["id"])
    results = await asyncio.gather(*(showroom.put(f"{L}/{fresh['id']}/assign",
                                                  headers={**H(tok), "If-Match": '"1"'}, json={"assigned_to": p["mid"]})
                                     for tok, p in ((s.owner, s.sp1), (s.head["tok"], s.sp2))))
    assert sorted(r.status_code for r in results) == [200, 412]
    winner = (await showroom.get(f"{L}/{fresh['id']}", headers=H(s.owner))).json()["data"]["assigned_to"]
    assert winner in (s.sp1["mid"], s.sp2["mid"])
    history = (await showroom.get(f"{L}/{fresh['id']}/activity", headers=H(s.owner))).json()["data"]
    assert [h["action"] for h in history].count("LEAD_ASSIGNED") == 1


async def test_history_is_appended_and_cannot_be_rewritten(admin, showroom):
    s = await team(admin, showroom)
    lead = await new_lead(showroom, s.owner, s.customer["id"])
    url = f"{L}/{lead['id']}"
    await showroom.put(f"{url}/assign", headers=H(s.owner), json={"assigned_to": s.sp1["mid"]})
    await showroom.put(url, headers=H(s.sp1["tok"]), json={"notes": "Wants blue", "source": "Walk-in"})
    await showroom.put(f"{url}/status", headers=H(s.sp1["tok"]), json={"to_status": "CONTACTED"})
    history = (await showroom.get(f"{url}/activity", headers=H(s.owner))).json()["data"]
    assert [h["action"] for h in history] == ["LEAD_CREATED", "LEAD_ASSIGNED", "LEAD_UPDATED", "LEAD_STATUS_CHANGED"]
    assert history[2]["details"]["notes"] == {"old": None, "new": "Wants blue"}
    assert history[3]["actor"] == s.sp1["mid"] and history[3]["details"]["to"] == "CONTACTED"
    conn = await runtime_conn(s)
    try:
        for sql in ("UPDATE crm_activity SET action = 'X'", "DELETE FROM crm_activity"):
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await conn.execute(sql)
    finally:
        await conn.close()
