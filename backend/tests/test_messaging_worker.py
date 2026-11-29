"""Messaging worker: delivery, quotation SENT and audit, retries with backoff, dead letters, unknown outcomes that
are reconciled and never blindly resent, lapsed leases, concurrent workers, and the allowance afterwards."""
import asyncio
import uuid

from qq.jobs.messaging import RECONCILE_AFTER, run_once
from qq.messaging.providers import MEMORY_EMAIL, SANDBOX_WHATSAPP, Permanent, Transient, Unknown
from tests.conftest import H
from tests.test_messaging import Q, USAGE, messaging_showroom, send
from tests.test_quotations import runtime_conn

N = "/api/v1/notifications"


async def messages(showroom, s, qid=None) -> list:
    return (await showroom.get(f"{Q}/{qid or s.q['id']}/messages", headers=H(s.owner))).json()["data"]


async def sql(s, statement: str, *args):
    conn = await runtime_conn(s)
    try:
        return await conn.execute(statement, *args)
    finally:
        await conn.close()


async def test_delivery_marks_the_quotation_sent_and_records_it(admin, showroom):
    s = await messaging_showroom(admin, showroom)
    m = (await send(showroom, s.owner, s.q["id"])).json()["data"]
    result = await run_once()
    assert result.sent == 1 and result.failed_showrooms == 0
    assert len(MEMORY_EMAIL.sent) == 1
    mail = MEMORY_EMAIL.sent[0]
    assert mail.to == "ravi@example.com" and s.q["number"] in mail.subject and mail.attachment[2] == "application/pdf"
    stored = await showroom.get(f"{Q}/{s.q['id']}/documents/{m['document_id']}/pdf", headers=H(s.owner))
    assert mail.attachment[1] == stored.content  # exactly the stored, hash-checked PDF
    sent = (await messages(showroom, s))[0]
    assert sent["status"] == "COMPLETED" and sent["dispatched_at"]
    assert [h["status"] for h in sent["history"]] == ["PENDING", "PROCESSING", "COMPLETED"]
    q = (await showroom.get(f"{Q}/{s.q['id']}", headers=H(s.owner))).json()["data"]
    assert q["status"] == "SENT"
    history = (await showroom.get(f"{Q}/{s.q['id']}/history", headers=H(s.owner))).json()["data"]
    assert history["events"][-1]["operation"] == "DISPATCH_RECORDED" and history["integrity_ok"]
    usage = (await showroom.get(USAGE, headers=H(s.owner))).json()["data"]["email"]
    assert (usage["consumed"], usage["reserved"]) == (1, 0)
    assert (await run_once()).sent == 0  # nothing left


async def test_temporary_failures_back_off_then_succeed(admin, showroom):
    s = await messaging_showroom(admin, showroom)
    await send(showroom, s.owner, s.q["id"])
    MEMORY_EMAIL.script.append(Transient("SMTP_UNREACHABLE"))
    assert (await run_once()).retried == 1
    assert (await messages(showroom, s))[0]["status"] == "RETRYABLE"
    assert (await run_once()).sent == 0  # not due yet
    await sql(s, "UPDATE outbound_messages SET next_retry_at = now() - interval '1 second'")
    assert (await run_once()).sent == 1
    assert (await messages(showroom, s))[0]["attempts"] == 2


async def test_permanent_failure_dead_letters_frees_the_allowance_and_tells_the_sender(admin, showroom):
    s = await messaging_showroom(admin, showroom, email_limit=1)
    await send(showroom, s.owner, s.q["id"])
    assert (await send(showroom, s.owner, s.q["id"])).status_code == 403  # allowance used
    MEMORY_EMAIL.script.append(Permanent("RECIPIENT_REFUSED"))
    assert (await run_once()).dead == 1
    m = (await messages(showroom, s))[0]
    assert m["status"] == "DEAD_LETTER" and m["error_code"] == "RECIPIENT_REFUSED"
    notes = (await showroom.get(N, headers=H(s.owner))).json()["data"]["items"]
    assert [n["type"] for n in notes] == ["MESSAGE_FAILED"]
    assert (await showroom.get(f"{Q}/{s.q['id']}", headers=H(s.owner))).json()["data"]["status"] == "ISSUED"
    assert (await send(showroom, s.owner, s.q["id"])).status_code == 202  # failed sends don't count


async def test_repeated_temporary_failures_give_up(admin, showroom):
    s = await messaging_showroom(admin, showroom)
    await send(showroom, s.owner, s.q["id"])
    MEMORY_EMAIL.script.extend([Transient("SMTP_UNREACHABLE")] * 5)
    for _ in range(5):
        await run_once()
        await sql(s, "UPDATE outbound_messages SET next_retry_at = now() - interval '1 second' "
                     "WHERE status = 'RETRYABLE'")
    m = (await messages(showroom, s))[0]
    assert m["status"] == "DEAD_LETTER" and m["attempts"] == 5


async def test_unknown_outcome_is_reconciled_not_resent(admin, showroom):
    s = await messaging_showroom(admin, showroom)
    m = (await send(showroom, s.owner, s.q["id"], "whatsapp")).json()["data"]
    SANDBOX_WHATSAPP.script.append(Unknown("TIMEOUT_AFTER_SEND"))
    assert (await run_once()).unknown == 1
    assert len(SANDBOX_WHATSAPP.sent) == 1
    # The provider did get it: reconciliation completes it without sending again.
    SANDBOX_WHATSAPP.delivered.add(uuid.UUID(m["id"]))
    assert (await run_once()).reconciled == 1
    assert len(SANDBOX_WHATSAPP.sent) == 1
    assert (await messages(showroom, s))[0]["status"] == "COMPLETED"
    usage = (await showroom.get(USAGE, headers=H(s.owner))).json()["data"]["whatsapp"]
    assert (usage["consumed"], usage["reserved"]) == (1, 0)


async def test_unknown_outcome_retried_only_once_confirmed_missing(admin, showroom):
    s = await messaging_showroom(admin, showroom)
    await send(showroom, s.owner, s.q["id"], "whatsapp")
    SANDBOX_WHATSAPP.script.append(Unknown("TIMEOUT_AFTER_SEND"))
    await run_once()
    await run_once()  # provider says not found, but it's too early to be sure: still waiting
    assert (await messages(showroom, s))[0]["status"] == "UNKNOWN_OUTCOME" and len(SANDBOX_WHATSAPP.sent) == 1
    minutes = int(RECONCILE_AFTER.total_seconds() // 60) + 1
    await sql(s, f"UPDATE outbound_messages SET unknown_since = now() - interval '{minutes} minutes'")
    await run_once()  # confirmed missing -> retryable, then due straight away on the next pass
    assert (await messages(showroom, s))[0]["status"] in ("RETRYABLE", "COMPLETED")
    await run_once()
    assert (await messages(showroom, s))[0]["status"] == "COMPLETED" and len(SANDBOX_WHATSAPP.sent) == 2


async def test_unverifiable_outcome_is_dead_lettered_with_a_warning(admin, showroom, monkeypatch):
    s = await messaging_showroom(admin, showroom)
    await send(showroom, s.owner, s.q["id"])
    MEMORY_EMAIL.script.append(Unknown("SMTP_INTERRUPTED"))
    await run_once()

    async def cant_tell(message_id):
        return None

    monkeypatch.setattr(MEMORY_EMAIL, "lookup", cant_tell)
    await sql(s, "UPDATE outbound_messages SET unknown_since = now() - interval '11 minutes'")
    await run_once()
    m = (await messages(showroom, s))[0]
    assert m["status"] == "DEAD_LETTER" and m["error_code"] == "UNVERIFIED_OUTCOME" and len(MEMORY_EMAIL.sent) == 1
    note = (await showroom.get(N, headers=H(s.owner))).json()["data"]["items"][0]
    assert "Check with them before sending again" in note["body"]


async def test_lapsed_lease_becomes_unknown_not_resent(admin, showroom):
    s = await messaging_showroom(admin, showroom)
    await send(showroom, s.owner, s.q["id"])
    await sql(s, "UPDATE outbound_messages SET status = 'PROCESSING', attempts = 1, "
                 "leased_until = now() - interval '1 second', lease_token = gen_random_uuid()")
    result = await run_once()
    assert result.unknown == 1 and len(MEMORY_EMAIL.sent) == 0
    m = (await messages(showroom, s))[0]
    assert m["status"] == "UNKNOWN_OUTCOME" and m["error_code"] == "LEASE_EXPIRED"


async def test_concurrent_workers_send_each_message_once(admin, showroom):
    s = await messaging_showroom(admin, showroom)
    for _ in range(4):
        await send(showroom, s.owner, s.q["id"])
    results = await asyncio.gather(run_once(), run_once(), run_once())
    assert sum(r.sent for r in results) == 4 and len(MEMORY_EMAIL.sent) == 4
    assert len({m.message_id for m in MEMORY_EMAIL.sent}) == 4
    assert all(m["status"] == "COMPLETED" for m in await messages(showroom, s))


async def test_a_tampered_pdf_is_never_sent(admin, showroom):
    s = await messaging_showroom(admin, showroom)
    m = (await send(showroom, s.owner, s.q["id"])).json()["data"]
    from qq.storage import object_store

    conn = await runtime_conn(s)
    try:
        key = await conn.fetchval("SELECT pdf_object_key FROM quotation_documents WHERE id = $1",
                                  uuid.UUID(m["document_id"]))
    finally:
        await conn.close()
    path = object_store()._path(key)
    path.write_bytes(path.read_bytes() + b"tampered")
    assert (await run_once()).dead == 1 and len(MEMORY_EMAIL.sent) == 0
    assert (await messages(showroom, s))[0]["error_code"].startswith("PREPARE_FAILED")
