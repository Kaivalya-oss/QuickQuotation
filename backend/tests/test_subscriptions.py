"""Subscription lifecycle (approved 2026-11-30): payments recorded by the Platform Admin, 3 days overdue, 7 days
grace, then read-only; reactivation on payment; reminders to Owners in-app and by email, each sent once."""
import asyncio
from datetime import datetime, timedelta, timezone

from qq import mail
from qq.control.billing import IST, add_months, ist_date
from qq.control.db import control_sessionmaker
from qq.jobs.subscriptions import run_once
from tests.conftest import H
from tests.test_leads import team
from tests.test_onboarding import A
from tests.test_team_and_plans import plan

N = "/api/v1/notifications"
SUB = "/api/v1/showroom/subscription"


async def billed_showroom(admin, showroom, price="1500.00"):
    s = await team(admin, showroom)
    s.plan = await plan(admin, s.tok, {}, price=price)
    r = await admin.put(f"{A}/showrooms/{s.tenant['id']}/subscription", headers=H(s.tok), json={"plan_code": s.plan})
    assert r.status_code == 200 and r.json()["data"]["status"] == "PENDING"
    return s


async def pay(admin, s, amount="1500.00", reference=None, **extra):
    import uuid

    body = {"amount": amount, "method": "UPI", "reference": reference or f"UPI{uuid.uuid4().hex[:10]}", **extra}
    return await admin.post(f"{A}/showrooms/{s.tenant['id']}/payments", headers=H(s.tok), json=body)


async def due(showroom, s) -> datetime:
    data = (await showroom.get(SUB, headers=H(s.owner))).json()["data"]
    return datetime.fromisoformat(data["billing"]["due_date"])


async def owner_notices(showroom, s) -> list[str]:
    return sorted(n["type"] for n in (await showroom.get(N, headers=H(s.owner))).json()["data"]["items"]
                  if n["type"].startswith("BILLING_"))


async def can_write(showroom, s) -> int:
    import uuid

    r = await showroom.post("/api/v1/customers", headers=H(s.owner),
                            json={"name": "Probe", "phone": f"98{uuid.uuid4().int % 10**8:08d}"})
    return r.status_code


async def test_payment_starts_a_calendar_month_from_the_payment_date(admin, showroom):
    s = await billed_showroom(admin, showroom)
    r = await pay(admin, s)
    assert r.status_code == 201, r.text
    payment = r.json()["data"]["payment"]
    start = datetime.fromisoformat(payment["period_start"])
    assert (start + IST).time().hour == 0 and ist_date(start) == ist_date(datetime.now(timezone.utc))
    assert datetime.fromisoformat(payment["period_end"]) == add_months(start, 1)
    view = (await showroom.get(SUB, headers=H(s.owner))).json()["data"]
    assert view["status"] == "ACTIVE" and 27 <= view["billing"]["days_until_due"] <= 31
    assert view["payments"][0]["reference"] == payment["reference"]
    # Wrong amount needs a reason; a reference can't be recorded twice; no future dates.
    r = await pay(admin, s, amount="1000.00")
    assert r.status_code == 422 and r.json()["error"]["code"] == "AMOUNT_MISMATCH"
    assert (await pay(admin, s, amount="1000.00", price_override_reason="Launch discount")).status_code == 201
    assert (await pay(admin, s, reference=payment["reference"])).status_code == 409
    future = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
    assert (await pay(admin, s, paid_at=future)).status_code == 422
    # Only Owners see billing.
    assert (await showroom.get(SUB, headers=H(s.head["tok"]))).status_code == 403


async def test_paying_early_extends_the_period(admin, showroom):
    s = await billed_showroom(admin, showroom)
    first = (await pay(admin, s)).json()["data"]["payment"]
    second = (await pay(admin, s, amount="3000.00", months=2)).json()["data"]["payment"]
    assert second["period_start"] == first["period_end"]
    assert datetime.fromisoformat(second["period_end"]) == add_months(datetime.fromisoformat(first["period_start"]), 3)


async def test_full_timeline_overdue_grace_read_only_and_back(admin, showroom):
    s = await billed_showroom(admin, showroom)
    await pay(admin, s)
    end = await due(showroom, s)
    mail.SENT.clear()

    await run_once(end - timedelta(days=6))
    await run_once(end - timedelta(days=6))           # reruns repeat nothing
    assert await owner_notices(showroom, s) == ["BILLING_DUE_IN_7_DAYS"]
    await run_once(end - timedelta(hours=20))
    assert "BILLING_DUE_TOMORROW" in await owner_notices(showroom, s)

    r = await run_once(end + timedelta(hours=1))
    assert [t for _, t in r.transitions] == ["PAST_DUE"]
    assert await can_write(showroom, s) == 201        # overdue keeps full access
    view = (await showroom.get(SUB, headers=H(s.owner))).json()["data"]["billing"]
    # (days_overdue is relative to the real clock, which this test doesn't move)
    assert view["status"] == "PAST_DUE" and datetime.fromisoformat(view["read_only_from"]) == end + timedelta(days=10)

    assert [t for _, t in (await run_once(end + timedelta(days=3))).transitions] == ["GRACE"]
    assert await can_write(showroom, s) == 201        # grace keeps full access
    assert [t for _, t in (await run_once(end + timedelta(days=10))).transitions] == ["CANCELLED"]
    r = await showroom.post("/api/v1/customers", headers=H(s.owner), json={"name": "X", "phone": "9811110000"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "SHOWROOM_READ_ONLY"
    # Read-only still allows signing in, viewing and exporting.
    assert (await showroom.get("/api/v1/customers", headers=H(s.owner))).status_code == 200
    assert (await showroom.get("/api/v1/reports/quotations/export", headers=H(s.owner))).status_code == 200
    assert (await showroom.post("/api/v1/showroom/auth/login", json={"email": s.sp1["user"]["email"],
                                                                     "password": "correct-horse-battery-staple"})
            ).status_code == 200
    assert await owner_notices(showroom, s) == ["BILLING_DUE_IN_7_DAYS", "BILLING_DUE_TOMORROW", "BILLING_GRACE",
                                                "BILLING_PAST_DUE", "BILLING_READ_ONLY"]
    assert (await showroom.get(N, headers=H(s.head["tok"]))).json()["data"]["items"] == []  # Owners only
    assert len([m for m in mail.SENT if "QuickQuotation" in m.text]) == 5            # and by email

    # Paying restores full access at once; the new month starts on the payment date.
    r = await pay(admin, s)
    assert r.json()["data"]["subscription"]["status"] == "ACTIVE"
    assert await can_write(showroom, s) == 201
    # The admin API can't open a showroom's database, so it queues the notice; the job sends it, once.
    assert "BILLING_REACTIVATED" not in await owner_notices(showroom, s)
    await run_once()
    await run_once()
    assert (await owner_notices(showroom, s)).count("BILLING_REACTIVATED") == 1


async def test_catch_up_after_downtime_and_concurrent_runs(admin, showroom):
    s = await billed_showroom(admin, showroom)
    await pay(admin, s)
    end = await due(showroom, s)
    runs = await asyncio.gather(run_once(end + timedelta(days=20)), run_once(end + timedelta(days=20)))
    transitions = [t for r in runs for _, t in r.transitions]
    assert transitions == ["PAST_DUE", "GRACE", "CANCELLED"]  # each stage once, in order, by one runner
    assert await owner_notices(showroom, s) == ["BILLING_GRACE", "BILLING_PAST_DUE", "BILLING_READ_ONLY"]


async def test_cancellation_at_period_end(admin, showroom):
    s = await billed_showroom(admin, showroom)
    await pay(admin, s)
    end = await due(showroom, s)
    cancel = f"{A}/showrooms/{s.tenant['id']}/subscription"
    r = await admin.post(f"{cancel}/cancel", headers=H(s.tok), json={"reason": "Showroom closing"})
    assert r.json()["data"]["cancel_at_period_end"] is True
    await run_once(end - timedelta(days=2))
    assert await owner_notices(showroom, s) == []   # no "please pay" reminders when it's ending anyway
    assert [t for _, t in (await run_once(end)).transitions] == ["CANCELLED"]
    assert await can_write(showroom, s) == 403


async def test_resume_undoes_a_scheduled_cancellation(admin, showroom):
    s = await billed_showroom(admin, showroom)
    await pay(admin, s)
    end = await due(showroom, s)
    base = f"{A}/showrooms/{s.tenant['id']}/subscription"
    await admin.post(f"{base}/cancel", headers=H(s.tok), json={"reason": "Changed mind later"})
    r = await admin.post(f"{base}/resume", headers=H(s.tok))
    assert r.json()["data"]["cancel_at_period_end"] is False
    assert [t for _, t in (await run_once(end)).transitions] == ["PAST_DUE"]
    assert (await admin.post(f"{base}/resume", headers=H(s.tok))).status_code == 409


def test_month_arithmetic_and_overdue_days_use_ist_calendar_days():
    from types import SimpleNamespace

    from qq.control.billing import billing_view, ist_midnight

    jan31 = ist_midnight(datetime(2027, 1, 31).date())
    assert ist_date(add_months(jan31, 1)) == datetime(2027, 2, 28).date()     # clamped to month end
    assert ist_date(add_months(jan31, 13)) == datetime(2028, 2, 29).date()    # leap year
    assert (add_months(jan31, 1) + IST).hour == 0                             # midnight IST
    end = ist_midnight(datetime(2027, 3, 10).date())
    sub = SimpleNamespace(status="GRACE", current_period_start=None, current_period_end=end,
                          cancel_at_period_end=False, grace_until=end + timedelta(days=10), cancelled_at=None)
    view = billing_view(sub, end + timedelta(days=4, hours=2))
    assert view["days_overdue"] == 4 and view["read_only_from"] == end + timedelta(days=10)


async def test_read_only_blocks_adding_access_but_not_removing_it(admin, showroom):
    from tests.test_legal_identity import IDENTITY
    from tests.test_team_and_plans import S as TEAM

    s = await billed_showroom(admin, showroom)
    await pay(admin, s)
    await run_once(await due(showroom, s) + timedelta(days=10))
    o = H(s.owner)
    blocked = [
        await showroom.post(f"{TEAM}/tenants/current/invitations", headers=o,
                            json={"email": "new@example.com", "role": "SALESPERSON"}),
        await showroom.put(f"{TEAM}/tenants/current/members/{s.sp1['mid']}/role", headers=o,
                           json={"role": "HEAD_OF_SALES"}),
        await showroom.post("/api/v1/showroom/legal-identity/change-requests", headers=o,
                            json={"proposed": IDENTITY, "reason": "Update"}),
    ]
    assert all(r.status_code == 403 and r.json()["error"]["code"] == "SHOWROOM_READ_ONLY" for r in blocked)
    # Removing access still works; restoring it doesn't.
    r = await showroom.post(f"{TEAM}/tenants/current/members/{s.sp2['mid']}/deactivate", headers=o)
    assert r.status_code == 200
    r = await showroom.post(f"{TEAM}/tenants/current/members/{s.sp2['mid']}/reactivate", headers=o)
    assert r.status_code == 403 and r.json()["error"]["code"] == "SHOWROOM_READ_ONLY"
    assert (await showroom.get(f"{TEAM}/tenants/current/members", headers=o)).status_code == 200


# ---------- the free trial ----------

async def set_trial_end(s, at: datetime) -> None:
    import uuid

    from qq.control.models import Tenant

    async with control_sessionmaker()() as db:
        (await db.get(Tenant, uuid.UUID(s.tenant["id"]))).trial_ends_at = at
        await db.commit()


async def standing(showroom, s) -> str:
    return (await showroom.get("/api/v1/showroom/entitlements", headers=H(s.owner))).json()["data"]["standing"]


async def test_trial_runs_14_days_then_read_only_until_the_first_payment(admin, showroom):
    s = await billed_showroom(admin, showroom)
    view = (await showroom.get(SUB, headers=H(s.owner))).json()["data"]["billing"]
    ends = datetime.fromisoformat(view["trial_ends_at"])
    assert timedelta(days=13, hours=23) < ends - datetime.now(timezone.utc) <= timedelta(days=14)
    assert view["trial_days_left"] == 14 and view["read_only"] is False
    assert await standing(showroom, s) == "TRIAL" and await can_write(showroom, s) == 201

    # It ends by its date alone; no job has run.
    await set_trial_end(s, datetime.now(timezone.utc) - timedelta(minutes=1))
    assert await standing(showroom, s) == "READ_ONLY"
    r = await showroom.post("/api/v1/customers", headers=H(s.owner), json={"name": "X", "phone": "9811110000"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "SHOWROOM_READ_ONLY"
    assert "free trial has ended" in r.json()["error"]["message"]
    assert (await showroom.get("/api/v1/customers", headers=H(s.owner))).status_code == 200
    assert (await showroom.get("/api/v1/reports/quotations/export", headers=H(s.owner))).status_code == 200
    view = (await showroom.get(SUB, headers=H(s.owner))).json()["data"]["billing"]
    assert view["read_only"] is True and view["trial_days_left"] is None
    # Choosing or changing the plan doesn't restart the trial.
    await admin.put(f"{A}/showrooms/{s.tenant['id']}/subscription", headers=H(s.tok), json={"plan_code": s.plan})
    assert await can_write(showroom, s) == 403

    assert (await pay(admin, s)).status_code == 201
    assert await standing(showroom, s) == "ACTIVE" and await can_write(showroom, s) == 201
    await run_once()
    assert await owner_notices(showroom, s) == ["BILLING_REACTIVATED"]
    assert (await showroom.get(SUB, headers=H(s.owner))).json()["data"]["billing"]["trial_ends_at"] is None


async def test_trial_notices_once_each(admin, showroom):
    s = await billed_showroom(admin, showroom)
    ends = datetime.fromisoformat((await showroom.get(SUB, headers=H(s.owner))).json()["data"]["billing"]
                                  ["trial_ends_at"])
    await run_once(ends - timedelta(days=4))
    assert await owner_notices(showroom, s) == []
    await asyncio.gather(run_once(ends - timedelta(days=2)), run_once(ends - timedelta(days=2)))
    assert await owner_notices(showroom, s) == ["BILLING_TRIAL_ENDING"]
    await run_once(ends)
    await run_once(ends + timedelta(days=1))
    assert await owner_notices(showroom, s) == ["BILLING_TRIAL_ENDED", "BILLING_TRIAL_ENDING"]
    assert (await showroom.get(N, headers=H(s.head["tok"]))).json()["data"]["items"] == []  # Owners only


async def test_no_trial_notices_after_paying(admin, showroom):
    s = await billed_showroom(admin, showroom)
    await pay(admin, s)
    await run_once(datetime.now(timezone.utc) + timedelta(days=12))
    await run_once(datetime.now(timezone.utc) + timedelta(days=15))
    assert await owner_notices(showroom, s) == []


async def test_trial_gives_advanced_features_with_basic_limits_whatever_plan_is_chosen(admin, showroom):
    s = await team(admin, showroom)  # no plan chosen at all
    assert (await showroom.get(SUB, headers=H(s.owner))).json()["data"]["billing"]["trial_days_left"] == 14
    from scripts.seed_plans import seed

    await seed()
    s.plan = await plan(admin, s.tok, {"team.max_staff": 7})
    await admin.put(f"{A}/showrooms/{s.tenant['id']}/subscription", headers=H(s.tok), json={"plan_code": s.plan})
    ent = (await showroom.get("/api/v1/showroom/entitlements", headers=H(s.owner))).json()["data"]
    assert ent["features"]["comm.email"] is True and ent["limits"]["comm.email_monthly_messages"] > 0
    assert ent["features"]["analytics.conversion_funnel"] is True and ent["limits"]["team.max_staff"] == 5
    assert ent["limits"]["comm.whatsapp_monthly_messages"] == 100
    await set_trial_end(s, datetime.now(timezone.utc) - timedelta(minutes=1))
    ent = (await showroom.get("/api/v1/showroom/entitlements", headers=H(s.owner))).json()["data"]
    assert ent["features"]["analytics.conversion_funnel"] is False and ent["standing"] == "READ_ONLY"


async def test_showrooms_without_a_plan_are_listed(admin, showroom):
    """Audit D11: a showroom created with "Choose later" has no subscription record until a plan is assigned, but
    the Subscriptions list and the Overview counts still show it, as "No plan yet". Closed ones are left out."""
    from tests.conftest import admin_token, make_tenant

    tok = await admin_token(admin)
    waiting, closed = await make_tenant("Waiting Motors"), await make_tenant("Shut Motors", status="CLOSED")
    rows = (await admin.get(f"{A}/subscriptions?page_size=100", headers=H(tok))).json()["data"]["items"]
    mine = [r for r in rows if r["tenant_id"] in (str(waiting.id), str(closed.id))]
    assert [(r["showroom"], r["plan_code"], r["status"]) for r in mine] == [("Waiting Motors", None, None)]
    only = (await admin.get(f"{A}/subscriptions?status=NO_PLAN", headers=H(tok))).json()["data"]["items"]
    assert str(waiting.id) in {r["tenant_id"] for r in only} and all(r["plan_code"] is None for r in only)
    counts = (await admin.get(f"{A}/dashboard", headers=H(tok))).json()["data"]["subscriptions"]["by_status"]
    assert counts["NO_PLAN"] >= 1
