"""How soon a lead's customer needs the vehicle: hot, warm or cold."""
from tests.conftest import H
from tests.test_leads import L, new_lead, team
from tests.test_quotations import B, quote


async def test_urgency_on_leads_and_quotations(admin, showroom):
    s = await team(admin, showroom)
    cid, me = s.customer["id"], H(s.sp1["tok"])
    r = await showroom.post(L, headers=H(s.owner), json={"customer_id": cid, "urgency": "HOT", "assigned_to": s.sp1["mid"]})
    assert r.status_code == 201 and r.json()["data"]["urgency"] == "HOT"
    lead = r.json()["data"]
    plain = await new_lead(showroom, s.owner, cid)
    assert plain["urgency"] is None
    assert (await showroom.post(L, headers=me, json={"customer_id": cid, "urgency": "BOILING"})).status_code == 422
    found = (await showroom.get(f"{L}?urgency=HOT", headers=H(s.owner))).json()["data"]["items"]
    assert [x["id"] for x in found] == [lead["id"]]

    # Editing changes or clears it, and the history shows it.
    r = await showroom.put(f"{L}/{lead['id']}", headers={**me, "If-Match": f'"{lead["version"]}"'}, json={"urgency": "COLD"})
    assert r.status_code == 200 and r.json()["data"]["urgency"] == "COLD"
    # A quotation's answer replaces it; no answer changes nothing.
    await quote(showroom, s.sp1["tok"], s, lead_id=lead["id"])
    assert (await showroom.get(f"{L}/{lead['id']}", headers=me)).json()["data"]["urgency"] == "COLD"
    await quote(showroom, s.sp1["tok"], s, lead_id=lead["id"], urgency="WARM")
    assert (await showroom.get(f"{L}/{lead['id']}", headers=me)).json()["data"]["urgency"] == "WARM"
    log = (await showroom.get(f"{L}/{lead['id']}/activity", headers=me)).json()["data"]
    seen = [a["details"]["urgency"] for a in log if a["action"] == "LEAD_UPDATED"]
    assert sorted(seen, key=lambda c: c["new"]) == [{"old": "HOT", "new": "COLD"}, {"old": "COLD", "new": "WARM"}]

    # A lead started by a quotation takes it too, and it is in the export.
    r = await showroom.post(f"{B}/customers", headers=H(s.owner), json={"name": "New", "phone": "9822012345"})
    q = await quote(showroom, s.owner, type("X", (), {"customer": r.json()["data"], "std": s.std}), urgency="HOT")
    assert (await showroom.get(f"{L}/{q['lead']['id']}", headers=H(s.owner))).json()["data"]["urgency"] == "HOT"
    text = (await showroom.get(f"{B}/reports/leads/export", headers=H(s.owner))).content.decode("utf-8-sig")
    assert text.splitlines()[0].endswith("Urgency") and ",Hot" in text and ",Warm" in text
