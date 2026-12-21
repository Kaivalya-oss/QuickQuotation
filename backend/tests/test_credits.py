"""Message credits: bought or given, used only past the monthly allowance, shared by both channels, returned when a
message fails; and the Platform Admin's view across showrooms."""
import asyncio

from qq.control.credits import forecast
from qq.jobs import messaging
from qq.messaging.providers import MEMORY_EMAIL, Permanent
from tests.conftest import H
from tests.test_leads import team
from tests.test_messaging import messaging_showroom, send
from tests.test_onboarding import A
from tests.test_payments import S, buy, online, order  # noqa: F401  (online: payments are on in these tests)
from tests.test_team_and_plans import assign, plan

CREDITS = f"{S}/credits"


async def price(admin, s, value="0.50"):
    r = await admin.put(f"{A}/credits/price", headers=H(s.tok), json={"credit_price": value})
    assert r.status_code == 200, r.text


async def give(admin, s, n, tenant=None):
    r = await admin.post(f"{A}/showrooms/{tenant or s.tenant['id']}/credits", headers=H(s.tok),
                         json={"credits": n, "reason": "Welcome gift"})
    assert r.status_code == 201, r.text


async def balance(showroom, s) -> dict:
    return (await showroom.get(CREDITS, headers=H(s.owner))).json()["data"]


async def test_credits_are_bought_and_used_after_the_allowance(admin, showroom):
    s = await messaging_showroom(admin, showroom, email_limit=1, whatsapp_limit=1)
    r = await order(showroom, s.owner, credits=2, amount="1.00")
    assert r.status_code == 409 and r.json()["error"]["code"] == "CREDITS_NOT_ON_SALE"
    await price(admin, s)
    # The Head of Sales can buy them too; a Salesperson can't even see them.
    assert (await buy(showroom, s.head["tok"], credits=2, amount="1.00"))["status"] == "DONE"
    assert (await showroom.get(CREDITS, headers=H(s.sp1["tok"]))).status_code == 403
    assert (await balance(showroom, s))["credits_left"] == 2
    assert (await send(showroom, s.owner, s.q["id"])).status_code == 202  # the allowance first
    assert (await balance(showroom, s))["credits_left"] == 2
    assert (await send(showroom, s.owner, s.q["id"])).status_code == 202
    assert (await send(showroom, s.owner, s.q["id"], "whatsapp")).status_code == 202
    assert (await send(showroom, s.owner, s.q["id"], "whatsapp")).status_code == 202  # one shared pot
    data = await balance(showroom, s)
    assert data["credits_left"] == 0
    assert data["channels"]["email"]["on_credit"] == 1 and data["channels"]["email"]["remaining"] == 0
    r = await send(showroom, s.owner, s.q["id"])
    assert r.status_code == 403 and r.json()["error"]["code"] == "EMAIL_MONTHLY_QUOTA_EXHAUSTED"
    assert data["history"][0]["credits"] == 2 and data["history"][0]["amount"] == "1.00"


async def test_the_last_credit_is_spent_once(admin, showroom):
    s = await messaging_showroom(admin, showroom, email_limit=0, whatsapp_limit=0)
    await give(admin, s, 1)
    sent = await asyncio.gather(*(send(showroom, s.owner, s.q["id"], c) for c in ("email", "whatsapp") * 3))
    assert sorted(r.status_code for r in sent) == [202, 403, 403, 403, 403, 403]


async def test_a_failed_message_gives_its_credit_back(admin, showroom):
    s = await messaging_showroom(admin, showroom, email_limit=0)
    await give(admin, s, 1)
    MEMORY_EMAIL.script.append(Permanent("REJECTED"))
    assert (await send(showroom, s.owner, s.q["id"])).status_code == 202
    assert (await balance(showroom, s))["credits_left"] == 0
    await messaging.run_once()
    assert (await balance(showroom, s))["credits_left"] == 1
    over = (await admin.get(f"{A}/credits", headers=H(s.tok))).json()["data"]
    assert over["credits"] == {"sold": 0, "given": 1, "used": 0, "left": 1, "income_this_month": "0.00"}


async def test_a_plan_without_messages_cannot_buy_credits(admin, showroom):
    s = await team(admin, showroom)
    await price(admin, s)
    await assign(admin, s.tok, s.tenant["id"], await plan(admin, s.tok, {}))
    r = await order(showroom, s.owner, credits=5, amount="2.50")
    assert r.status_code == 409 and r.json()["error"]["code"] == "NO_MESSAGING"


async def test_the_admin_sees_every_showroom(admin, showroom):
    s = await messaging_showroom(admin, showroom, email_limit=2, whatsapp_limit=5)
    t = await messaging_showroom(admin, showroom, email_limit=10, whatsapp_limit=5, tok=s.tok)
    await price(admin, s, "0.75")
    await buy(showroom, s.owner, credits=100, amount="75.00")
    await give(admin, s, 10, t.tenant["id"])
    for _ in range(3):
        await send(showroom, s.owner, s.q["id"])
    await send(showroom, t.owner, t.q["id"])
    data = (await admin.get(f"{A}/credits", headers=H(s.tok))).json()["data"]
    email = data["channels"]["email"]
    assert (email["limit"], email["used"], email["on_credit"], email["left"]) == (12, 4, 1, 9)
    assert data["credits"] == {"sold": 100, "given": 10, "used": 1, "left": 109, "income_this_month": "75.00"}
    rooms = {r["id"]: r for r in data["showrooms"]}
    assert rooms[s.tenant["id"]]["credits_left"] == 99 and rooms[t.tenant["id"]]["credits_left"] == 10
    # Taking credits off sale leaves the ones already bought alone.
    assert (await admin.put(f"{A}/credits/price", headers=H(s.tok), json={"credit_price": None})).status_code == 200
    assert (await order(showroom, s.owner, credits=5, amount="3.75")).status_code == 409
    assert (await send(showroom, s.owner, s.q["id"])).status_code == 202
    assert (await admin.put(f"{A}/credits/price", headers=H(s.tok), json={"credit_price": "0"})).status_code == 422
    assert (await admin.put(f"{A}/credits/price", headers=H(s.owner), json={"credit_price": "1"})).status_code == 401


def test_the_month_end_forecast():
    from datetime import datetime, timedelta, timezone

    at = lambda d, h=0: datetime(2027, 1, d, h, tzinfo=timezone.utc) - timedelta(hours=5, minutes=30)  # noqa: E731
    assert forecast(5, at(3, 12)) is None  # too early to say
    assert forecast(100, at(11)) == 310  # ten days gone of 31
    assert forecast(100, at(31, 23)) == 100
