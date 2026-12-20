"""Audit fixes D4-D6: names can't be saved blank, a unit is held only for a real, open quotation of its vehicle,
and the stock summary of an unknown vehicle is "not found"."""
import uuid

from tests.conftest import H
from tests.test_quotations import B, quote, setup

A = "/api/v1/admin"


async def test_blank_names_are_refused_and_names_are_trimmed(admin, showroom):
    s = await setup(admin, showroom)
    for path, body in (("/customers", {"name": "   ", "phone": "9000000021"}),
                       ("/catalog/brands", {"name": "  "}),
                       ("/catalog/models", {"brand_id": str(uuid.uuid4()), "name": " "}),
                       ("/catalog/accessories", {"name": "\t ", "price": "10"}),
                       ("/offers", {"title": "   ", "type": "AMOUNT", "value": "10", "valid_from": "2026-12-01",
                                    "valid_to": "2026-12-31", "applies_to_all": True})):
        r = await showroom.post(f"{B}{path}", headers=H(s.owner), json=body)
        assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR", (path, r.text)
    r = await showroom.post(f"{B}/quotations", headers=H(s.owner), json={
        "customer_id": s.customer["id"], "variant_id": s.std["id"], "custom_items": [{"label": "  ", "amount": "5"}]})
    assert r.status_code == 422, r.text
    r = await admin.post(f"{A}/showrooms", headers=H(s.tok), json={"name": "    ", "owner_email": "b@example.com"})
    assert r.status_code == 422, r.text
    # Real names keep working, with the spaces around them removed.
    c = await s.post("/customers", {"name": "  Meera Joshi ", "phone": "9000000022"})
    assert c["name"] == "Meera Joshi"


async def test_a_unit_is_held_only_for_an_open_quotation_of_its_vehicle(admin, showroom):
    s = await setup(admin, showroom)
    unit = await s.post("/inventory", {"variant_id": s.std["id"], "chassis_number": "CHK0000001"})
    reserve = f"{B}/inventory/{unit['id']}/reserve"
    r = await showroom.post(reserve, headers=H(s.owner), json={"quotation_id": str(uuid.uuid4())})
    assert r.status_code == 404 and r.json()["error"]["message"] == "Quotation not found."
    other = await quote(showroom, s.owner, s, variant_id=s.dlx["id"])
    r = await showroom.post(reserve, headers=H(s.owner), json={"quotation_id": other["id"]})
    assert r.status_code == 422 and r.json()["error"]["code"] == "QUOTATION_VEHICLE_MISMATCH"
    closed = await quote(showroom, s.owner, s)
    r = await showroom.put(f"{B}/quotations/{closed['id']}/status", json={"status": "CANCELLED"},
                           headers={**H(s.owner), "If-Match": f'"{closed["version"]}"'})
    assert r.status_code == 200, r.text
    r = await showroom.post(reserve, headers=H(s.owner), json={"quotation_id": closed["id"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "QUOTATION_CLOSED"
    assert (await showroom.get(f"{B}/inventory/{unit['id']}", headers=H(s.owner))).json()["data"]["status"] == "AVAILABLE"
    good = await quote(showroom, s.owner, s)
    r = await showroom.post(reserve, headers=H(s.owner), json={"quotation_id": good["id"]})
    assert r.status_code == 200 and r.json()["data"]["status"] == "RESERVED", r.text
    # Without a quotation, reserving works as before.
    unit2 = await s.post("/inventory", {"variant_id": s.std["id"], "chassis_number": "CHK0000002"})
    assert (await showroom.post(f"{B}/inventory/{unit2['id']}/reserve", headers=H(s.owner), json={})).status_code == 200


async def test_stock_summary_of_an_unknown_vehicle_is_not_found(admin, showroom):
    s = await setup(admin, showroom)
    assert (await showroom.get(f"{B}/inventory/summary/{uuid.uuid4()}", headers=H(s.owner))).status_code == 404
    r = await showroom.get(f"{B}/inventory/summary/{s.std['id']}", headers=H(s.owner))
    assert r.status_code == 200 and r.json()["data"] == {"available": 0, "reserved": 0, "sold": 0}
