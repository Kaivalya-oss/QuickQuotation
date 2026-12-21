"""Making a quotation starts or updates the customer's lead, links it, and can book a call-back and test ride."""
from datetime import datetime, timedelta, timezone

from tests.conftest import H
from tests.test_insights import on_plan
from tests.test_leads import L, new_lead, team
from tests.test_quotations import B, quote

LATER = lambda h: (datetime.now(timezone.utc) + timedelta(hours=h)).isoformat()  # noqa: E731


async def own_customer(showroom, s, token, phone="98111 22333"):
    """A Salesperson sees only customers they work with, so each test's salesperson adds their own."""
    r = await showroom.post(f"{B}/customers", headers=H(token), json={"name": "Kiran", "phone": phone})
    assert r.status_code == 201, r.text
    s.customer = r.json()["data"]
    return s.customer


async def leads_of(showroom, token, customer_id):
    return (await showroom.get(f"{L}?customer_id={customer_id}", headers=H(token))).json()["data"]["items"]


async def test_first_quotation_starts_a_lead_and_the_next_reuses_it(admin, showroom):
    s = await team(admin, showroom)
    await own_customer(showroom, s, s.sp1["tok"])
    q1 = await quote(showroom, s.sp1["tok"], s, source=" Walk-in ")
    assert q1["lead"]["created"] is True and q1["lead"]["status"] == "CONTACTED"
    [lead] = await leads_of(showroom, s.sp1["tok"], s.customer["id"])
    assert (lead["assigned_to"], lead["source"], lead["interested_variant_id"]) == (s.sp1["mid"], "Walk-in", s.std["id"])
    assert lead["quotation_ids"] == [q1["id"]]
    q2 = await quote(showroom, s.sp1["tok"], s, variant_id=s.dlx["id"], source="Website")  # the first source stays
    assert q2["lead"] == {**q2["lead"], "id": lead["id"], "created": False}
    [lead] = await leads_of(showroom, s.sp1["tok"], s.customer["id"])
    assert lead["quotation_ids"] == [q1["id"], q2["id"]] and lead["source"] == "Walk-in"
    acts = (await showroom.get(f"{L}/{lead['id']}/activity", headers=H(s.sp1["tok"]))).json()["data"]
    assert [a["action"] for a in acts].count("QUOTATION_LINKED") == 2
    # The move to CONTACTED is on record, once: that is what response-time figures count as the first contact.
    assert [a["details"]["to"] for a in acts if a["action"] == "LEAD_STATUS_CHANGED"] == ["CONTACTED"]


async def test_an_existing_new_lead_moves_to_contacted(admin, showroom):
    s = await team(admin, showroom)
    await own_customer(showroom, s, s.sp1["tok"])
    lead = await new_lead(showroom, s.sp1["tok"], s.customer["id"])
    assert lead["status"] == "NEW"
    q = await quote(showroom, s.sp1["tok"], s, source="Referral")
    assert q["lead"]["id"] == lead["id"] and q["lead"]["status"] == "CONTACTED"
    [lead] = await leads_of(showroom, s.sp1["tok"], s.customer["id"])
    assert lead["source"] == "Referral"  # it had none


async def test_response_time_counts_a_lead_started_by_a_quotation_as_contacted(admin, showroom):
    s = await team(admin, showroom)
    await on_plan(admin, s, {"analytics.response_time": True}, price="2000.00")
    await quote(showroom, s.owner, s)
    got = (await showroom.get(f"{B}/insights/response-time", headers=H(s.owner))).json()["data"]
    assert (got["included"], got["leads"], got["contacted"], got["waiting"]) == (True, 1, 1, 0)


async def test_closed_leads_and_other_peoples_leads(admin, showroom):
    s = await team(admin, showroom)
    await own_customer(showroom, s, s.sp1["tok"])
    # A salesperson can't see a colleague's lead, so they get their own.
    theirs = await new_lead(showroom, s.owner, s.customer["id"], assigned_to=s.sp2["mid"])
    q = await quote(showroom, s.sp1["tok"], s)
    assert q["lead"]["created"] is True and q["lead"]["id"] != theirs["id"]
    # A manager's quotation joins the open lead that exists, without changing who it's assigned to.
    q = await quote(showroom, s.owner, s, variant_id=s.dlx["id"])
    assert q["lead"]["created"] is False
    # Naming a lead: it must be open, the caller's to work on, and the same customer's.
    other = await showroom.post(f"{B}/customers", headers=H(s.owner), json={"name": "Ravi", "phone": "91234 56789"})
    mine = q["lead"]["id"]
    r = await showroom.post(f"{B}/quotations", headers=H(s.owner), json={
        "customer_id": other.json()["data"]["id"], "variant_id": s.std["id"], "lead_id": mine})
    assert r.status_code == 422 and r.json()["error"]["code"] == "CUSTOMER_MISMATCH"
    r = await showroom.post(f"{B}/quotations", headers=H(s.sp1["tok"]), json={
        "customer_id": s.customer["id"], "variant_id": s.std["id"], "lead_id": theirs["id"]})
    assert r.status_code == 404
    lost = (await showroom.get(f"{L}/{theirs['id']}", headers=H(s.sp2["tok"])))
    await showroom.put(f"{L}/{theirs['id']}/status", headers={**H(s.sp2["tok"]), "If-Match": lost.headers["etag"]},
                       json={"to_status": "LOST", "reason": "Bought elsewhere"})
    r = await showroom.post(f"{B}/quotations", headers=H(s.sp2["tok"]), json={
        "customer_id": s.customer["id"], "variant_id": s.std["id"], "lead_id": theirs["id"]})
    assert r.status_code == 409
    # Without naming one, a closed lead is skipped and a new one started.
    q = await quote(showroom, s.sp2["tok"], s)
    assert q["lead"]["created"] is True and q["lead"]["id"] != theirs["id"]


async def test_call_back_and_test_ride_are_booked_with_the_quotation(admin, showroom):
    s = await team(admin, showroom)
    await own_customer(showroom, s, s.sp1["tok"])
    q = await quote(showroom, s.sp1["tok"], s, call_back_at=LATER(24), test_ride_at=LATER(48))
    lead_id = q["lead"]["id"]
    fus = (await showroom.get(f"{B}/follow-ups?lead_id={lead_id}", headers=H(s.sp1["tok"]))).json()["data"]["items"]
    assert [(f["id"], f["type"], f["assigned_to"]) for f in fus] == [(q["lead"]["follow_up_id"], "CALL", s.sp1["mid"])]
    rides = (await showroom.get(f"{B}/test-rides?lead_id={lead_id}", headers=H(s.sp1["tok"]))).json()["data"]["items"]
    assert [(t["id"], t["variant_id"]) for t in rides] == [(q["lead"]["test_ride_id"], s.std["id"])]
    # Past times are refused and nothing is saved.
    before = (await showroom.get(f"{B}/quotations", headers=H(s.sp1["tok"]))).json()["data"]["total"]
    r = await showroom.post(f"{B}/quotations", headers=H(s.sp1["tok"]), json={
        "customer_id": s.customer["id"], "variant_id": s.std["id"], "call_back_at": LATER(-1)})
    assert r.status_code == 422
    assert (await showroom.get(f"{B}/quotations", headers=H(s.sp1["tok"]))).json()["data"]["total"] == before


async def test_accepting_a_quotation_books_its_lead(admin, showroom):
    s = await team(admin, showroom)
    await own_customer(showroom, s, s.sp1["tok"])
    q = await quote(showroom, s.sp1["tok"], s)
    for status in ("ISSUED", "ACCEPTED"):
        cur = await showroom.get(f"{B}/quotations/{q['id']}", headers=H(s.sp1["tok"]))
        r = await showroom.put(f"{B}/quotations/{q['id']}/status", json={"status": status},
                               headers={**H(s.sp1["tok"]), "If-Match": cur.headers["etag"]})
        assert r.status_code == 200, r.text
    lead = (await showroom.get(f"{L}/{q['lead']['id']}", headers=H(s.sp1["tok"]))).json()["data"]
    assert lead["status"] == "BOOKED"
    acts = (await showroom.get(f"{L}/{lead['id']}/activity", headers=H(s.sp1["tok"]))).json()["data"]
    assert any(a["action"] == "LEAD_STATUS_CHANGED" and a["details"]["to"] == "BOOKED" for a in acts)
    # The next quotation for this customer starts a fresh lead.
    assert (await quote(showroom, s.sp1["tok"], s))["lead"]["created"] is True
