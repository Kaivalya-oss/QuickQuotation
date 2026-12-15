"""Catalogue, customers and quotations: pricing, comparison, scope, in-place edits, history, stored PDFs."""
import asyncio
import uuid
from datetime import date, timedelta

import asyncpg

from qq.control.db import control_sessionmaker
from qq.control.models import TenantDatabase
from qq.secrets_store import owner_secret_store, secret_store
from qq.settings import get_settings
from tests.conftest import PASSWORD, H, admin_token, unique
from tests.test_onboarding import A, open_showroom
from tests.test_team_and_plans import assign, join, plan

B = "/api/v1"


async def setup(admin, showroom, tok=None):
    """An open showroom with a small catalogue. Returns a namespace of tokens and ids. Pass an existing admin
    token to set up a second showroom in the same test."""
    tok = tok or await admin_token(admin)
    created, owner = await open_showroom(admin, showroom, tok)
    o = owner["access_token"]

    async def post(path, body, token=o):
        r = await showroom.post(f"{B}{path}", headers=H(token), json=body)
        assert r.status_code == 201, r.text
        return r.json()["data"]

    brand = await post("/catalog/brands", {"name": "Velo"})
    model = await post("/catalog/models", {"brand_id": brand["id"], "name": "Sprint 125"})
    std = await post("/vehicles", {"model_id": model["id"], "name": "Standard", "ex_showroom_price": "80000.00",
                                   "insurance_price": "6000.00", "rto_price": "7000.00"})
    dlx = await post("/vehicles", {"model_id": model["id"], "name": "Deluxe", "ex_showroom_price": "90000.00",
                                   "insurance_price": "6500.00", "rto_price": "7800.00", "other_charges": "500.00"})
    guard = await post("/catalog/accessories", {"name": "Crash guard", "price": "1200.00",
                                                "variant_ids": [std["id"], dlx["id"]]})
    offer = await post("/offers", {"title": "Festive 5%", "type": "PERCENTAGE", "value": "5",
                                   "valid_from": str(date.today() - timedelta(1)),
                                   "valid_to": str(date.today() + timedelta(10)), "variant_ids": [std["id"]]})
    customer = await post("/customers", {"name": "Asha Rao", "phone": "98765 43210", "whatsapp_consent": True})
    return type("S", (), dict(tok=tok, tenant=created, owner=o, post=post, std=std, dlx=dlx, guard=guard,
                              offer=offer, customer=customer))


async def quote(showroom, token, s, **extra):
    body = {"customer_id": s.customer["id"], "variant_id": s.std["id"], **extra}
    r = await showroom.post(f"{B}/quotations", headers=H(token), json=body)
    assert r.status_code == 201, r.text
    return r.json()["data"]


async def test_pricing_is_computed_on_the_server(admin, showroom):
    s = await setup(admin, showroom)
    q = await quote(showroom, s.owner, s, accessory_ids=[s.guard["id"]], offer_id=s.offer["id"],
                    custom_items=[{"label": "Extended warranty", "amount": "2500"}],
                    government_discount={"type": "AMOUNT", "value": "1000"},
                    company_discount={"type": "PERCENTAGE", "value": "2"}, final_price="1")
    p = q["primary"]
    # 80000 + 6000 + 7000 + 1200 + 2500 = 96700; discounts 4000 (5% offer) + 1000 + 1600 (2%) = 6600
    assert p["on_road_price"] == "96700.00" and p["offer_discount"] == "4000.00"
    assert p["company_discount"]["amount"] == "1600.00" and p["total_discount"] == "6600.00"
    assert p["final_price"] == "90100.00" and q["status"] == "DRAFT" and q["number"].startswith("QQ-")
    assert q["comparison"] is None and q["payment_mode"] == "CASH"


async def test_two_vehicle_comparison_prices_each_option(admin, showroom):
    s = await setup(admin, showroom)
    q = await quote(showroom, s.owner, s, compare_variant_id=s.dlx["id"], payment_mode="FINANCE",
                    government_discount={"type": "AMOUNT", "value": "500"},
                    compare_company_discount={"type": "AMOUNT", "value": "3000"})
    assert q["primary"]["final_price"] == "92500.00"           # 93000 - 500
    assert q["comparison"]["on_road_price"] == "104800.00"      # 90000+6500+7800+500
    assert q["comparison"]["final_price"] == "101300.00"        # - 500 gov (shared) - 3000 company
    assert q["payment_mode"] == "FINANCE"
    r = await showroom.post(f"{B}/quotations", headers=H(s.owner), json={
        "customer_id": s.customer["id"], "variant_id": s.std["id"], "compare_variant_id": s.std["id"]})
    assert r.status_code == 422


async def test_discount_limits(admin, showroom):
    s = await setup(admin, showroom)
    for body in ({"company_discount": {"type": "AMOUNT", "value": "80001"}},
                 {"government_discount": {"type": "PERCENTAGE", "value": "101"}},
                 {"offer_id": str(uuid.uuid4())}):
        r = await showroom.post(f"{B}/quotations", headers=H(s.owner),
                                json={"customer_id": s.customer["id"], "variant_id": s.std["id"], **body})
        assert r.status_code == 422, body
    # The offer doesn't apply to the Deluxe variant.
    r = await showroom.post(f"{B}/quotations", headers=H(s.owner), json={
        "customer_id": s.customer["id"], "variant_id": s.dlx["id"], "offer_id": s.offer["id"]})
    assert r.status_code == 422 and r.json()["error"]["code"] == "INVALID_OFFER"


async def test_salespersons_see_only_their_own_work(admin, showroom):
    s = await setup(admin, showroom)
    a = (await join(showroom, s.owner))["access_token"]
    b = (await join(showroom, s.owner))["access_token"]
    head = (await join(showroom, s.owner, "HEAD_OF_SALES"))["access_token"]
    mine = await s.post("/customers", {"name": "Ravi", "phone": "9123456780"}, token=a)
    qa = await quote(showroom, a, type("X", (), {"customer": mine, "std": s.std}))
    for path in (f"/quotations/{qa['id']}", f"/customers/{mine['id']}"):
        assert (await showroom.get(f"{B}{path}", headers=H(b))).status_code == 404
        assert (await showroom.get(f"{B}{path}", headers=H(head))).status_code == 200
    assert (await showroom.get(f"{B}/quotations", headers=H(b))).json()["data"]["total"] == 0
    # Quoting an existing customer makes them visible to that salesperson.
    assert (await showroom.get(f"{B}/customers/{s.customer['id']}", headers=H(a))).status_code == 404
    # Head of Sales sees, but by default can't edit, others' quotations; the Owner can.
    r = await showroom.put(f"{B}/quotations/{qa['id']}/discounts", headers=H(head),
                           json={"company_discount": {"type": "AMOUNT", "value": "100"}})
    assert r.status_code == 403
    r = await showroom.put(f"{B}/quotations/{qa['id']}/discounts", headers=H(s.owner),
                           json={"company_discount": {"type": "AMOUNT", "value": "100"}})
    assert r.status_code == 200
    # Only the Owner deletes customers; salespersons can't add vehicles.
    assert (await showroom.delete(f"{B}/customers/{mine['id']}", headers=H(head))).status_code == 403
    r = await showroom.post(f"{B}/vehicles", headers=H(a), json={"model_id": s.std["model_id"], "name": "X",
                                                                 "ex_showroom_price": "1"})
    assert r.status_code == 403


async def test_issued_quotation_edits_in_place_with_reason_and_version(admin, showroom):
    s = await setup(admin, showroom)
    q = await quote(showroom, s.owner, s)
    url = f"{B}/quotations/{q['id']}"
    r = await showroom.put(f"{url}/status", headers=H(s.owner), json={"status": "ISSUED"})
    assert r.status_code == 200 and r.headers["etag"] == '"1"'
    body = {"company_discount": {"type": "AMOUNT", "value": "2000"}}
    r = await showroom.put(f"{url}/discounts", headers={**H(s.owner), "If-Match": '"1"'}, json=body)
    assert r.status_code == 422 and r.json()["error"]["code"] == "CHANGE_REASON_REQUIRED"
    r = await showroom.put(f"{url}/discounts", headers={**H(s.owner), "If-Match": '"1"'},
                           json={**body, "reason": "Matched a competitor"})
    assert r.status_code == 200 and r.json()["data"]["version"] == 2 and r.json()["data"]["number"] == q["number"]
    stale = await showroom.put(f"{url}/discounts", headers={**H(s.owner), "If-Match": '"1"'},
                               json={**body, "reason": "again"})
    assert stale.status_code == 412 and stale.json()["error"]["code"] == "PRECONDITION_FAILED"
    hist = (await showroom.get(f"{url}/discount-history", headers=H(s.owner))).json()["data"]
    assert hist[0]["field"] == "option1.company_discount" and hist[0]["reason"] == "Matched a competitor"


async def test_status_rules_history_and_tamper_detection(admin, showroom):
    s = await setup(admin, showroom)
    q = await quote(showroom, s.owner, s)
    url = f"{B}/quotations/{q['id']}"
    assert (await showroom.put(f"{url}/status", headers=H(s.owner), json={"status": "ACCEPTED"})).status_code == 409
    for status in ("ISSUED", "SENT", "ACCEPTED"):
        assert (await showroom.put(f"{url}/status", headers=H(s.owner), json={"status": status})).status_code == 200
    h = (await showroom.get(f"{url}/history", headers=H(s.owner))).json()["data"]
    ops = [e["operation"] for e in h["events"]]
    assert ops == ["CREATE", "STATUS_CHANGE", "STATUS_CHANGE", "CUSTOMER_ACCEPTANCE", "DOCUMENT_GENERATED"]
    assert h["integrity_ok"] is True
    docs = (await showroom.get(f"{url}/documents", headers=H(s.owner))).json()["data"]
    assert len(docs) == 1  # the accepted PDF was preserved

    # The runtime role can't rewrite history...
    async with control_sessionmaker()() as c:
        row = await c.get(TenantDatabase, uuid.UUID(s.tenant["id"]))
    st = get_settings()
    conn = await asyncpg.connect(host=st.db_host, port=st.db_port, user=row.runtime_role_name,
                                 password=secret_store().get(row.runtime_secret_ref), database=row.database_name)
    try:
        try:
            await conn.execute("UPDATE quotation_audit_events SET change_reason = 'x'")
            raise AssertionError("runtime role could update audit events")
        except asyncpg.InsufficientPrivilegeError:
            pass
    finally:
        await conn.close()
    # ...and if someone with owner rights does, the chain shows it.
    conn = await asyncpg.connect(host=st.db_host, port=st.db_port, user=row.owner_role_name,
                                 password=owner_secret_store().get(row.owner_secret_ref), database=row.database_name)
    try:
        await conn.execute("UPDATE quotation_audit_events SET commercial_data = jsonb_set(commercial_data, "
                           "'{state,payment_mode}', '\"FINANCE\"') WHERE sequence_number = 1")
    finally:
        await conn.close()
    assert (await showroom.get(f"{url}/history", headers=H(s.owner))).json()["data"]["integrity_ok"] is False
    await assert_blocked(showroom, s, q["id"], docs[0]["id"])


async def assert_blocked(showroom, s, quotation_id, document_id):
    """A quotation with damaged history can't be viewed, printed, changed or sent."""
    url, h = f"{B}/quotations/{quotation_id}", {**H(s.owner), "If-Match": '"1"'}
    body = {"company_discount": {"type": "AMOUNT", "value": "1"}, "reason": "x"}
    for r in (await showroom.get(url, headers=h), await showroom.get(f"{url}/pdf", headers=h),
              await showroom.get(f"{url}/documents/{document_id}/pdf", headers=h),
              await showroom.put(f"{url}/discounts", headers=h, json=body),
              await showroom.put(f"{url}/status", headers=h, json={"status": "CANCELLED"})):
        assert r.status_code == 500 and r.json()["error"]["code"] == "AUDIT_INTEGRITY_COMPROMISED", r.text
    assert (await showroom.get(f"{B}/quotations", headers=h)).status_code == 200  # the rest keeps working


async def test_missing_newest_events_and_edited_snapshots_are_found(admin, showroom):
    s = await setup(admin, showroom)
    async with control_sessionmaker()() as c:
        row = await c.get(TenantDatabase, uuid.UUID(s.tenant["id"]))
    st = get_settings()
    for damage in ("DELETE FROM quotation_audit_events WHERE quotation_id = $1 AND sequence_number = "
                   "(SELECT max(sequence_number) FROM quotation_audit_events WHERE quotation_id = $1)",
                   "UPDATE quotation_state_snapshots SET commercial_snapshot = commercial_snapshot || "
                   "'{\"notes\": \"changed\"}' WHERE quotation_id = $1",
                   "UPDATE quotation_documents SET content_hash = repeat('0', 64) WHERE quotation_id = $1"):
        q = await quote(showroom, s.owner, s, compare_variant_id=s.dlx["id"], notes="Prefers blue")
        url = f"{B}/quotations/{q['id']}"
        for status in ("ISSUED", "ACCEPTED"):
            assert (await showroom.put(f"{url}/status", headers=H(s.owner), json={"status": status})).status_code == 200
        doc = (await showroom.get(f"{url}/documents", headers=H(s.owner))).json()["data"][0]
        assert (await showroom.get(url, headers=H(s.owner))).status_code == 200
        conn = await asyncpg.connect(host=st.db_host, port=st.db_port, user=row.owner_role_name,
                                     password=owner_secret_store().get(row.owner_secret_ref), database=row.database_name)
        try:
            await conn.execute(damage, uuid.UUID(q["id"]))
        finally:
            await conn.close()
        await assert_blocked(showroom, s, q["id"], doc["id"])


async def test_viewing_while_someone_edits_never_reports_damage(admin, showroom):
    s = await setup(admin, showroom)
    q = await quote(showroom, s.owner, s)
    url = f"{B}/quotations/{q['id']}"

    async def edits():
        for n in range(1, 9):
            r = await showroom.put(f"{url}/discounts", headers=H(s.owner),
                                   json={"company_discount": {"type": "AMOUNT", "value": str(n)}})
            assert r.status_code == 200, r.text

    async def views():
        for _ in range(25):
            assert (await showroom.get(url, headers=H(s.owner))).status_code == 200

    await asyncio.gather(edits(), views(), views())


async def test_every_change_must_say_which_version_it_is_based_on(admin, showroom):
    s = await setup(admin, showroom)
    q = await quote(showroom, s.owner, s)
    none = {**H(s.owner), "If-Match": ""}
    lead = (await showroom.post(f"{B}/leads", headers=H(s.owner), json={"customer_id": s.customer["id"]})).json()["data"]
    for path, body in ((f"quotations/{q['id']}/status", {"status": "ISSUED"}),
                       (f"quotations/{q['id']}/discounts", {"company_discount": {"type": "AMOUNT", "value": "5"}}),
                       (f"quotations/{q['id']}", {"customer_id": s.customer["id"], "variant_id": s.std["id"]}),
                       (f"leads/{lead['id']}/status", {"to_status": "CONTACTED"}),
                       (f"leads/{lead['id']}/assign", {"assigned_to": None}), (f"leads/{lead['id']}", {"notes": "x"})):
        r = await showroom.put(f"{B}/{path}", headers=none, json=body)
        assert r.status_code == 428 and r.json()["error"]["code"] == "PRECONDITION_REQUIRED", path
    # A price change made meanwhile isn't accepted unseen.
    await showroom.put(f"{B}/quotations/{q['id']}/discounts", headers=H(s.owner),
                       json={"company_discount": {"type": "AMOUNT", "value": "5"}})
    r = await showroom.put(f"{B}/quotations/{q['id']}/status", headers={**H(s.owner), "If-Match": '"1"'},
                           json={"status": "ISSUED"})
    assert r.status_code == 412


async def test_printing_uses_the_stored_pdf_per_version(admin, showroom):
    s = await setup(admin, showroom)
    q = await quote(showroom, s.owner, s)
    url = f"{B}/quotations/{q['id']}"
    draft = await showroom.get(f"{url}/pdf", headers=H(s.owner))
    assert draft.status_code == 200 and draft.content.startswith(b"%PDF")
    assert (await showroom.get(f"{url}/documents", headers=H(s.owner))).json()["data"] == []  # drafts aren't stored
    await showroom.put(f"{url}/status", headers=H(s.owner), json={"status": "ISSUED"})
    first = await showroom.get(f"{url}/pdf", headers=H(s.owner))
    again = await showroom.get(f"{url}/pdf", headers=H(s.owner))
    assert first.content == again.content
    await showroom.put(f"{url}/discounts", headers=H(s.owner),
                       json={"company_discount": {"type": "AMOUNT", "value": "700"}, "reason": "Loyalty"})
    third = await showroom.get(f"{url}/pdf", headers=H(s.owner))
    docs = (await showroom.get(f"{url}/documents", headers=H(s.owner))).json()["data"]
    assert [d["version"] for d in docs] == [2, 1] and third.content != first.content
    old = await showroom.get(f"{url}/documents/{docs[1]['id']}/pdf", headers=H(s.owner))
    assert old.content == first.content


async def test_read_only_showroom_refuses_writes_but_allows_reads(admin, showroom):
    s = await setup(admin, showroom)
    q = await quote(showroom, s.owner, s)
    await assign(admin, s.tok, s.tenant["id"], await plan(admin, s.tok, {}), status="CANCELLED")
    r = await showroom.post(f"{B}/customers", headers=H(s.owner), json={"name": "New", "phone": "9000000001"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "SHOWROOM_READ_ONLY"
    assert (await showroom.get(f"{B}/quotations/{q['id']}", headers=H(s.owner))).status_code == 200
    assert (await showroom.get(f"{B}/customers", headers=H(s.owner))).status_code == 200


async def test_catalogue_duplicates_and_atomic_reservation(admin, showroom):
    s = await setup(admin, showroom)
    r = await showroom.post(f"{B}/catalog/brands", headers=H(s.owner), json={"name": "VELO"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "DUPLICATE"
    unit = await s.post("/inventory", {"variant_id": s.std["id"], "chassis_number": "me4ab123"})
    assert unit["chassis_number"] == "ME4AB123"
    results = await asyncio.gather(*(showroom.post(f"{B}/inventory/{unit['id']}/reserve", headers=H(s.owner), json={})
                                     for _ in range(4)))
    assert sorted(r.status_code for r in results) == [200, 409, 409, 409]
    summary = (await showroom.get(f"{B}/inventory/summary/{s.std['id']}", headers=H(s.owner))).json()["data"]
    assert summary == {"available": 0, "reserved": 1, "sold": 0}


async def test_phone_numbers_are_normalised_and_validated(admin, showroom):
    s = await setup(admin, showroom)
    assert s.customer["phone"] == "+919876543210" and s.customer["whatsapp_consent"] is True
    r = await showroom.post(f"{B}/customers", headers=H(s.owner), json={"name": "Bad", "phone": "12345"})
    assert r.status_code == 422


# ---------- edits keep the quotation's own prices (review finding H1) ----------

async def runtime_conn(s):
    """A direct connection as the showroom's runtime role (the same rights the API has)."""
    async with control_sessionmaker()() as c:
        row = await c.get(TenantDatabase, uuid.UUID(s.tenant["id"]))
    st = get_settings()
    return await asyncpg.connect(host=st.db_host, port=st.db_port, user=row.runtime_role_name,
                                 password=secret_store().get(row.runtime_secret_ref), database=row.database_name)


async def test_discount_change_keeps_stored_prices_after_catalogue_changes(admin, showroom):
    s = await setup(admin, showroom)
    q = await quote(showroom, s.owner, s, accessory_ids=[s.guard["id"]], offer_id=s.offer["id"])
    url = f"{B}/quotations/{q['id']}"
    await showroom.put(f"{url}/status", headers=H(s.owner), json={"status": "ISSUED"})
    # The catalogue moves on: new price, the offer ends, the accessory is repriced, the vehicle is retired.
    r = await showroom.put(f"{B}/vehicles/{s.std['id']}", headers=H(s.owner), json={
        "model_id": s.std["model_id"], "name": "Standard", "ex_showroom_price": "85000.00",
        "insurance_price": "6100.00", "rto_price": "7100.00"})
    assert r.status_code == 200
    conn = await runtime_conn(s)
    try:
        await conn.execute("UPDATE offers SET valid_to = current_date - 5, valid_from = current_date - 10")
        await conn.execute("UPDATE accessories SET price = 9999")
    finally:
        await conn.close()
    assert (await showroom.delete(f"{B}/vehicles/{s.std['id']}", headers=H(s.owner))).status_code == 200

    r = await showroom.put(f"{url}/discounts", headers=H(s.owner),
                           json={"company_discount": {"type": "AMOUNT", "value": "1500"}, "reason": "Goodwill"})
    assert r.status_code == 200, r.text
    before, after = q["primary"], r.json()["data"]["primary"]
    for key in ("ex_showroom_price", "insurance_price", "rto_price", "accessories_total", "on_road_price",
                "offer_discount"):
        assert after[key] == before[key], key
    assert after["company_discount"]["amount"] == "1500.00"
    assert after["final_price"] == f"{float(before['final_price']) - 1500:.2f}"
    changed = {c["field"] for c in (await showroom.get(f"{url}/discount-history", headers=H(s.owner))).json()["data"]}
    assert changed == {"option1.company_discount"}


async def test_full_edit_reprices_only_a_changed_vehicle(admin, showroom):
    s = await setup(admin, showroom)
    sport = await s.post("/vehicles", {"model_id": s.std["model_id"], "name": "Sport", "ex_showroom_price": "95000.00",
                                       "insurance_price": "7000.00", "rto_price": "8000.00"})
    q = await quote(showroom, s.owner, s, compare_variant_id=s.dlx["id"])
    url = f"{B}/quotations/{q['id']}"
    await showroom.put(f"{url}/status", headers=H(s.owner), json={"status": "ISSUED"})
    await showroom.put(f"{B}/vehicles/{s.std['id']}", headers=H(s.owner), json={
        "model_id": s.std["model_id"], "name": "Standard", "ex_showroom_price": "88000.00"})
    base = {"customer_id": s.customer["id"], "variant_id": s.std["id"], "compare_variant_id": s.dlx["id"]}

    # Same selection, new notes: no price moves, and no reason is needed.
    r = await showroom.put(url, headers=H(s.owner), json={**base, "notes": "Customer prefers blue"})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["primary"]["on_road_price"] == q["primary"]["on_road_price"]
    assert r.json()["data"]["comparison"]["on_road_price"] == q["comparison"]["on_road_price"]

    # Swapping the comparison vehicle prices only that option from today's catalogue (and needs a reason).
    swap = {**base, "compare_variant_id": sport["id"], "notes": "Customer prefers blue"}
    assert (await showroom.put(url, headers=H(s.owner), json=swap)).status_code == 422
    r = await showroom.put(url, headers=H(s.owner), json={**swap, "change_reason": "Customer asked for Sport"})
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["primary"]["ex_showroom_price"] == "80000.00"   # stored price kept, not today's 88000
    assert data["comparison"]["ex_showroom_price"] == "95000.00" and data["comparison"]["vehicle"].endswith("Sport")
