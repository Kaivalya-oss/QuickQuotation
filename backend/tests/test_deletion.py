"""Deleting for good: one customer (Owner), and a whole showroom that has left (Platform Admin).

The customer tests look for traces in every column of every table and in the stored files, so a place that isn't handled
fails here."""
import asyncio
import uuid

import pytest
from sqlalchemy import text

from qq import mail
from qq.control.db import control_sessionmaker
from qq.control.models import Tenant, TenantDatabase
from qq.jobs.cleanup import run_once as clean_up
from qq.jobs.messaging import run_once as deliver
from qq.jobs import subscriptions
from qq.messaging.providers import MEMORY_EMAIL
from qq.provisioning import removal, worker
from qq.provisioning.worker import _admin_dsn
from qq.secrets_store import owner_secret_store, secret_store
from qq.storage import LocalObjectStore, object_store
from tests.conftest import H
from tests.test_follow_ups import F, at, schedule
from tests.test_leads import L, new_lead
from tests.test_messaging import Q, USAGE, issued, messaging_showroom, send
from tests.test_messaging_worker import sql
from tests.test_quotations import B, quote, runtime_conn
from tests.test_team_and_plans import invite
from tests.test_test_rides import T, ride

A = "/api/v1/admin"
TRACES = ("ravi", "9877777777", "secret-note")


async def traces(s) -> list[str]:
    """Tables holding anything about the customer, found by looking at whole rows."""
    conn = await runtime_conn(s)
    try:
        tables = [r[0] for r in await conn.fetch("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")]
        return [f"{t}: {word}" for t in tables for word in TRACES
                if await conn.fetchval(f'SELECT count(*) FROM "{t}" x WHERE x::text ILIKE $1', f"%{word}%")]
    finally:
        await conn.close()


def files(s) -> list:
    folder = object_store().root / "showrooms" / s.tenant["id"] / "quotations"
    return list(folder.glob("*")) if folder.exists() else []


async def busy_customer(admin, showroom):
    """A customer with a bit of everything: a sale, an open quotation, sent and waiting messages, leads, work, notes."""
    s = await messaging_showroom(admin, showroom)
    o, c = s.owner, s.buyer["id"]
    r = await showroom.put(f"{B}/customers/{c}", headers=H(o), json={
        "name": "Ravi Kumar", "phone": "9877777777", "email": "ravi@example.com", "address": "12 Ravi Street",
        "city": "Pune", "notes": "secret-note", "whatsapp_consent": True})
    assert r.status_code == 200
    s.sale = await quote(showroom, o, type("X", (), {"customer": s.buyer, "std": s.std}), notes="secret-note for Ravi")
    url = f"{Q}/{s.sale['id']}"
    assert (await showroom.put(f"{url}/status", headers=H(o), json={"status": "ISSUED"})).status_code == 200
    r = await showroom.put(f"{url}/discounts", headers=H(o), json={
        "company_discount": {"type": "AMOUNT", "value": "100.00"}, "reason": "Ravi is a friend"})
    assert r.status_code == 200, r.text
    assert (await showroom.put(f"{url}/status", headers=H(o), json={"status": "ACCEPTED"})).status_code == 200
    assert (await send(showroom, o, s.q["id"])).status_code == 202
    assert (await deliver()).sent == 1
    s.lead = await new_lead(showroom, o, c, assigned_to=s.sp1["mid"], notes="secret-note")
    r = await showroom.put(f"{L}/{s.lead['id']}", headers=H(o), json={"source": "Ravi's brother", "notes": "Ravi 2"})
    assert r.status_code == 200
    s.follow_up = await schedule(showroom, o, s.lead["id"], notes="Call Ravi")
    done = await schedule(showroom, o, s.lead["id"], notes="Call Ravi again")
    r = await showroom.post(f"{F}/{done['id']}/complete", headers=H(o), json={"outcome": "Ravi said yes"})
    assert r.status_code == 200, r.text
    s.ride = await ride(showroom, o, s, customer_id=c, lead_id=s.lead["id"], notes="Ravi is tall")
    s.loose_ride = await ride(showroom, o, s, customer_id=c, assigned_to=s.sp1["mid"])
    r = await showroom.post(f"{T}/{s.loose_ride['id']}/reschedule", headers=H(o),
                            json={"scheduled_at": at(40), "reason": "Ravi is away"})
    assert r.status_code == 200
    assert (await send(showroom, o, s.q["id"])).status_code == 202  # still waiting
    return s


async def test_deleting_a_customer_leaves_no_trace(admin, showroom):
    s = await busy_customer(admin, showroom)
    o, url = H(s.owner), f"{B}/customers/{s.buyer['id']}"
    assert len(await traces(s)) > 8 and files(s)  # the search does find things
    # A file left behind by a request that never finished counts too.
    object_store().put(f"showrooms/{s.tenant['id']}/quotations/{s.sale['id']}_doc_{uuid.uuid4().hex}.pdf", b"orphan")
    report = (await showroom.get(f"{B}/reports/quotations/export?format=csv", headers=o)).text

    assert (await showroom.get(f"{url}/deletion", headers=o)).json()["data"] == {
        "quotations": 2, "open_quotations": 1, "accepted_quotations": 1, "open_leads": 1, "open_follow_ups": 1,
        "open_test_rides": 2}
    for person in (s.head, s.sp1):
        assert (await showroom.delete(url, headers=H(person["tok"]))).status_code == 403
        assert (await showroom.get(f"{url}/deletion", headers=H(person["tok"]))).status_code == 403
    r = await showroom.delete(url, headers=o)
    assert r.status_code == 200, r.text

    assert await traces(s) == []
    assert files(s) == []
    assert (await showroom.get(url, headers=o)).status_code == 404
    assert (await showroom.delete(url, headers=o)).status_code == 404

    # The showroom's own figures stay, and their history still checks out.
    sale = (await showroom.get(f"{Q}/{s.sale['id']}", headers=o)).json()["data"]
    assert sale["status"] == "ACCEPTED" and sale["customer"] == {
        "id": s.buyer["id"], "name": "Deleted customer", "phone": "", "email": None, "deleted": True}
    other = (await showroom.get(f"{Q}/{s.q['id']}", headers=o)).json()["data"]
    assert other["status"] == "CANCELLED"
    for q in (s.sale, s.q):
        history = (await showroom.get(f"{Q}/{q['id']}/history", headers=o)).json()["data"]
        assert history["integrity_ok"] is True and all(e["reason"] is None for e in history["events"])
        for path in ("pdf",):
            r = await showroom.get(f"{Q}/{q['id']}/{path}", headers=o)
            assert r.status_code == 410 and r.json()["error"]["code"] == "CUSTOMER_DELETED"
    doc = (await showroom.get(f"{Q}/{s.sale['id']}/documents", headers=o)).json()["data"][0]
    assert (await showroom.get(f"{Q}/{s.sale['id']}/documents/{doc['id']}/pdf", headers=o)).status_code == 410
    assert (await send(showroom, s.owner, s.sale["id"])).status_code == 409
    after = (await showroom.get(f"{B}/reports/quotations/export?format=csv", headers=o)).text
    assert "Ravi Kumar" in report and "Deleted customer" in after and s.sale["number"] in after
    assert s.sale["primary"]["on_road_price"] in after

    # Nothing is left to do or to send.
    assert (await showroom.get(f"{L}/{s.lead['id']}", headers=o)).json()["data"]["status"] == "LOST"
    assert (await showroom.get(f"{F}/{s.follow_up['id']}", headers=o)).json()["data"]["status"] == "CANCELLED"
    for t in (s.ride, s.loose_ride):
        assert (await showroom.get(f"{T}/{t['id']}", headers=o)).json()["data"]["status"] == "CANCELLED"
    sent = len(MEMORY_EMAIL.sent)
    assert (await deliver()).sent == 0 and len(MEMORY_EMAIL.sent) == sent
    usage = (await showroom.get(USAGE, headers=o)).json()["data"]["email"]
    assert (usage["consumed"], usage["reserved"]) == (1, 0)
    async with control_sessionmaker()() as c:
        row = (await c.execute(text("SELECT messages_reserved, messages_consumed FROM tenant_message_usage "
                                    "WHERE channel = 'EMAIL'"))).one()
    assert tuple(row) == (0, 1)


async def test_other_customers_are_untouched(admin, showroom):
    s = await messaging_showroom(admin, showroom)
    o = H(s.owner)
    lead = await new_lead(showroom, s.owner, s.customer["id"], notes="keep me")
    mine = await issued(showroom, s, s.owner, customer=s.customer)
    before = (await showroom.get(f"{Q}/{mine['id']}", headers=o)).json()["data"]
    assert (await showroom.delete(f"{B}/customers/{s.buyer['id']}", headers=o)).status_code == 200
    assert (await showroom.get(f"{Q}/{mine['id']}", headers=o)).json()["data"] == before
    assert (await showroom.get(f"{L}/{lead['id']}", headers=o)).json()["data"]["notes"] == "keep me"
    assert (await showroom.get(f"{Q}/{mine['id']}/pdf", headers=o)).status_code == 200


async def test_a_shared_lead_source_is_kept(admin, showroom):
    s = await messaging_showroom(admin, showroom)
    mine = await new_lead(showroom, s.owner, s.buyer["id"], source="Walk-in")
    await new_lead(showroom, s.owner, s.customer["id"], source="Walk-in")
    assert (await showroom.delete(f"{B}/customers/{s.buyer['id']}", headers=H(s.owner))).status_code == 200
    assert (await showroom.get(f"{L}/{mine['id']}", headers=H(s.owner))).json()["data"]["source"] == "Walk-in"


async def test_nothing_is_added_to_a_customer_being_deleted(admin, showroom):
    s = await messaging_showroom(admin, showroom)

    async def add():
        return await showroom.post(L, headers=H(s.owner), json={"customer_id": s.buyer["id"], "notes": "late"})

    results = await asyncio.gather(add(), showroom.delete(f"{B}/customers/{s.buyer['id']}", headers=H(s.owner)),
                                   add(), add())
    assert results[1].status_code == 200 and {r.status_code for r in results[::2] + results[3:]} <= {201, 404}
    leads = (await showroom.get(L, headers=H(s.owner))).json()["data"]["items"]
    assert all(x["status"] == "LOST" and x["notes"] is None for x in leads)


async def test_redacted_history_is_still_protected(admin, showroom):
    """Removing the notes mustn't open a way to change the prices unseen, and the app can't erase someone by itself."""
    s = await busy_customer(admin, showroom)
    with pytest.raises(Exception, match="not deleted"):
        await sql(s, "SELECT erase_customer_history($1)", uuid.UUID(s.buyer["id"]))
    for table in ("quotation_audit_events", "quotation_state_snapshots"):
        with pytest.raises(Exception, match="permission denied"):
            await sql(s, f"UPDATE {table} SET redacted_hash = NULL")
    assert (await showroom.delete(f"{B}/customers/{s.buyer['id']}", headers=H(s.owner))).status_code == 200

    import asyncpg

    async with control_sessionmaker()() as c:
        row = await c.get(TenantDatabase, uuid.UUID(s.tenant["id"]))
    from qq.settings import get_settings

    st = get_settings()
    owner = await asyncpg.connect(host=st.db_host, port=st.db_port, user=row.owner_role_name, database=row.database_name,
                                  password=owner_secret_store().get(row.owner_secret_ref))
    history = f"{Q}/{s.sale['id']}/history"
    try:
        for table, column, path in (("quotation_audit_events", "commercial_data", "{state,version}"),
                                    ("quotation_state_snapshots", "commercial_snapshot", "{version}")):
            where = f"id = (SELECT id FROM {table} WHERE quotation_id = $1 AND redacted_hash IS NOT NULL LIMIT 1)"
            old = await owner.fetchval(f"SELECT {column} FROM {table} WHERE {where}", uuid.UUID(s.sale["id"]))
            await owner.execute(f"UPDATE {table} SET {column} = jsonb_set({column}, '{path}', '99') WHERE {where}",
                                uuid.UUID(s.sale["id"]))
            assert (await showroom.get(history, headers=H(s.owner))).json()["data"]["integrity_ok"] is False
            await owner.execute(f"UPDATE {table} SET {column} = $2::jsonb WHERE {where}", uuid.UUID(s.sale["id"]), old)
            assert (await showroom.get(history, headers=H(s.owner))).json()["data"]["integrity_ok"] is True
    finally:
        await owner.close()


async def test_waits_for_a_message_being_sent(admin, showroom):
    s = await messaging_showroom(admin, showroom)
    await send(showroom, s.owner, s.q["id"])
    url = f"{B}/customers/{s.buyer['id']}"
    for status in ("PROCESSING", "UNKNOWN_OUTCOME"):
        await sql(s, "UPDATE outbound_messages SET status = $1", status)
        r = await showroom.delete(url, headers=H(s.owner))
        assert r.status_code == 409 and r.json()["error"]["code"] == "MESSAGE_IN_PROGRESS"
        assert (await showroom.get(url, headers=H(s.owner))).json()["data"]["name"] == "Ravi Kumar"


async def test_files_that_couldnt_be_deleted_are_finished_later(admin, showroom, monkeypatch):
    s = await messaging_showroom(admin, showroom)
    assert (await showroom.get(f"{Q}/{s.q['id']}/pdf", headers=H(s.owner))).status_code == 200

    def broken(self, prefix):
        raise OSError("disk")

    with monkeypatch.context() as m:
        m.setattr(LocalObjectStore, "delete_prefix", broken)
        assert (await showroom.delete(f"{B}/customers/{s.buyer['id']}", headers=H(s.owner))).status_code == 200
    assert files(s)
    await clean_up()
    assert files(s) == []


async def test_a_read_only_showroom_can_still_delete(admin, showroom):
    s = await messaging_showroom(admin, showroom)
    r = await admin.put(f"{A}/showrooms/{s.tenant['id']}/subscription/status", headers=H(s.tok),
                        json={"status": "CANCELLED"})
    assert r.status_code == 200
    assert (await showroom.put(f"{B}/customers/{s.buyer['id']}", headers=H(s.owner), json={
        "name": "X", "phone": "9877777777"})).status_code == 403
    assert (await showroom.delete(f"{B}/customers/{s.buyer['id']}", headers=H(s.owner))).status_code == 200


# ---------- a whole showroom ----------

async def close(admin, s, **extra):
    name = (await admin.get(f"{A}/showrooms/{s.tenant['id']}/overview", headers=H(s.tok))).json()["data"]["name"]
    return await admin.post(f"{A}/showrooms/{s.tenant['id']}/close", headers=H(s.tok),
                            json={"reason": "They left", "confirm_name": name, **extra})


async def make_due(s) -> None:
    async with control_sessionmaker()() as c:
        await c.execute(text("UPDATE tenants SET delete_after = now() - interval '1 minute' WHERE id = :i"),
                        {"i": s.tenant["id"]})
        await c.commit()


async def postgres(query: str, *args):
    import asyncpg

    conn = await asyncpg.connect(**_admin_dsn())
    try:
        return await conn.fetchval(query, *args)
    finally:
        await conn.close()


async def test_closing_locks_everyone_out_and_can_be_undone(admin, showroom):
    s = await messaging_showroom(admin, showroom)
    url = f"{A}/showrooms/{s.tenant['id']}"
    assert (await close(admin, s, confirm_name="Something else")).json()["error"]["code"] == "NAME_MISMATCH"
    assert (await close(admin, s, delete_after_days=3)).status_code == 422
    await send(showroom, s.owner, s.q["id"])
    mail.SENT.clear()
    data = (await close(admin, s)).json()["data"]
    assert data["status"] == "CLOSED" and data["owners_told"] == data["owners"] == 1
    assert "permanently deleted" in mail.SENT[0].text and "copy of your records" in mail.SENT[0].text
    assert (await close(admin, s)).status_code == 409
    assert (await showroom.get(f"{B}/customers", headers=H(s.owner))).status_code == 403
    assert (await deliver()).sent == 0                              # nothing goes out in its name
    assert (await subscriptions.run_once()).failed == 0
    assert (await admin.post(f"{url}/owner-invitation", headers=H(s.tok), json={"email": "a@b.com"})).status_code == 409
    assert (await admin.post(f"{url}/suspend", headers=H(s.tok), json={"reason": "why not"})).status_code == 409

    assert await removal.run_once() == 0                            # 90 days haven't passed
    r = await admin.post(f"{url}/reopen", headers=H(s.tok))
    assert r.json()["data"]["status"] == "ACTIVE" and r.json()["data"]["delete_after"] is None
    assert (await showroom.get(f"{B}/customers", headers=H(s.owner))).status_code == 200
    assert (await admin.post(f"{url}/reopen", headers=H(s.tok))).status_code == 409


async def test_a_closed_showroom_is_deleted_for_good(admin, showroom):
    s, other = await messaging_showroom(admin, showroom), None
    from tests.test_leads import team

    other = await team(admin, showroom, s.tok)
    # The Head of Sales also works at the other showroom; a pending invitation is left open here.
    tid = uuid.UUID(s.tenant["id"])
    async with control_sessionmaker()() as c:
        shared = (await c.execute(text("SELECT user_id, email FROM tenant_memberships WHERE id = :i"),
                                  {"i": s.head["mid"]})).one()
        await c.execute(text("INSERT INTO tenant_memberships (tenant_id, user_id, email, role, status) "
                             "VALUES (:t, :u, :e, 'SALESPERSON', 'ACTIVE')"),
                        {"t": other.tenant["id"], "u": shared.user_id, "e": shared.email})
        await c.commit()
    await invite(showroom, s.owner)
    assert (await showroom.get(f"{Q}/{s.q['id']}/pdf", headers=H(s.owner))).status_code == 200
    async with control_sessionmaker()() as c:
        db = await c.get(TenantDatabase, tid)
        people = (await c.execute(text("SELECT email FROM tenant_memberships WHERE tenant_id = :t"), {"t": tid})
                  ).scalars().all()
    assert files(s)
    open_connection = await runtime_conn(s)                         # a service may still be connected
    assert (await close(admin, s)).status_code == 200
    await make_due(s)
    assert await removal.run_once() == 1
    assert open_connection.is_closed() or await _broken(open_connection)

    assert await postgres("SELECT count(*) FROM pg_database WHERE datname = $1", db.database_name) == 0
    assert await postgres("SELECT count(*) FROM pg_roles WHERE rolname = ANY($1)",
                          [db.owner_role_name, db.runtime_role_name]) == 0
    assert not (object_store().root / "showrooms" / s.tenant["id"]).exists()
    assert not owner_secret_store().exists(db.owner_secret_ref) and not secret_store().exists(db.runtime_secret_ref)
    async with control_sessionmaker()() as c:
        left = (await c.execute(text("SELECT email FROM user_accounts WHERE email = ANY(:p)"), {"p": people})).scalars().all()
        assert left == [shared.email]                               # still works elsewhere
        assert (await c.execute(text("SELECT count(*) FROM tenant_memberships WHERE tenant_id = :t"), {"t": tid})
                ).scalar_one() == 0
        tenant = await c.get(Tenant, tid)
        assert tenant.deleted_at is not None and (await c.get(TenantDatabase, tid)).state == "DELETED"

    # It's over: nothing runs again, it can't come back, and the other showroom is fine.
    assert await removal.run_once() == 0 and await worker.run_once() == 0
    r = await admin.post(f"{A}/showrooms/{tid}/reopen", headers=H(s.tok))
    assert r.status_code == 409 and r.json()["error"]["code"] == "SHOWROOM_DELETED"
    r = await admin.get(f"{A}/showrooms/{tid}/overview", headers=H(s.tok))
    assert r.status_code == 200 and r.json()["data"]["deleted_at"] and r.json()["data"]["owners"] == []
    assert (await admin.get(f"{A}/showrooms/{tid}/payments", headers=H(s.tok))).status_code == 200
    assert (await showroom.get(f"{B}/customers", headers=H(s.owner))).status_code == 401
    assert (await showroom.get(f"{B}/customers", headers=H(other.owner))).status_code == 200
    await clean_up()


async def _broken(conn) -> bool:
    try:
        await conn.fetchval("SELECT 1")
    except Exception:
        return True
    return False


async def test_a_failed_deletion_is_picked_up_again(admin, showroom, monkeypatch):
    s = await messaging_showroom(admin, showroom)
    assert (await close(admin, s)).status_code == 200
    await make_due(s)

    def broken(self, prefix):
        raise OSError("disk")

    with monkeypatch.context() as m:
        m.setattr(LocalObjectStore, "delete_prefix", broken)
        assert await removal.run_once() == 0
    view = (await admin.get(f"{A}/showrooms/{s.tenant['id']}/overview", headers=H(s.tok))).json()["data"]
    assert view["deleted_at"] is None
    assert (view["provisioning"]["state"], view["provisioning"]["last_error_code"]) == ("DELETING", "DELETE_OSError")
    assert (await admin.post(f"{A}/showrooms/{s.tenant['id']}/reopen", headers=H(s.tok))).status_code == 409
    assert await removal.run_once() == 0                            # not straight away
    async with control_sessionmaker()() as c:
        await c.execute(text("UPDATE tenant_databases SET updated_at = now() - interval '11 minutes'"))
        await c.commit()
    assert await removal.run_once() == 1
