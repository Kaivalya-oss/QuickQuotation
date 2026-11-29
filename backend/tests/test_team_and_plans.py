"""Team management by role, the staff limit, and plan entitlements."""
import asyncio

from tests.conftest import PASSWORD, H, admin_token, unique
from tests.test_onboarding import A, S, open_showroom

INVITE = f"{S}/tenants/current/invitations"
USAGE = f"{S}/staff-usage"


async def invite(showroom, token, role="SALESPERSON", email=None):
    return await showroom.post(INVITE, headers=H(token), json={"email": email or f"{unique('staff')}@example.com",
                                                               "role": role})


async def join(showroom, owner_token, role="SALESPERSON") -> dict:
    r = await invite(showroom, owner_token, role)
    assert r.status_code == 201, r.text
    r = await showroom.post(f"{S}/invitations/accept", json={"token": r.json()["data"]["invitation_token"],
                                                             "password": PASSWORD, "full_name": "Staff"})
    assert r.status_code == 200, r.text
    return r.json()["data"]


async def plan(admin, admin_tok, features: dict, price="1500.00") -> str:
    code = f"P_{unique().upper()}"
    assert (await admin.post(f"{A}/plans", headers=H(admin_tok),
                             json={"code": code, "name": code, "price": price})).status_code == 201
    r = await admin.put(f"{A}/plans/{code}/entitlements", headers=H(admin_tok), json={"features": features})
    assert r.status_code == 200, r.text
    return code


async def assign(admin, admin_tok, tenant_id, code, status="ACTIVE"):
    assert (await admin.put(f"{A}/showrooms/{tenant_id}/subscription", headers=H(admin_tok),
                            json={"plan_code": code})).status_code == 200
    assert (await admin.put(f"{A}/showrooms/{tenant_id}/subscription/status", headers=H(admin_tok),
                            json={"status": status})).status_code == 200


async def test_head_of_sales_manages_salespersons_only(admin, showroom):
    tok = await admin_token(admin)
    _, owner = await open_showroom(admin, showroom, tok)
    head = await join(showroom, owner["access_token"], "HEAD_OF_SALES")
    h = head["access_token"]
    assert (await invite(showroom, h, "SALESPERSON")).status_code == 201
    for role in ("HEAD_OF_SALES", "OWNER"):
        assert (await invite(showroom, h, role)).status_code == 403
    sales = await join(showroom, owner["access_token"])
    sid = sales["active_tenant"]["membership_id"]
    assert (await showroom.post(f"{S}/tenants/current/members/{sid}/deactivate", headers=H(h))).status_code == 200
    # The deactivated Salesperson is signed out at once.
    assert (await showroom.get(f"{S}/me", headers=H(sales["access_token"]))).status_code == 401
    assert (await showroom.post(f"{S}/tenants/current/members/{sid}/reactivate", headers=H(h))).status_code == 200
    oid = owner["active_tenant"]["membership_id"]
    assert (await showroom.post(f"{S}/tenants/current/members/{oid}/deactivate", headers=H(h))).status_code == 403
    assert (await showroom.put(f"{S}/tenants/current/members/{sid}/role", headers=H(h),
                               json={"role": "HEAD_OF_SALES"})).status_code == 403
    # Salespersons can't see the team at all.
    sales = (await showroom.post(f"{S}/auth/login", json={"email": sales["user"]["email"], "password": PASSWORD})).json()["data"]
    assert (await showroom.get(f"{S}/tenants/current/members", headers=H(sales["access_token"]))).status_code == 403


async def test_last_owner_is_protected_and_nobody_changes_their_own_role(admin, showroom):
    tok = await admin_token(admin)
    _, owner = await open_showroom(admin, showroom, tok)
    o, oid = owner["access_token"], owner["active_tenant"]["membership_id"]
    r = await showroom.put(f"{S}/tenants/current/members/{oid}/role", headers=H(o), json={"role": "SALESPERSON"})
    assert r.status_code == 409
    second = await join(showroom, o, "OWNER")
    sid = second["active_tenant"]["membership_id"]
    s2 = second["access_token"]
    assert (await showroom.post(f"{S}/tenants/current/members/{oid}/deactivate", headers=H(s2))).status_code == 200
    r = await showroom.post(f"{S}/tenants/current/members/{sid}/deactivate", headers=H(s2))
    assert r.status_code == 409


async def test_base_staff_limit_is_five_and_owners_dont_count(admin, showroom):
    tok = await admin_token(admin)
    _, owner = await open_showroom(admin, showroom, tok)
    o = owner["access_token"]
    for role in ("HEAD_OF_SALES", "SALESPERSON", "SALESPERSON", "SALESPERSON", "SALESPERSON"):
        assert (await invite(showroom, o, role)).status_code == 201
    refused = await invite(showroom, o)
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "PLAN_STAFF_LIMIT"
    assert refused.json()["error"]["details"] == {"limit": 5, "count": 5}
    assert (await invite(showroom, o, "OWNER")).status_code == 201
    assert (await showroom.get(USAGE, headers=H(o))).json()["data"] == {"count": 5, "limit": 5, "over_limit": False}


async def test_concurrent_invitations_cant_pass_the_limit(admin, showroom):
    tok = await admin_token(admin)
    _, owner = await open_showroom(admin, showroom, tok)
    o = owner["access_token"]
    for _ in range(4):
        assert (await invite(showroom, o)).status_code == 201
    results = await asyncio.gather(*(invite(showroom, o) for _ in range(4)))
    assert sorted(r.status_code for r in results) == [201, 403, 403, 403]


async def test_plan_limit_downgrade_keeps_everyone_and_blocks_new_staff(admin, showroom):
    tok = await admin_token(admin)
    created, owner = await open_showroom(admin, showroom, tok)
    o = owner["access_token"]
    await assign(admin, tok, created["id"], await plan(admin, tok, {"team.max_staff": 7}))
    staff = [await join(showroom, o) for _ in range(7)]
    assert (await invite(showroom, o)).status_code == 403

    await assign(admin, tok, created["id"], await plan(admin, tok, {"team.max_staff": 5}))
    assert (await showroom.get(USAGE, headers=H(o))).json()["data"] == {"count": 7, "limit": 5, "over_limit": True}
    for person in staff:  # nobody loses access
        assert (await showroom.get(f"{S}/me", headers=H(person["access_token"]))).status_code == 200
    assert (await invite(showroom, o)).status_code == 403

    ids = [p["active_tenant"]["membership_id"] for p in staff]
    for mid in ids[:3]:
        assert (await showroom.post(f"{S}/tenants/current/members/{mid}/deactivate", headers=H(o))).status_code == 200
    # Back under the limit: one place free. Reactivating would then exceed it again.
    assert (await invite(showroom, o)).status_code == 201
    r = await showroom.post(f"{S}/tenants/current/members/{ids[0]}/reactivate", headers=H(o))
    assert r.status_code == 403 and r.json()["error"]["code"] == "PLAN_STAFF_LIMIT"


async def test_lapsed_subscription_falls_back_to_base_limits(admin, showroom):
    tok = await admin_token(admin)
    created, owner = await open_showroom(admin, showroom, tok)
    code = await plan(admin, tok, {"team.max_staff": 9, "comm.whatsapp": True})
    await assign(admin, tok, created["id"], code)
    ent = (await showroom.get(f"{S}/entitlements", headers=H(owner["access_token"]))).json()["data"]
    assert ent["limits"]["team.max_staff"] == 9 and ent["features"]["comm.whatsapp"] and ent["standing"] == "ACTIVE"
    await assign(admin, tok, created["id"], code, status="CANCELLED")
    ent = (await showroom.get(f"{S}/entitlements", headers=H(owner["access_token"]))).json()["data"]
    assert ent["limits"]["team.max_staff"] == 5 and not ent["features"]["comm.whatsapp"]
    assert ent["standing"] == "READ_ONLY" and ent["features"]["quotations.core"]


async def test_entitlement_editing_is_validated(admin):
    tok = await admin_token(admin)
    code = await plan(admin, tok, {})
    for bad in ({"no.such.feature": True}, {"quotations.core": False}, {"team.max_staff": -1},
                {"team.max_staff": True}, {"comm.whatsapp": 3}):
        r = await admin.put(f"{A}/plans/{code}/entitlements", headers=H(tok), json={"features": bad})
        assert r.status_code == 422, bad


async def test_owner_sees_subscription_others_dont(admin, showroom):
    tok = await admin_token(admin)
    created, owner = await open_showroom(admin, showroom, tok)
    await assign(admin, tok, created["id"], await plan(admin, tok, {}, price="1850.00"))
    r = await showroom.get(f"{S}/subscription", headers=H(owner["access_token"]))
    assert r.json()["data"]["price"] == "1850.00" and r.json()["data"]["status"] == "ACTIVE"
    head = await join(showroom, owner["access_token"], "HEAD_OF_SALES")
    assert (await showroom.get(f"{S}/subscription", headers=H(head["access_token"]))).status_code == 403


async def test_seeded_plans_match_the_pricing(admin):
    from scripts.seed_plans import seed

    tok = await admin_token(admin)
    await seed()
    await seed()  # idempotent
    plans = {p["code"]: p["price"] for p in (await admin.get(f"{A}/plans", headers=H(tok))).json()["data"]}
    assert plans == {"BASIC": "1500.00", "INTERMEDIATE": "1850.00", "ADVANCED": "2000.00"}
    basic = (await admin.get(f"{A}/plans/BASIC/entitlements", headers=H(tok))).json()["data"]["features"]
    assert basic["team.max_staff"] == 5 and "analytics.conversion_funnel" not in basic
