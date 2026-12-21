"""Queuing quotation messages: plan, issue-first, idempotency, the monthly hard stop (also under concurrency),
WhatsApp consent and opt-out, who may send, and the usage view."""
import asyncio
import uuid
from datetime import datetime, timezone

from qq.messaging.policy import in_quiet_hours, period_key
from tests.conftest import H
from tests.test_leads import team
from tests.test_quotations import B, quote
from tests.test_team_and_plans import assign, plan

Q = f"{B}/quotations"
USAGE = "/api/v1/showroom/messaging/usage"


def key() -> dict:
    return {"Idempotency-Key": f"k-{uuid.uuid4().hex}"}


async def messaging_showroom(admin, showroom, email_limit=10, whatsapp_limit=10, tok=None):
    s = await team(admin, showroom, tok)
    code = await plan(admin, s.tok, {"comm.email": True, "comm.whatsapp": True,
                                     "comm.email_monthly_messages": email_limit,
                                     "comm.whatsapp_monthly_messages": whatsapp_limit})
    await assign(admin, s.tok, s.tenant["id"], code)
    s.buyer = (await showroom.post(f"{B}/customers", headers=H(s.owner), json={
        "name": "Ravi Kumar", "phone": "9877777777", "email": "ravi@example.com",
        "whatsapp_consent": True})).json()["data"]
    s.q = await issued(showroom, s, s.owner)
    return s


async def issued(showroom, s, token, customer=None):
    q = await quote(showroom, token, type("X", (), {"customer": customer or s.buyer, "std": s.std}))
    assert (await showroom.put(f"{Q}/{q['id']}/status", headers=H(token), json={"status": "ISSUED"})).status_code == 200
    return q


async def send(showroom, token, qid, channel="email", headers=None, **body):
    return await showroom.post(f"{Q}/{qid}/send-{channel}", headers={**H(token), **(headers or key())}, json=body)


async def test_needs_the_plan_and_an_issued_quotation(admin, showroom):
    s = await team(admin, showroom)
    q = await quote(showroom, s.owner, s)
    r = await send(showroom, s.owner, q["id"])
    assert r.status_code == 403 and r.json()["error"]["code"] == "PLAN_FEATURE_NOT_INCLUDED"
    code = await plan(admin, s.tok, {"comm.email": True, "comm.email_monthly_messages": 5})
    await assign(admin, s.tok, s.tenant["id"], code)
    r = await send(showroom, s.owner, q["id"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "QUOTATION_NOT_ISSUED"
    # The setup customer has no email address.
    await showroom.put(f"{Q}/{q['id']}/status", headers=H(s.owner), json={"status": "ISSUED"})
    r = await send(showroom, s.owner, q["id"])
    assert r.status_code == 422 and r.json()["error"]["code"] == "NO_EMAIL_ADDRESS"
    r = await send(showroom, s.owner, q["id"], email="other@example.com")
    assert r.status_code == 202 and r.json()["data"]["recipient"] == "other@example.com"
    # Missing Idempotency-Key is refused.
    r = await showroom.post(f"{Q}/{q['id']}/send-email", headers=H(s.owner), json={})
    assert r.status_code == 422


async def test_idempotency_key_returns_the_original(admin, showroom):
    s = await messaging_showroom(admin, showroom)
    k = key()
    first = await send(showroom, s.owner, s.q["id"], headers=k)
    again = await send(showroom, s.owner, s.q["id"], headers=k)
    assert first.status_code == 202 and again.status_code == 200
    assert first.json()["data"]["id"] == again.json()["data"]["id"]
    k2 = key()
    concurrent = await asyncio.gather(*(send(showroom, s.owner, s.q["id"], headers=k2) for _ in range(3)))
    assert len({r.json()["data"]["id"] for r in concurrent}) == 1
    msgs = (await showroom.get(f"{Q}/{s.q['id']}/messages", headers=H(s.owner))).json()["data"]
    assert len(msgs) == 2 and msgs[0]["history"][0]["status"] == "PENDING"
    # The stored PDF for the current version is attached.
    docs = (await showroom.get(f"{Q}/{s.q['id']}/documents", headers=H(s.owner))).json()["data"]
    assert msgs[0]["document_id"] == docs[0]["id"]


async def test_monthly_allowance_is_a_hard_stop_even_under_concurrency(admin, showroom):
    s = await messaging_showroom(admin, showroom, email_limit=3)
    results = await asyncio.gather(*(send(showroom, s.owner, s.q["id"]) for _ in range(6)))
    codes = sorted(r.status_code for r in results)
    assert codes == [202, 202, 202, 403, 403, 403]
    refused = next(r for r in results if r.status_code == 403).json()["error"]
    assert refused["code"] == "EMAIL_MONTHLY_QUOTA_EXHAUSTED" and refused["details"] == {"limit": 3, "used": 3}
    usage = (await showroom.get(USAGE, headers=H(s.sp1["tok"]))).json()["data"]["email"]
    assert (usage["limit"], usage["reserved"], usage["remaining"], usage["period"]) == (3, 3, 0, period_key())
    # WhatsApp has its own allowance.
    assert (await send(showroom, s.owner, s.q["id"], "whatsapp")).status_code == 202


async def test_whatsapp_needs_consent_and_honours_opt_out(admin, showroom):
    s = await messaging_showroom(admin, showroom)
    no_consent = (await showroom.post(f"{B}/customers", headers=H(s.owner), json={
        "name": "Anil", "phone": "9888888888"})).json()["data"]
    q = await issued(showroom, s, s.owner, no_consent)
    r = await send(showroom, s.owner, q["id"], "whatsapp")
    assert r.status_code == 403 and r.json()["error"]["code"] == "NO_WHATSAPP_CONSENT"
    conn_customer = s.buyer
    from tests.test_quotations import runtime_conn

    conn = await runtime_conn(s)
    try:
        await conn.execute("UPDATE customers SET opted_out_at = now() WHERE id = $1", uuid.UUID(conn_customer["id"]))
    finally:
        await conn.close()
    r = await send(showroom, s.owner, s.q["id"], "whatsapp")
    assert r.status_code == 403 and r.json()["error"]["code"] == "CUSTOMER_OPTED_OUT"
    assert (await send(showroom, s.owner, s.q["id"], "email")).status_code == 202  # email isn't affected


async def test_who_may_send(admin, showroom):
    s = await messaging_showroom(admin, showroom)
    mine = (await showroom.post(f"{B}/customers", headers=H(s.sp1["tok"]), json={
        "name": "Sita", "phone": "9899999999", "email": "sita@example.com"})).json()["data"]
    q = await issued(showroom, s, s.sp1["tok"], mine)
    assert (await send(showroom, s.sp2["tok"], q["id"])).status_code == 404     # not visible
    assert (await send(showroom, s.head["tok"], q["id"])).status_code == 403    # visible, not theirs
    assert (await send(showroom, s.owner, q["id"])).status_code == 202          # Owner: any
    assert (await send(showroom, s.sp1["tok"], q["id"])).status_code == 202     # their own


async def test_read_only_showrooms_cant_send(admin, showroom):
    s = await messaging_showroom(admin, showroom)
    await assign(admin, s.tok, s.tenant["id"], await plan(admin, s.tok, {}), status="CANCELLED")
    r = await send(showroom, s.owner, s.q["id"])
    assert r.status_code == 403 and r.json()["error"]["code"] == "SHOWROOM_READ_ONLY"


def test_quiet_hours_are_nine_pm_to_nine_am_ist():
    utc = lambda h, m=0: datetime(2026, 12, 1, h, m, tzinfo=timezone.utc)  # noqa: E731
    assert in_quiet_hours(utc(15, 30))       # 21:00 IST
    assert in_quiet_hours(utc(3, 29))        # 08:59 IST
    assert not in_quiet_hours(utc(3, 30))    # 09:00 IST
    assert not in_quiet_hours(utc(15, 29))   # 20:59 IST
    assert period_key(utc(18, 31)) == "2026-12" and period_key(datetime(2026, 11, 30, 18, 30, tzinfo=timezone.utc)) \
        == "2026-12"  # midnight IST on 1 Dec


async def test_whatsapp_is_refused_clearly_until_it_is_connected(admin, showroom, monkeypatch):
    from qq.messaging.providers import NotConfigured
    from qq.showroom import messaging_routes

    s = await messaging_showroom(admin, showroom)

    def none(channel):
        raise NotConfigured(channel)

    monkeypatch.setattr(messaging_routes, "provider_for", none)
    r = await send(showroom, s.owner, s.q["id"], "whatsapp")
    assert r.status_code == 409 and r.json()["error"]["code"] == "CHANNEL_NOT_AVAILABLE"
    assert (await showroom.get(f"{Q}/{s.q['id']}/messages", headers=H(s.owner))).json()["data"] == []
