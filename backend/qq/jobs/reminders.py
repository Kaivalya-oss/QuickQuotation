"""Reminder job: in-app notifications for upcoming and overdue follow-ups and upcoming test rides.

Runs as its own process and handles one showroom at a time, each in its own database session:

    python -m qq.jobs.reminders            # loop every minute
    python -m qq.jobs.reminders --once     # one pass (tests, cron)

Idempotent: every reminder has a dedupe key, so running the job repeatedly (or two copies at once) creates each
reminder once. Only ACTIVE showrooms with a READY database are processed, and only active members are notified.

PROVISIONAL settings (OD-5, ADR-12 are open): REMINDER_LEAD_MINUTES (default 60) is how far ahead "upcoming"
reminders go out. MISSED_AFTER_HOURS is unset by default, so follow-ups are never marked MISSED automatically;
when set, SCHEDULED follow-ups that many hours overdue are marked MISSED by the system.

Where the plan includes leads.inactivity_detection, each person is told once a day, from QUIET_DIGEST_HOUR (IST,
default 9), how many of their leads have gone quiet; managers get the whole showroom's number.

Where it includes leads.auto_escalation, ignored leads are reported to managers (jobs/escalation.py).

It also queues the automatic emails to customers (messaging/reminders.py); the messaging job sends them.
"""
import argparse
import asyncio
import logging
import uuid
from dataclasses import dataclass
from datetime import timedelta

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import select

from qq.control.db import control_sessionmaker
from qq.control.entitlements import resolve
from qq.control.models import Tenant, TenantDatabase, TenantMembership
from qq.errors import DatabaseUnavailable
from qq.jobs.escalation import FEATURE as ESCALATION
from qq.jobs.escalation import escalate
from qq.messaging import reminders
from qq.messaging.policy import FEATURE_KEYS, LIMIT_KEYS
from qq.security import now
from qq.settings import BACKEND_DIR
from qq.showroom.crm_common import activity
from qq.showroom.notifications import _customer_name, _when, follow_up_customer, push
from qq.showroom.tenant_db import session_for
from qq.showroom_db.crm import FollowUp, TestRide

log = logging.getLogger("qq.jobs.reminders")


class ReminderSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", extra="ignore")
    lead_minutes: int = Field(60, alias="REMINDER_LEAD_MINUTES", ge=1, le=7 * 24 * 60)
    quiet_digest_hour: int = Field(9, alias="QUIET_DIGEST_HOUR", ge=0, le=23)
    missed_after_hours: int | None = Field(None, alias="MISSED_AFTER_HOURS", ge=1)


@dataclass
class PassResult:
    showrooms: int = 0
    created: int = 0
    marked_missed: int = 0
    released: int = 0
    customer_emails: int = 0
    failed: int = 0


@dataclass
class Showroom:
    tenant_id: uuid.UUID
    active: set[uuid.UUID]
    managers: set[uuid.UUID]
    by_role: dict[str, set[uuid.UUID]]
    former: dict[uuid.UUID, str]  # inactive membership id -> deactivation stamp
    quiet_alerts: bool
    escalation: bool
    reminder_emails: int  # monthly email allowance, or 0 when the plan has no reminders to customers


async def _eligible_showrooms() -> list[Showroom]:
    """Open showrooms whose plan includes in-app reminders, with their members."""
    out = []
    async with control_sessionmaker()() as control:
        tenants = (await control.execute(select(Tenant).join(TenantDatabase, TenantDatabase.tenant_id == Tenant.id)
                                         .where(Tenant.status == "ACTIVE", TenantDatabase.state == "READY"))).scalars()
        for tenant in list(tenants):
            plan = await resolve(control, tenant)
            if not plan.allows("reminders.in_app") or plan.standing in ("READ_ONLY", "SUSPENDED"):
                continue
            members = (await control.execute(select(TenantMembership).where(
                TenantMembership.tenant_id == tenant.id))).scalars().all()
            out.append(Showroom(
                tenant_id=tenant.id,
                active={m.id for m in members if m.status == "ACTIVE"},
                managers={m.id for m in members if m.status == "ACTIVE" and m.role in ("OWNER", "HEAD_OF_SALES")},
                by_role={role: {m.id for m in members if m.status == "ACTIVE" and m.role == role}
                         for role in ("OWNER", "HEAD_OF_SALES")},
                former={m.id: (m.deactivated_at.isoformat() if m.deactivated_at else "unknown")
                        for m in members if m.status != "ACTIVE"},
                quiet_alerts=plan.allows("leads.inactivity_detection"),
                escalation=plan.allows(ESCALATION),
                reminder_emails=plan.limit(LIMIT_KEYS["EMAIL"])
                if plan.allows(reminders.FEATURE) and plan.allows(FEATURE_KEYS["EMAIL"]) else 0))
    return out


async def release_former_members_work(db, room: Showroom) -> int:
    """Repair pass: open work still assigned to someone who isn't an active member is released (e.g. when the
    release at deactivation time failed). Ids that aren't members at all are released too."""
    from sqlalchemy import union

    from qq.showroom.ownership import OPEN_FOLLOW_UP, OPEN_LEAD, OPEN_RIDE, release_and_tell_managers
    from qq.showroom_db.crm import Lead

    holders = (await db.execute(union(
        select(Lead.assigned_to_membership_id).where(Lead.status.in_(OPEN_LEAD)),
        select(FollowUp.assigned_to_membership_id).where(FollowUp.status.in_(OPEN_FOLLOW_UP)),
        select(TestRide.assigned_to_membership_id).where(TestRide.status.in_(OPEN_RIDE))))).scalars().all()
    released = 0
    for holder in holders:
        if holder is None or holder in room.active:
            continue
        counts = await release_and_tell_managers(db, holder, None, room.managers, room.former.get(holder, "unknown"))
        released += sum(counts.values())
    return released


def _india(at):
    return at + timedelta(hours=5, minutes=30)


async def quiet_lead_alerts(db, room: Showroom, cfg: ReminderSettings) -> int:
    from qq.showroom.insights import QUIET_DAYS, quiet_by_assignee

    current = now()
    india = _india(current)
    if not room.quiet_alerts or india.hour < cfg.quiet_digest_hour:
        return 0
    counts = await quiet_by_assignee(db, current)
    told = {mid: n for mid, n in counts.items() if mid in room.active}
    if counts:
        told.update({manager: sum(counts.values()) for manager in room.managers})
    sent = 0
    for mid, n in told.items():
        leads, whose = "lead has" if n == 1 else "leads have", " in the showroom" if mid in room.managers else ""
        sent += await push(db, recipient=mid, type_="LEADS_QUIET", title=f"{n} {leads} gone quiet{whose}",
                           body=f"Nothing has happened for {QUIET_DAYS} days or more, and nothing is planned.",
                           link="/insights", dedupe_key=f"leads-quiet:{india.date().isoformat()}")
    return sent


async def remind_showroom(room: Showroom, cfg: ReminderSettings) -> tuple[int, int, int]:
    tenant_id, active = room.tenant_id, room.active
    current = now()
    horizon = current + timedelta(minutes=cfg.lead_minutes)
    created = missed = 0
    async with await session_for(tenant_id) as db:
        released = await release_former_members_work(db, room)
        created += await quiet_lead_alerts(db, room, cfg)
        upcoming = (await db.execute(select(FollowUp).where(
            FollowUp.status == "SCHEDULED", FollowUp.scheduled_at >= current, FollowUp.scheduled_at <= horizon)))\
            .scalars().all()
        for f in upcoming:
            if f.assigned_to_membership_id in active:
                created += await push(db, recipient=f.assigned_to_membership_id, type_="FOLLOW_UP_UPCOMING",
                                      title=f"Upcoming follow-up: {f.type.lower()}",
                                      body=f"{await follow_up_customer(db, f)}, {_when(f.scheduled_at)}",
                                      link=f"/follow-ups/{f.id}", subject_type="FOLLOW_UP", subject_id=f.id,
                                      dedupe_key=f"follow-up-upcoming:{f.id}")
        overdue = (await db.execute(select(FollowUp).where(FollowUp.status == "SCHEDULED",
                                                           FollowUp.scheduled_at < current))).scalars().all()
        for f in overdue:
            if f.assigned_to_membership_id in active:
                created += await push(db, recipient=f.assigned_to_membership_id, type_="FOLLOW_UP_OVERDUE",
                                      title=f"Overdue follow-up: {f.type.lower()}",
                                      body=f"{await follow_up_customer(db, f)}, was due {_when(f.scheduled_at)}", link=f"/follow-ups/{f.id}",
                                      subject_type="FOLLOW_UP", subject_id=f.id,
                                      dedupe_key=f"follow-up-overdue:{f.id}")
            if cfg.missed_after_hours and f.scheduled_at < current - timedelta(hours=cfg.missed_after_hours):
                locked = await db.get(FollowUp, f.id, with_for_update=True)
                if locked.status == "SCHEDULED":
                    locked.status, locked.closed_reason = "MISSED", "Not completed in time"
                    locked.version += 1
                    activity(None, db=db, subject_type="FOLLOW_UP", subject_id=f.id, lead_id=f.lead_id,
                             action="FOLLOW_UP_MISSED", details={"by": "system",
                                                                 "after_hours": cfg.missed_after_hours})
                    missed += 1
        rides = (await db.execute(select(TestRide).where(
            TestRide.status.in_(("REQUESTED", "CONFIRMED")), TestRide.scheduled_at >= current,
            TestRide.scheduled_at <= horizon))).scalars().all()
        for t in rides:
            if t.assigned_to_membership_id in active:
                created += await push(db, recipient=t.assigned_to_membership_id, type_="TEST_RIDE_UPCOMING",
                                      title="Upcoming test ride",
                                      body=f"{await _customer_name(db, t.customer_id)}, {_when(t.scheduled_at)}",
                                      link=f"/test-rides/{t.id}", subject_type="TEST_RIDE", subject_id=t.id,
                                      # the time is part of the key, so a rescheduled ride is reminded again
                                      dedupe_key=f"test-ride-upcoming:{t.id}:{t.scheduled_at.isoformat()}")
        await db.commit()
        # On its own: it holds leads while it works, which must not wait behind (or undo) the reminders above.
        if room.escalation and _india(current).hour >= cfg.quiet_digest_hour:
            created += await escalate(db, room.by_role)
            await db.commit()
    return created, missed, released


async def run_once(cfg: ReminderSettings | None = None) -> PassResult:
    cfg = cfg or ReminderSettings()
    result = PassResult()
    for room in await _eligible_showrooms():
        result.showrooms += 1
        try:
            created, missed, released = await remind_showroom(room, cfg)
            result.created += created
            result.marked_missed += missed
            result.released += released
            if room.reminder_emails:
                async with control_sessionmaker()() as control, await session_for(room.tenant_id) as db:
                    result.customer_emails += await reminders.queue(control, db, room.tenant_id, room.reminder_emails)
        except DatabaseUnavailable:  # the customer's own database is out of reach; next time
            result.failed += 1
        except Exception:  # one showroom's failure never stops the others
            result.failed += 1
            log.exception("Reminder pass failed for showroom %s", room.tenant_id)
    return result


async def run_forever(interval: float = 60.0) -> None:
    while True:
        await run_once()
        await asyncio.sleep(interval)


if __name__ == "__main__":
    from qq.process import start_worker

    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    once = parser.parse_args().once

    async def main() -> None:
        await start_worker("jobs")
        await (run_once() if once else run_forever())

    asyncio.run(main())
