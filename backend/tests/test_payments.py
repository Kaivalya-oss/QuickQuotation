"""Paying online: plans, upgrades, moving down later, message credits, and what happens when a payment doesn't fit.
The pretend provider stands in for Razorpay; its real calls are checked against a stand-in server."""
import asyncio
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select

from qq import mail
from qq import payments as gateway
from qq.control.billing import add_months, ist_date, ist_midnight, term_price
from qq.control.db import control_sessionmaker
from qq.control.models import OnlineOrder, Subscription, SubscriptionPayment
from qq.control.orders import upgrade_price
from qq.jobs import payments, subscriptions
from qq.settings import get_settings
from tests.conftest import H
from tests.test_leads import team
from tests.test_onboarding import A
from tests.test_subscriptions import billed_showroom, can_write, pay
from tests.test_team_and_plans import plan

S = "/api/v1/showroom"
ORDERS, PLANS = f"{S}/payments/orders", f"{S}/plans"
collect = payments.run_once


@pytest.fixture(autouse=True)
def online(monkeypatch):
    monkeypatch.setattr(get_settings(), "payments_backend", "test")


async def order(showroom, token, **body):
    return await showroom.post(ORDERS, headers=H(token), json=body)


async def buy(showroom, token, **body) -> dict:
    r = await order(showroom, token, **body)
    assert r.status_code == 201, r.text
    o = r.json()["data"]
    assert (await showroom.post(f"{ORDERS}/{o['id']}/pretend", headers=H(token))).status_code == 200
    assert await collect() == 1
    return (await showroom.get(f"{ORDERS}/{o['id']}", headers=H(token))).json()["data"]


async def offers(showroom, s) -> dict:
    data = (await showroom.get(PLANS, headers=H(s.owner))).json()["data"]
    return {**data, "by": {p["code"]: p for p in data["plans"]}}


async def sub_of(s) -> Subscription:
    async with control_sessionmaker()() as c:
        return (await c.execute(select(Subscription).where(
            Subscription.tenant_id == s.tenant["id"]))).scalar_one()


# ---------- plans ----------

async def test_an_owner_on_trial_pays_and_is_live(admin, showroom):
    s = await team(admin, showroom)
    code = await plan(admin, s.tok, {}, price="1500.00")
    offer = (await offers(showroom, s))["by"][code]
    assert (offer["action"], offer["amount"]) == ("PAY", "1500.00")
    r = await order(showroom, s.owner, plan_code=code, months=3, amount="4275.00")
    o = r.json()["data"]
    # Nothing happens until the provider says it was paid, however often the browser asks.
    await showroom.post(f"{ORDERS}/{o['id']}/check", headers=H(s.owner))
    assert await collect() == 0
    assert (await showroom.get(PLANS, headers=H(s.owner))).json()["data"]["paid_until"] is None
    await showroom.post(f"{ORDERS}/{o['id']}/pretend", headers=H(s.owner))
    assert await collect() == 1 and await collect() == 0
    sub = await sub_of(s)
    assert sub.status == "ACTIVE" and sub.plan_code == code
    start = ist_midnight(ist_date(datetime.now(timezone.utc)))
    assert sub.current_period_end == add_months(start, 3)
    payment = (await showroom.get(f"{S}/subscription", headers=H(s.owner))).json()["data"]["payments"][0]
    assert payment["method"] == "ONLINE" and payment["amount"] == "4275.00" and payment["months"] == 3
    mail.SENT.clear()
    await subscriptions.send_queued()
    assert any("subscription active" in m.subject for m in mail.SENT)


async def test_a_read_only_showroom_pays_and_reopens_on_another_plan(admin, showroom):
    s = await billed_showroom(admin, showroom)
    assert (await pay(admin, s)).status_code == 201
    end = (await sub_of(s)).current_period_end
    await subscriptions.run_once(end + timedelta(days=11))
    assert await can_write(showroom, s) == 403
    other = await plan(admin, s.tok, {}, price="900.00")
    assert (await buy(showroom, s.owner, plan_code=other, amount="900.00"))["status"] == "DONE"
    assert await can_write(showroom, s) == 201 and (await sub_of(s)).plan_code == other


async def test_renewing_early_adds_to_the_end(admin, showroom):
    s = await billed_showroom(admin, showroom)
    await pay(admin, s)
    end = (await sub_of(s)).current_period_end
    assert (await offers(showroom, s))["by"][s.plan]["action"] == "RENEW"
    await buy(showroom, s.owner, plan_code=s.plan, months=3, amount="4275.00")
    assert (await sub_of(s)).current_period_end == add_months(end, 3)
    # Also when the plan has been withdrawn from sale, but only for those already on it.
    r = await admin.patch(f"{A}/plans/{s.plan}", headers=H(s.tok), json={"is_active": False})
    assert r.status_code == 200, r.text
    assert (await offers(showroom, s))["by"][s.plan]["action"] == "RENEW"
    assert (await buy(showroom, s.owner, plan_code=s.plan, amount="1500.00"))["status"] == "DONE"


async def test_longer_terms_cost_less(admin, showroom):
    s = await billed_showroom(admin, showroom)
    terms = (await offers(showroom, s))["by"][s.plan]["terms"]
    assert [(t["months"], t["discount_percent"], t["amount"], t["saving"]) for t in terms] == [
        (1, 0, "1500.00", "0.00"), (3, 5, "4275.00", "225.00"), (6, 15, "7650.00", "1350.00"), (12, 25, "13500.00", "4500.00")]
    # Only these lengths, and only at the discounted price.
    assert (await order(showroom, s.owner, plan_code=s.plan, months=2, amount="3000.00")).status_code == 422
    assert (await order(showroom, s.owner, plan_code=s.plan, months=12, amount="18000.00")).status_code == 409
    # Recorded by hand, the discounted price is the expected one.
    r = await pay(admin, s, amount="18000.00", months=12)
    assert r.status_code == 422 and r.json()["error"]["details"]["expected"] == "13500.00"
    paid = (await pay(admin, s, amount="13500.00", months=12)).json()["data"]["payment"]
    assert datetime.fromisoformat(paid["period_end"]) == add_months(datetime.fromisoformat(paid["period_start"]), 12)
    assert term_price(Decimal("1850"), 3) == Decimal("5272.50") and term_price(Decimal("0.70"), 6) == Decimal("3.57")
    # Asked for by request, the Platform Admin sees the length and the price.
    other = await plan(admin, s.tok, {}, price="2000.00")
    r = await showroom.post(f"{PLANS}/requests", headers=H(s.owner), json={"plan_code": other, "months": 6, "note": "Call me"})
    assert r.json()["data"]["note"] == "For 6 months: Rs 10200.00. Call me"
    assert (await showroom.post(f"{PLANS}/requests", headers=H(s.owner), json={"plan_code": other, "months": 4})).status_code == 422


async def test_moving_up_costs_the_difference_and_is_immediate(admin, showroom):
    s = await billed_showroom(admin, showroom)
    await pay(admin, s)
    dearer = await plan(admin, s.tok, {}, price="2500.00")
    end = (await sub_of(s)).current_period_end
    offer = (await offers(showroom, s))["by"][dearer]
    assert (offer["action"], offer["amount"]) == ("UPGRADE", "1000.00")  # paid today: the whole month is left
    # The page's amount is only checked, never trusted.
    r = await order(showroom, s.owner, plan_code=dearer, amount="1.00")
    assert r.status_code == 409 and r.json()["error"]["code"] == "PRICE_CHANGED"
    assert (await buy(showroom, s.owner, plan_code=dearer, amount="1000.00"))["status"] == "DONE"
    sub = await sub_of(s)
    assert sub.plan_code == dearer and sub.current_period_end == end


def test_the_difference_is_for_the_days_left():
    ist = timedelta(hours=5, minutes=30)
    day = lambda y, m, d, h=12: datetime(y, m, d, h, tzinfo=timezone.utc) - ist  # noqa: E731
    end = day(2027, 2, 1, 0)
    old, new = Decimal(1000), Decimal(1310)
    assert upgrade_price(old, new, end, day(2027, 1, 1)) == Decimal("310.00")  # all 31 days
    assert upgrade_price(old, new, end, day(2027, 1, 31)) == Decimal("10.00")  # only today
    assert upgrade_price(old, new, end, day(2027, 1, 17)) == Decimal("150.00")  # 15 of 31 days
    assert upgrade_price(old, new, end, day(2026, 12, 1)) == Decimal("620.00")  # two whole months
    assert upgrade_price(old, new, day(2027, 2, 28, 0), day(2027, 1, 31)) == Decimal("280.00")  # 28 of 31 days


async def test_moving_down_waits_for_the_period_end(admin, showroom):
    s = await billed_showroom(admin, showroom)
    await pay(admin, s)
    cheaper = await plan(admin, s.tok, {}, price="700.00")
    dearer = await plan(admin, s.tok, {}, price="2500.00")
    end = (await sub_of(s)).current_period_end
    assert (await offers(showroom, s))["by"][cheaper]["action"] == "SWITCH"
    r = await order(showroom, s.owner, plan_code=cheaper, amount="700.00")
    assert r.status_code == 409 and r.json()["error"]["code"] == "NOTHING_TO_PAY"
    switch = lambda code, tok=s.owner: showroom.post(f"{PLANS}/switch", headers=H(tok), json={"plan_code": code})  # noqa: E731
    assert (await switch(dearer)).status_code == 409  # moving up isn't put off
    assert (await switch(cheaper, s.head["tok"])).status_code == 403
    assert (await switch(cheaper)).status_code == 201 and (await switch(cheaper)).status_code == 409
    now_ = await offers(showroom, s)
    assert now_["switch"]["plan_code"] == cheaper and now_["current_plan"] == s.plan
    assert {c: now_["by"][c]["action"] for c in (s.plan, cheaper, dearer)} == {
        s.plan: "CURRENT", cheaper: "RENEW", dearer: "BLOCKED"}
    # Cancelled and chosen again.
    assert (await showroom.delete(f"{PLANS}/switch", headers=H(s.owner))).status_code == 200
    assert (await switch(cheaper)).status_code == 201
    # Paying ahead is at the cheaper price, and then the change can't be undone.
    await buy(showroom, s.owner, plan_code=cheaper, amount="700.00")
    assert (await sub_of(s)).plan_code == s.plan
    assert (await showroom.delete(f"{PLANS}/switch", headers=H(s.owner))).status_code == 409
    await subscriptions.run_once(end - timedelta(hours=1))
    assert (await sub_of(s)).plan_code == s.plan
    await subscriptions.run_once(end)
    sub = await sub_of(s)
    assert (sub.plan_code, sub.status, sub.current_period_end) == (cheaper, "ACTIVE", add_months(end, 1))


async def test_an_unpaid_period_end_still_moves_down(admin, showroom):
    s = await billed_showroom(admin, showroom)
    await pay(admin, s)
    cheaper = await plan(admin, s.tok, {}, price="700.00")
    await showroom.post(f"{PLANS}/switch", headers=H(s.owner), json={"plan_code": cheaper})
    await subscriptions.run_once((await sub_of(s)).current_period_end)
    sub = await sub_of(s)
    assert (sub.plan_code, sub.status) == (cheaper, "PAST_DUE")


async def test_the_admin_choosing_a_plan_replaces_the_waiting_change(admin, showroom):
    s = await billed_showroom(admin, showroom)
    await pay(admin, s)
    cheaper = await plan(admin, s.tok, {}, price="700.00")
    await showroom.post(f"{PLANS}/switch", headers=H(s.owner), json={"plan_code": cheaper})
    # A payment recorded by hand is for the plan those months will be on.
    assert (await pay(admin, s, amount="1500.00")).json()["error"]["code"] == "AMOUNT_MISMATCH"
    assert (await pay(admin, s, amount="700.00")).status_code == 201
    dearer = await plan(admin, s.tok, {}, price="2500.00")
    await admin.put(f"{A}/showrooms/{s.tenant['id']}/subscription", headers=H(s.tok), json={"plan_code": dearer})
    assert (await offers(showroom, s))["switch"] is None


async def test_a_payment_that_no_longer_fits_goes_to_the_admin(admin, showroom):
    s = await billed_showroom(admin, showroom)
    await pay(admin, s)
    dearer = await plan(admin, s.tok, {}, price="2500.00")
    first = (await order(showroom, s.owner, plan_code=dearer, amount="1000.00")).json()["data"]
    await buy(showroom, s.owner, plan_code=dearer, amount="1000.00")
    await showroom.post(f"{ORDERS}/{first['id']}/pretend", headers=H(s.owner))  # paid twice, from two tabs
    assert await collect() == 1
    stuck = (await admin.get(f"{A}/online-payments", headers=H(s.tok))).json()["data"]
    assert [o["id"] for o in stuck] == [first["id"]] and "changed" in stuck[0]["problem"]
    assert (await admin.get(f"{A}/credits", headers=H(s.tok))).json()["data"]["payments_needing_attention"] == 1
    url = f"{A}/online-payments/{first['id']}/resolve"
    assert (await admin.post(url, headers=H(s.tok), json={"note": "Refunded"})).json()["data"]["status"] == "RESOLVED"
    assert (await admin.post(url, headers=H(s.tok), json={"note": "Refunded"})).status_code == 409
    async with control_sessionmaker()() as c:
        paid = (await c.execute(select(SubscriptionPayment).where(SubscriptionPayment.method == "ONLINE"))).scalars().all()
    assert len(paid) == 1


async def test_two_jobs_apply_a_payment_once(admin, showroom):
    s = await team(admin, showroom)
    code = await plan(admin, s.tok, {}, price="1500.00")
    o = (await order(showroom, s.owner, plan_code=code, amount="1500.00")).json()["data"]
    await showroom.post(f"{ORDERS}/{o['id']}/pretend", headers=H(s.owner))
    assert sorted(await asyncio.gather(collect(), collect(), collect())) == [0, 0, 1]
    assert (await sub_of(s)).current_period_end < datetime.now(timezone.utc) + timedelta(days=32)


async def test_paying_settles_a_waiting_plan_request(admin, showroom):
    s = await team(admin, showroom)
    code = await plan(admin, s.tok, {}, price="1500.00")
    await showroom.post(f"{PLANS}/requests", headers=H(s.owner), json={"plan_code": code})
    await buy(showroom, s.owner, plan_code=code, amount="1500.00")
    assert (await offers(showroom, s))["request"]["status"] == "WITHDRAWN"


async def test_who_may_pay_and_see_payments(admin, showroom):
    s = await team(admin, showroom)
    other = await team(admin, showroom, s.tok)
    code = await plan(admin, s.tok, {}, price="1500.00")
    r = await order(showroom, s.owner, plan_code=code, amount="1500.00")
    url = f"{ORDERS}/{r.json()['data']['id']}"
    assert (await order(showroom, s.head["tok"], plan_code=code, amount="1500.00")).status_code == 403
    for token in (s.head["tok"], other.owner):
        assert (await showroom.get(url, headers=H(token))).status_code == 404
        assert (await showroom.post(f"{url}/pretend", headers=H(token))).status_code == 404
    assert (await order(showroom, s.owner, plan_code=code, credits=5, amount="1500.00")).status_code == 422
    assert (await order(showroom, s.owner, plan_code="NOPE", amount="1500.00")).status_code == 404


async def test_with_online_payments_off_nothing_changes(admin, showroom, monkeypatch):
    monkeypatch.setattr(get_settings(), "payments_backend", "off")
    s = await billed_showroom(admin, showroom)
    await pay(admin, s)
    cheaper = await plan(admin, s.tok, {}, price="700.00")
    data = await offers(showroom, s)
    assert data["online_payments"] is False and "action" not in data["by"][cheaper]
    assert (await order(showroom, s.owner, plan_code=cheaper, amount="700.00")).status_code == 409
    assert (await showroom.post(f"{PLANS}/switch", headers=H(s.owner), json={"plan_code": cheaper})).status_code == 409
    assert await collect() == 0


async def test_an_unpaid_order_is_dropped_after_five_days(admin, showroom):
    s = await team(admin, showroom)
    code = await plan(admin, s.tok, {}, price="1500.00")
    o = (await order(showroom, s.owner, plan_code=code, amount="1500.00")).json()["data"]
    later = datetime.now(timezone.utc)
    await collect(later + timedelta(minutes=1))
    async with control_sessionmaker()() as c:
        row = (await c.execute(select(OnlineOrder))).scalar_one()
        assert row.status == "CREATED" and row.next_check_at > later + timedelta(minutes=1)
    await collect(later + timedelta(days=6))
    assert (await showroom.get(f"{ORDERS}/{o['id']}", headers=H(s.owner))).json()["data"]["status"] == "EXPIRED"


# ---------- Razorpay ----------

@pytest.fixture
def razorpay(monkeypatch):
    from pydantic import SecretStr

    monkeypatch.setattr(get_settings(), "razorpay_key_id", "rzp_test_key")
    monkeypatch.setattr(get_settings(), "razorpay_key_secret", SecretStr("secret"))
    calls, answers = [], []

    def reply(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        calls.append((request.method, request.url.path, body, request.headers["authorization"]))
        answer = answers.pop(0)
        return httpx.Response(answer, json={}) if isinstance(answer, int) else httpx.Response(200, json=answer)

    rp = gateway.Razorpay(httpx.MockTransport(reply))
    rp.calls, rp.answers = calls, answers
    return rp


async def test_razorpay_orders_are_in_paise(razorpay):
    razorpay.answers.append({"id": "order_1"})
    assert await razorpay.create("receipt-1", Decimal("1234.50"), "INR") == "order_1"
    method, path, body, auth = razorpay.calls[0]
    assert (method, path) == ("POST", "/v1/orders") and auth.startswith("Basic ")
    assert body == {"amount": 123450, "currency": "INR", "receipt": "receipt-1"}
    razorpay.answers.append(500)
    with pytest.raises(gateway.ProviderError):
        await razorpay.create("receipt-2", Decimal("1.00"), "INR")


async def test_only_a_full_collected_payment_for_this_order_counts(razorpay):
    good = {"id": "pay_1", "order_id": "order_1", "amount": 150000, "currency": "INR", "status": "captured"}

    async def paid(*items, then=()):
        razorpay.answers.extend([{"items": list(items)}, *then])
        # The payment id a browser claims is ignored.
        return await razorpay.paid("order_1", Decimal("1500.00"), "INR", "pay_claimed")

    assert (await paid(good)).payment_id == "pay_1"
    for wrong in ({"amount": 100}, {"currency": "USD"}, {"order_id": "order_2"}, {"status": "failed"},
                  {"status": "created"}, {"amount_refunded": 150000}):
        assert await paid({**good, **wrong}) is None, wrong
    # Approved by the bank but not collected: collected now, in full.
    held = {**good, "status": "authorized"}
    assert (await paid(held, then=[good])).payment_id == "pay_1"
    assert razorpay.calls[-1][:3] == ("POST", "/v1/payments/pay_1/capture", {"amount": 150000, "currency": "INR"})


async def test_the_provider_being_down_loses_nothing(admin, showroom, monkeypatch):
    s = await team(admin, showroom)
    code = await plan(admin, s.tok, {}, price="1500.00")
    o = (await order(showroom, s.owner, plan_code=code, amount="1500.00")).json()["data"]
    await showroom.post(f"{ORDERS}/{o['id']}/pretend", headers=H(s.owner))

    async def down(*_):
        raise gateway.ProviderError("ConnectError")

    with monkeypatch.context() as m:
        m.setattr(gateway.PretendProvider, "paid", down)
        assert await collect() == 0
        m.setattr(gateway.PretendProvider, "create", down)
        r = await order(showroom, s.owner, plan_code=code, amount="1500.00")
        assert r.status_code == 503 and r.json()["error"]["code"] == "PAYMENT_PROVIDER_DOWN"
    assert await collect(datetime.now(timezone.utc) + timedelta(minutes=2)) == 1
