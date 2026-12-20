"""Junk input gets an ordinary "invalid" answer, never a server error (audit D2): hidden null characters and broken
emoji anywhere, absurd page numbers, far-off years, and admin actions on a showroom that doesn't exist."""
import json
import uuid

from tests.conftest import H, admin_token
from tests.test_follow_ups import F, lead_for
from tests.test_leads import team
from tests.test_quotations import B

A = "/api/v1/admin"


def invalid(r) -> bool:
    return r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_hidden_and_broken_characters_are_refused(admin, showroom):
    s = await team(admin, showroom)
    # In a JSON body (also nested), in a search and in the path.
    assert invalid(await showroom.post(f"{B}/customers", headers=H(s.owner),
                                       json={"name": "Ra\x00vi", "phone": "9000000011"}))
    assert invalid(await showroom.get(f"{B}/customers?search=a%00b", headers=H(s.owner)))
    assert invalid(await showroom.get(f"{B}/customers/a%00b", headers=H(s.owner)))
    broken = '{"name": "Ravi \\ud83d", "phone": "9000000012"}'  # half an emoji, as JSON allows it to be written
    r = await showroom.post(f"{B}/customers", headers={**H(s.owner), "Content-Type": "application/json"},
                            content=broken)
    assert invalid(r) and "retype" in r.json()["error"]["message"]
    tok = s.tok  # team() has already set up the Platform Admin
    r = await admin.post(f"{A}/auth/mfa/verify", content=json.dumps({"mfa_token": "x" * 20 + "\ud83d", "code": "1"},
                                                                     ensure_ascii=True),
                         headers={"Content-Type": "application/json"})
    assert invalid(r)
    assert invalid(await admin.post(f"{A}/showrooms", headers=H(tok),
                                    json={"name": "Junk Motors", "owner_email": "j@example.com", "plan_code": "A\x00"}))
    # Ordinary text, emoji included, still goes through, and the body still reaches the endpoint intact.
    r = await showroom.post(f"{B}/customers", headers=H(s.owner), json={"name": "Ravi 🙂", "phone": "9000000013"})
    assert r.status_code == 201 and r.json()["data"]["name"] == "Ravi 🙂"


async def test_absurd_page_numbers_are_refused(admin, showroom):
    s = await team(admin, showroom)
    assert invalid(await showroom.get(f"{B}/customers?page=1000000000000", headers=H(s.owner)))
    assert (await showroom.get(f"{B}/customers?page=100000", headers=H(s.owner))).status_code == 200
    tok = s.tok  # team() has already set up the Platform Admin
    for path in ("/showrooms", "/activity", "/subscriptions"):
        assert invalid(await admin.get(f"{A}{path}?page=1000000000000", headers=H(tok))), path


async def test_far_off_years_are_refused(admin, showroom):
    s = await team(admin, showroom)
    lead = await lead_for(showroom, s, s.sp1)
    for when in ("0001-01-01T00:00:00+05:30", "9999-12-31T23:59:59-05:00"):
        r = await showroom.post(F, headers=H(s.owner), json={"lead_id": lead["id"], "type": "CALL", "scheduled_at": when})
        assert invalid(r), when
    for query in ("from=0001-01-01&to=0001-01-02", "from=9999-12-30&to=9999-12-31"):
        assert invalid(await showroom.get(f"{B}/reports/salesperson-activity?{query}", headers=H(s.owner))), query
        assert invalid(await showroom.get(f"{B}/insights/funnel?{query}", headers=H(s.owner))), query
    assert invalid(await showroom.get(f"{B}/test-rides?date=9999-12-31", headers=H(s.owner)))
    assert invalid(await showroom.get(f"{B}/reports/daily-export?date=0001-01-01", headers=H(s.owner)))
    assert (await showroom.get(f"{B}/reports/salesperson-activity?from=2026-12-01&to=2026-12-20",
                               headers=H(s.owner))).status_code == 200


async def test_admin_actions_on_a_missing_showroom_are_not_found(admin):
    tok = await admin_token(admin)
    missing = uuid.uuid4()
    actions = (("post", "owner-invitation", {}), ("post", "suspend", {"reason": "testing"}), ("post", "reactivate", None),
               ("post", "close", {"reason": "testing", "confirm_name": "Nobody"}), ("post", "reopen", None),
               ("put", "subscription", {"plan_code": "BASIC"}), ("put", "subscription/status", {"status": "ACTIVE"}))
    for method, path, body in actions:
        r = await getattr(admin, method)(f"{A}/showrooms/{missing}/{path}", headers=H(tok), json=body)
        assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND", (path, r.status_code, r.text)
