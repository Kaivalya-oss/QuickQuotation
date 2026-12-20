"""Editing offers and accessories, and deleting an uploaded logo."""
from datetime import date, timedelta

from tests.conftest import H
from tests.test_branding import BASIC, P, issued_pdf, png
from tests.test_leads import team
from tests.test_quotations import B, quote


async def test_accessories_can_be_edited_and_switched_off(admin, showroom):
    s = await team(admin, showroom)
    q = await quote(showroom, s.owner, s, accessory_ids=[s.guard["id"]])
    u = f"{B}/catalog/accessories/{s.guard['id']}"
    body = {"name": " Crash guard (steel) ", "price": "1500.00", "variant_ids": [s.std["id"]]}
    assert (await showroom.put(u, headers=H(s.sp1["tok"]), json=body)).status_code == 403
    r = await showroom.put(u, headers=H(s.owner), json=body)
    assert r.status_code == 200, r.text
    assert (r.json()["data"]["name"], r.json()["data"]["price"]) == ("Crash guard (steel)", "1500.00")
    assert r.json()["data"]["variant_ids"] == [s.std["id"]]
    # It no longer fits the Deluxe.
    fits = (await showroom.get(f"{B}/catalog/accessories?variant_id={s.dlx['id']}", headers=H(s.owner))).json()["data"]
    assert fits == []
    # The quotation made before keeps its old name and price.
    old = (await showroom.get(f"{B}/quotations/{q['id']}", headers=H(s.owner))).json()["data"]
    assert old["primary"]["accessories"][0]["price"] == "1200.00", old["primary"]["accessories"]
    # Switched off: gone from everyone's list, still listed for a manager who asks.
    r = await showroom.put(u, headers=H(s.owner), json={**body, "is_active": False})
    assert r.status_code == 200
    assert (await showroom.get(f"{B}/catalog/accessories", headers=H(s.owner))).json()["data"] == []
    every = (await showroom.get(f"{B}/catalog/accessories?include_inactive=true", headers=H(s.owner))).json()["data"]
    assert [a["is_active"] for a in every] == [False]
    assert (await showroom.get(f"{B}/catalog/accessories?include_inactive=true",
                               headers=H(s.sp1["tok"]))).json()["data"] == []
    assert (await showroom.put(f"{B}/catalog/accessories/{s.offer['id']}", headers=H(s.owner),
                               json=body)).status_code == 404


async def test_offers_can_be_edited(admin, showroom):
    s = await team(admin, showroom)
    q = await quote(showroom, s.owner, s, offer_id=s.offer["id"])
    u = f"{B}/offers/{s.offer['id']}"
    today = date.today()
    body = {"title": "Festive 10%", "type": "PERCENTAGE", "value": "10", "valid_from": str(today),
            "valid_to": str(today + timedelta(5)), "applies_to_all": True}
    assert (await showroom.put(u, headers=H(s.sp1["tok"]), json=body)).status_code == 403
    r = await showroom.put(u, headers=H(s.owner), json=body)
    assert r.status_code == 200, r.text
    assert (r.json()["data"]["title"], r.json()["data"]["value"], r.json()["data"]["applies_to_all"]) == \
        ("Festive 10%", "10.00", True)
    for bad in ({**body, "value": "150"}, {**body, "valid_to": str(today - timedelta(1))}):
        assert (await showroom.put(u, headers=H(s.owner), json=bad)).status_code == 422
    # The quotation made before keeps its 5%: 4,000 off 80,000.
    old = (await showroom.get(f"{B}/quotations/{q['id']}", headers=H(s.owner))).json()["data"]
    assert old["primary"]["offer_discount"] == "4000.00", old["primary"]
    new = await quote(showroom, s.owner, s, offer_id=s.offer["id"])
    assert new["primary"]["offer_discount"] == "8000.00"
    # Switched off: no longer offered.
    await showroom.put(u, headers=H(s.owner), json={**body, "is_active": False})
    assert (await showroom.get(f"{B}/offers", headers=H(s.owner))).json()["data"] == []
    assert (await showroom.put(f"{B}/offers/{s.guard['id']}", headers=H(s.owner), json=body)).status_code == 404


async def test_a_logo_can_be_deleted(admin, showroom):
    s = await team(admin, showroom)
    logo = (await showroom.post(f"{P}/logo", headers=H(s.owner),
                                files={"file": ("l.png", png(), "image/png")})).json()["data"]["logo_id"]
    assert (await showroom.put(P, headers=H(s.owner), json={**BASIC, "logo_file_id": logo})).status_code == 200
    _, with_logo = await issued_pdf(showroom, s)
    assert b"/Subtype /Image" in with_logo
    assert (await showroom.delete(f"{P}/logo/{logo}", headers=H(s.sp1["tok"]))).status_code == 403
    r = await showroom.delete(f"{P}/logo/{logo}", headers=H(s.owner))
    assert r.status_code == 200, r.text
    assert (r.json()["data"]["logo_file_id"], r.json()["data"]["show_logo"]) == (None, False)
    assert (await showroom.get(f"{P}/logo/{logo}", headers=H(s.owner))).status_code == 404
    assert (await showroom.delete(f"{P}/logo/{logo}", headers=H(s.owner))).status_code == 404
    _, without = await issued_pdf(showroom, s)
    assert b"/Subtype /Image" not in without
    # The other settings stay.
    assert (await showroom.get(P, headers=H(s.owner))).json()["data"]["settings"]["display_name"] == BASIC["display_name"]
