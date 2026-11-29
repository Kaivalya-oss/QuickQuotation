"""Legal identity: only the Platform Admin verifies it; Owners request changes; validation; isolation."""
from tests.conftest import H, admin_token
from tests.test_leads import team
from tests.test_onboarding import A

S = "/api/v1/showroom/legal-identity"
IDENTITY = {"legal_name": "Velo Motors Private Limited", "trade_name": "Velo Motors", "gstin": "27AAPFU0939F1ZV",
            "address_line1": "12 MG Road", "city": "Pune", "state": "Maharashtra", "pincode": "411001"}


async def test_owner_requests_and_admin_approves(admin, showroom):
    s = await team(admin, showroom)
    assert (await showroom.get(S, headers=H(s.owner))).json()["data"] is None
    r = await showroom.post(f"{S}/change-requests", headers=H(s.owner),
                            json={"proposed": IDENTITY, "reason": "Initial registration"})
    assert r.status_code == 201 and r.json()["data"]["status"] == "PENDING"
    req = r.json()["data"]
    # Nothing changes until it's approved, and only one request may be pending.
    assert (await showroom.get(S, headers=H(s.owner))).json()["data"] is None
    again = await showroom.post(f"{S}/change-requests", headers=H(s.owner), json={"proposed": IDENTITY, "reason": "x2x"})
    assert again.status_code == 409 and again.json()["error"]["code"] == "REQUEST_PENDING"

    pending = (await admin.get(f"{A}/legal-identity-requests", headers=H(s.tok))).json()["data"]
    assert [p["id"] for p in pending] == [req["id"]]
    r = await admin.post(f"{A}/legal-identity-requests/{req['id']}/approve", headers=H(s.tok), json={})
    assert r.status_code == 200
    current = (await showroom.get(S, headers=H(s.owner))).json()["data"]
    assert current["gstin"] == "27AAPFU0939F1ZV" and current["verified_at"]
    assert (await admin.post(f"{A}/legal-identity-requests/{req['id']}/reject", headers=H(s.tok),
                             json={"reason": "late"})).status_code == 409


async def test_rejection_and_withdrawal(admin, showroom):
    s = await team(admin, showroom)
    req = (await showroom.post(f"{S}/change-requests", headers=H(s.owner),
                               json={"proposed": IDENTITY, "reason": "Registration"})).json()["data"]
    r = await admin.post(f"{A}/legal-identity-requests/{req['id']}/reject", headers=H(s.tok),
                         json={"reason": "GST certificate doesn't match"})
    assert r.json()["data"]["status"] == "REJECTED"
    assert (await showroom.get(S, headers=H(s.owner))).json()["data"] is None
    req2 = (await showroom.post(f"{S}/change-requests", headers=H(s.owner),
                                json={"proposed": IDENTITY, "reason": "Corrected"})).json()["data"]
    assert (await showroom.post(f"{S}/change-requests/{req2['id']}/withdraw", headers=H(s.owner))).json()["data"][
        "status"] == "WITHDRAWN"
    history = (await showroom.get(f"{S}/change-requests", headers=H(s.owner))).json()["data"]
    assert [h["status"] for h in history] == ["WITHDRAWN", "REJECTED"]


async def test_validation_and_roles(admin, showroom):
    s = await team(admin, showroom)
    for bad in ({"gstin": "27AAPFU0939F1ZX"}, {"gstin": "ABCDEFGHIJKLMNO"}, {"pincode": "011001"},
                {"legal_name": "X"}):
        r = await showroom.post(f"{S}/change-requests", headers=H(s.owner),
                                json={"proposed": {**IDENTITY, **bad}, "reason": "Test"})
        assert r.status_code == 422, bad
    # GSTIN is optional (not every showroom is registered); lower case is normalised.
    r = await admin.put(f"{A}/showrooms/{s.tenant['id']}/legal-identity", headers=H(s.tok),
                        json={**IDENTITY, "gstin": "27aapfu0939f1zv"})
    assert r.status_code == 200 and r.json()["data"]["gstin"] == "27AAPFU0939F1ZV"
    for person in (s.head, s.sp1):
        assert (await showroom.get(S, headers=H(person["tok"]))).status_code == 403
        assert (await showroom.post(f"{S}/change-requests", headers=H(person["tok"]),
                                    json={"proposed": IDENTITY, "reason": "Test"})).status_code == 403


async def test_requests_are_per_showroom(admin, showroom):
    tok = await admin_token(admin)
    a, b = await team(admin, showroom, tok), await team(admin, showroom, tok)
    req = (await showroom.post(f"{S}/change-requests", headers=H(b.owner),
                               json={"proposed": IDENTITY, "reason": "B's"})).json()["data"]
    assert (await showroom.post(f"{S}/change-requests/{req['id']}/withdraw", headers=H(a.owner))).status_code == 404
    assert (await showroom.get(f"{S}/change-requests", headers=H(a.owner))).json()["data"] == []
