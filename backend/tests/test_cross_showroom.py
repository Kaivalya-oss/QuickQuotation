"""Cross-showroom access through the API: a member of showroom A, knowing every id that belongs to showroom B,
can't read, change or list any of it. Each showroom's data lives in its own database, chosen only from the
caller's session, so B's ids simply don't exist from A's side (404, never 403, so nothing is confirmed)."""
from tests.conftest import H, admin_token
from tests.test_quotations import B, quote, setup
from tests.test_team_and_plans import S, join


async def two_showrooms(admin, showroom):
    tok = await admin_token(admin)
    a = await setup(admin, showroom, tok)
    b = await setup(admin, showroom, tok)
    b.quote = await quote(showroom, b.owner, b)
    url = f"{B}/quotations/{b.quote['id']}"
    assert (await showroom.put(f"{url}/status", headers=H(b.owner), json={"status": "ISSUED"})).status_code == 200
    assert (await showroom.get(f"{url}/pdf", headers=H(b.owner))).status_code == 200
    b.doc = (await showroom.get(f"{url}/documents", headers=H(b.owner))).json()["data"][0]
    b.unit = await b.post("/inventory", {"variant_id": b.std["id"], "chassis_number": "BSHOWROOM001"})
    b.member = await join(showroom, b.owner)
    return a, b


async def test_showroom_a_cannot_read_or_change_showroom_b_records(admin, showroom):
    a, b = await two_showrooms(admin, showroom)
    qid = b.quote["id"]
    discounts = {"company_discount": {"type": "AMOUNT", "value": "1"}, "reason": "x"}
    edit = {"customer_id": b.customer["id"], "variant_id": b.std["id"]}
    attempts = [
        ("GET", f"{B}/quotations/{qid}", None),
        ("PUT", f"{B}/quotations/{qid}", edit),
        ("PUT", f"{B}/quotations/{qid}/discounts", discounts),
        ("PUT", f"{B}/quotations/{qid}/status", {"status": "CANCELLED"}),
        ("GET", f"{B}/quotations/{qid}/history", None),
        ("GET", f"{B}/quotations/{qid}/discount-history", None),
        ("GET", f"{B}/quotations/{qid}/pdf", None),
        ("GET", f"{B}/quotations/{qid}/documents", None),
        ("GET", f"{B}/quotations/{qid}/documents/{b.doc['id']}/pdf", None),
        ("GET", f"{B}/customers/{b.customer['id']}", None),
        ("PUT", f"{B}/customers/{b.customer['id']}", {"name": "Taken", "phone": "9000000002"}),
        ("DELETE", f"{B}/customers/{b.customer['id']}", None),
        ("GET", f"{B}/vehicles/{b.std['id']}", None),
        ("PUT", f"{B}/vehicles/{b.std['id']}", {"model_id": b.std["model_id"], "name": "X", "ex_showroom_price": "1"}),
        ("DELETE", f"{B}/vehicles/{b.std['id']}", None),
        ("GET", f"{B}/inventory/{b.unit['id']}", None),
        ("POST", f"{B}/inventory/{b.unit['id']}/reserve", {}),
        ("POST", f"{B}/inventory/{b.unit['id']}/release", None),
    ]
    for method, path, body in attempts:
        r = await showroom.request(method, path, headers=H(a.owner), json=body)
        assert r.status_code == 404, (method, path, r.status_code, r.text)
        assert r.json()["error"]["code"] == "NOT_FOUND"

    # B's records are untouched.
    r = await showroom.get(f"{B}/quotations/{qid}", headers=H(b.owner))
    assert r.json()["data"]["status"] == "ISSUED" and r.json()["data"]["version"] == 1
    assert (await showroom.get(f"{B}/customers/{b.customer['id']}", headers=H(b.owner))).json()["data"]["name"] == \
        "Asha Rao"
    assert (await showroom.get(f"{B}/inventory/{b.unit['id']}", headers=H(b.owner))).json()["data"]["status"] == \
        "AVAILABLE"


async def test_showroom_a_cannot_use_showroom_b_ids_in_its_own_records(admin, showroom):
    a, b = await two_showrooms(admin, showroom)
    for body in ({"customer_id": b.customer["id"], "variant_id": a.std["id"]},
                 {"customer_id": a.customer["id"], "variant_id": b.std["id"]},
                 {"customer_id": a.customer["id"], "variant_id": a.std["id"], "compare_variant_id": b.dlx["id"]}):
        r = await showroom.post(f"{B}/quotations", headers=H(a.owner), json=body)
        assert r.status_code == 404, body
    r = await showroom.post(f"{B}/catalog/models", headers=H(a.owner), json={"brand_id": a.std["model_id"],
                                                                          "name": "Nope"})
    assert r.status_code == 404
    r = await showroom.post(f"{B}/inventory", headers=H(a.owner), json={"variant_id": b.std["id"],
                                                                     "chassis_number": "ASHOWROOM001"})
    assert r.status_code == 404


async def test_lists_and_searches_only_show_the_callers_showroom(admin, showroom):
    a, b = await two_showrooms(admin, showroom)
    assert (await showroom.get(f"{B}/quotations", headers=H(a.owner))).json()["data"]["total"] == 0
    assert (await showroom.get(f"{B}/quotations?search={b.quote['number']}", headers=H(a.owner))).json()["data"][
        "total"] == 0
    a_customers = (await showroom.get(f"{B}/customers", headers=H(a.owner))).json()["data"]["items"]
    assert [c["id"] for c in a_customers] == [a.customer["id"]]
    a_vehicles = {v["id"] for v in (await showroom.get(f"{B}/vehicles", headers=H(a.owner))).json()["data"]["items"]}
    assert a_vehicles == {a.std["id"], a.dlx["id"]}
    assert (await showroom.get(f"{B}/inventory", headers=H(a.owner))).json()["data"]["total"] == 0


async def test_client_supplied_showroom_ids_are_ignored(admin, showroom):
    """Headers, query strings and body fields naming showroom B change nothing: A's session decides."""
    a, b = await two_showrooms(admin, showroom)
    tricks = {"X-Tenant-ID": b.tenant["id"], "X-Showroom-ID": b.tenant["id"], **H(a.owner)}
    r = await showroom.get(f"{B}/quotations/{b.quote['id']}?tenant_id={b.tenant['id']}", headers=tricks)
    assert r.status_code == 404
    r = await showroom.get(f"{B}/customers?tenant_id={b.tenant['id']}", headers=tricks)
    assert [c["id"] for c in r.json()["data"]["items"]] == [a.customer["id"]]
    r = await showroom.post(f"{B}/customers", headers=tricks, json={"name": "Planted", "phone": "9000000003",
                                                                    "tenant_id": b.tenant["id"]})
    assert r.status_code == 201
    b_names = [c["name"] for c in (await showroom.get(f"{B}/customers", headers=H(b.owner))).json()["data"]["items"]]
    assert "Planted" not in b_names


async def test_team_routes_refuse_another_showrooms_members(admin, showroom):
    a, b = await two_showrooms(admin, showroom)
    mid = b.member["active_tenant"]["membership_id"]
    for method, path, body in (("POST", f"{S}/tenants/current/members/{mid}/deactivate", None),
                               ("POST", f"{S}/tenants/current/members/{mid}/reactivate", None),
                               ("PUT", f"{S}/tenants/current/members/{mid}/role", {"role": "HEAD_OF_SALES"})):
        r = await showroom.request(method, path, headers=H(a.owner), json=body)
        assert r.status_code == 404, (path, r.text)
    a_members = (await showroom.get(f"{S}/tenants/current/members", headers=H(a.owner))).json()["data"]
    assert mid not in {m["id"] for m in a_members}
    # B's member is still active and signed in.
    assert (await showroom.get(f"{S}/me", headers=H(b.member["access_token"]))).status_code == 200
