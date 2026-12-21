"""Automatic reminders to customers: who gets one, once, never at night, never after they said stop, and never at the
expense of the allowance people need for quotations."""
import asyncio
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest

from qq.jobs.messaging import run_once as deliver
from qq.jobs.reminders import run_once as remind
from qq.messaging import policy
from qq.messaging.providers import MEMORY_EMAIL, Transient
from qq.provisioning.upgrade import upgrade_all
from tests.conftest import H
from tests.test_leads import new_lead
from tests.test_messaging import Q, USAGE, issued, messaging_showroom, send
from tests.test_messaging_worker import messages, sql
from tests.test_quotations import B
from tests.test_team_and_plans import assign, plan

R = "/api/v1/showroom/customer-reminders"
ON = {"quotations": True, "quotation_days": 2, "test_rides": True}


@pytest.fixture(autouse=True)
def daytime(monkeypatch):
    monkeypatch.setattr(policy, "in_quiet_hours", lambda at=None: False)
    MEMORY_EMAIL.reset()


def today() -> date:
    return (datetime.now(timezone.utc) + policy.IST).date()


async def ready(admin, showroom, email_limit=100, on=True):
    """A showroom on a plan with reminders, switched on, with one quotation that expires tomorrow."""
    s = await messaging_showroom(admin, showroom)
    code = await plan(admin, s.tok, {"comm.email": True, "comm.email_monthly_messages": email_limit,
                                     "reminders.customer": True})
    await assign(admin, s.tok, s.tenant["id"], code)
    if on:
        r = await showroom.put(R, headers=H(s.owner), json=ON)
        assert r.status_code == 200, r.text
    await expires(s, s.q, 1)
    return s


async def expires(s, q, days) -> None:
    await sql(s, "UPDATE quotations SET valid_until = $1, issued_at = now() - interval '3 days' WHERE id = $2",
              today() + timedelta(days=days), uuid.UUID(q["id"]))


async def customer(showroom, s, n, **extra) -> dict:
    r = await showroom.post(f"{B}/customers", headers=H(s.owner), json={
        "name": f"Customer {n}", "phone": f"98{n:08d}", "email": f"c{n}@example.com", **extra})
    assert r.status_code == 201, r.text
    return r.json()["data"]


async def test_one_reminder_before_a_quotation_expires(admin, showroom):
    s = await ready(admin, showroom)
    assert (await remind()).customer_emails == 1
    assert (await remind()).customer_emails == 0                      # once, however often the job runs
    assert (await deliver()).sent == 1
    mail = MEMORY_EMAIL.sent[0]
    assert mail.to == "ravi@example.com" and s.q["number"] in mail.subject and mail.attachment is None
    assert "valid until" in mail.text and mail.unsubscribe_url in mail.text
    # It shows with the quotation's messages, but isn't a dispatch: the quotation stays as it was.
    m = (await messages(showroom, s))[0]
    assert (m["kind"], m["status"], m["sent_by"]) == ("QUOTATION_EXPIRING", "COMPLETED", None)
    q = (await showroom.get(f"{Q}/{s.q['id']}", headers=H(s.owner))).json()["data"]
    assert q["status"] == "ISSUED"
    assert (await showroom.get(USAGE, headers=H(s.owner))).json()["data"]["email"]["consumed"] == 1
    # A new expiry date earns one new reminder.
    await expires(s, s.q, 2)
    assert (await remind()).customer_emails == 1
    await deliver()
    assert (await showroom.put(f"{Q}/{s.q['id']}/status", headers=H(s.owner),
                               json={"status": "ACCEPTED"})).status_code == 200
    view = (await showroom.get(R, headers=H(s.owner))).json()["data"]
    assert view["sent"] == {"quotations": 2, "test_rides": 0, "accepted_after": 1}


async def test_who_is_left_alone(admin, showroom):
    s = await ready(admin, showroom)
    await expires(s, s.q, 5)                                          # not yet
    for n, (days, extra) in enumerate(((-1, {}), (1, {"email": None}), (1, {"reminders": False}))):
        await expires(s, await issued(showroom, s, s.owner, await customer(showroom, s, n, **extra)), days)
    fresh = await issued(showroom, s, s.owner, await customer(showroom, s, 10))   # issued today
    await sql(s, "UPDATE quotations SET valid_until = $1 WHERE id = $2", today(), uuid.UUID(fresh["id"]))
    replaced = await customer(showroom, s, 11)                        # has a newer quotation
    old = await issued(showroom, s, s.owner, replaced)
    await issued(showroom, s, s.owner, replaced)
    await expires(s, old, 1)
    gone = await customer(showroom, s, 12)                            # their lead was lost
    lost = await issued(showroom, s, s.owner, gone)
    await expires(s, lost, 1)
    lead = await new_lead(showroom, s.owner, gone["id"])
    await showroom.put(f"{B}/leads/{lead['id']}/status", headers=H(s.owner), json={"to_status": "LOST", "reason": "x"})
    assert (await remind()).customer_emails == 0


async def test_off_until_switched_on_and_only_with_the_plan(admin, showroom):
    s = await ready(admin, showroom, on=False)
    assert (await remind()).customer_emails == 0
    view = (await showroom.get(R, headers=H(s.head["tok"]))).json()["data"]
    assert view["settings"] == {"quotations": False, "quotation_days": 2, "test_rides": False}
    assert view["expiring_this_week"] == 1 and "valid until" in view["examples"]["quotations"]["text"]
    assert (await showroom.get(R, headers=H(s.sp1["tok"]))).status_code == 403
    assert (await showroom.put(R, headers=H(s.owner), json={**ON, "quotation_days": 8})).status_code == 422
    assert (await showroom.put(R, headers=H(s.owner), json=ON)).status_code == 200
    # Moving to a plan without it stops them, and the page says what is being missed.
    code = await plan(admin, s.tok, {"comm.email": True, "comm.email_monthly_messages": 100})
    await assign(admin, s.tok, s.tenant["id"], code)
    assert (await remind()).customer_emails == 0
    view = (await showroom.get(R, headers=H(s.owner))).json()["data"]
    assert view["included"] is False and view["expiring_this_week"] == 1 and view["unlocked_by"]
    r = await showroom.put(R, headers=H(s.owner), json=ON)
    assert r.status_code == 403 and r.json()["error"]["code"] == "PLAN_FEATURE_NOT_INCLUDED"


async def test_never_at_night_even_when_already_queued(admin, showroom, monkeypatch):
    s = await ready(admin, showroom)
    monkeypatch.setattr(policy, "in_quiet_hours", lambda at=None: True)
    assert (await remind()).customer_emails == 0
    monkeypatch.setattr(policy, "in_quiet_hours", lambda at=None: False)
    assert (await remind()).customer_emails == 1
    monkeypatch.setattr(policy, "in_quiet_hours", lambda at=None: True)
    await send(showroom, s.owner, s.q["id"])
    assert (await deliver()).sent == 1                                # only the one a person sent
    assert MEMORY_EMAIL.sent[0].attachment is not None
    monkeypatch.setattr(policy, "in_quiet_hours", lambda at=None: False)
    assert (await deliver()).sent == 1


async def test_cancelled_when_no_longer_wanted(admin, showroom):
    s = await ready(admin, showroom)
    assert (await remind()).customer_emails == 1
    MEMORY_EMAIL.script.append(Transient("SMTP_UNREACHABLE"))
    assert (await deliver()).retried == 1
    await showroom.put(f"{Q}/{s.q['id']}/status", headers=H(s.owner), json={"status": "ACCEPTED"})
    await sql(s, "UPDATE outbound_messages SET next_retry_at = now() - interval '1 second'")
    assert (await deliver()).sent == 0
    assert [m["status"] for m in await messages(showroom, s)] == ["CANCELLED"]
    assert (await showroom.get(USAGE, headers=H(s.owner))).json()["data"]["email"]["remaining"] == 100


async def test_reminders_leave_allowance_for_quotations(admin, showroom):
    s = await ready(admin, showroom, email_limit=5)
    for n in range(5):
        await expires(s, await issued(showroom, s, s.owner, await customer(showroom, s, n)), 1)
    results = await asyncio.gather(remind(), remind())               # two jobs at once still keep to it
    assert sum(r.customer_emails for r in results) == 4
    assert (await remind()).customer_emails == 0
    assert (await send(showroom, s.owner, s.q["id"])).status_code == 202


async def test_test_ride_the_day_before(admin, showroom):
    s = await ready(admin, showroom)
    await expires(s, s.q, 7)

    async def book(hours):
        r = await showroom.post(f"{B}/test-rides", headers=H(s.owner), json={
            "customer_id": s.buyer["id"], "variant_id": s.std["id"],
            "scheduled_at": (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()})
        assert r.status_code == 201, r.text
        return r.json()["data"]

    ride = await book(20)
    await book(40)                                                    # too early for this one
    assert (await remind()).customer_emails == 0                      # just booked
    await sql(s, "UPDATE test_rides SET created_at = now() - interval '1 day'")
    assert (await remind()).customer_emails == 1 and (await remind()).customer_emails == 0
    assert (await deliver()).sent == 1
    assert "test ride" in MEMORY_EMAIL.sent[0].subject and MEMORY_EMAIL.sent[0].to == "ravi@example.com"
    # Cancelled rides aren't reminded; a queued reminder for one is dropped.
    await sql(s, "UPDATE test_rides SET scheduled_at = scheduled_at + interval '1 hour' WHERE id = $1",
              uuid.UUID(ride["id"]))
    assert (await remind()).customer_emails == 1                      # new time, new reminder
    await sql(s, "UPDATE test_rides SET status = 'CANCELLED'")
    assert (await deliver()).sent == 0


async def test_the_customers_stop_link(admin, showroom):
    s = await ready(admin, showroom)
    await remind()
    await deliver()
    path = MEMORY_EMAIL.sent[0].unsubscribe_url.split("/stop-reminders/")[1]
    link = f"/api/v1/public/reminders/{path}"
    seen = (await showroom.get(link)).json()["data"]
    assert seen["stopped"] is False and set(seen) == {"showroom", "stopped"}  # opening it changes nothing
    assert (await showroom.post(f"{link}/stop")).status_code == 200
    assert (await showroom.get(link)).json()["data"]["stopped"] is True
    c = (await showroom.get(f"{B}/customers/{s.buyer['id']}", headers=H(s.owner))).json()["data"]
    assert c["reminders"] is False and c["reminders_off_by"] == "CUSTOMER" and "reminders_token" not in c
    await expires(s, s.q, 2)
    assert (await remind()).customer_emails == 0
    # An ordinary edit doesn't switch them back on.
    body = {"name": c["name"], "phone": c["phone"], "email": c["email"]}
    r = await showroom.put(f"{B}/customers/{c['id']}", headers=H(s.owner), json=body)
    assert r.json()["data"]["reminders"] is False
    tenant, token = path.split("/")
    for bad in (f"{tenant}/{uuid.uuid4()}", f"{uuid.uuid4()}/{token}"):
        assert (await showroom.get(f"/api/v1/public/reminders/{bad}")).status_code == 404


async def test_existing_showrooms_can_be_upgraded(admin, showroom):
    await messaging_showroom(admin, showroom)
    assert await upgrade_all() == (0, 0, 0)                              # already at the latest version
