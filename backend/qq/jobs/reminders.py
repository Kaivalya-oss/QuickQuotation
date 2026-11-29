"""Reminder job: in-app notifications for upcoming and overdue follow-ups and upcoming test rides.

Runs as its own process and handles one showroom at a time, each in its own database session:

    python -m qq.jobs.reminders            # loop every minute
    python -m qq.jobs.reminders --once     # one pass (tests, cron)

Idempotent: every reminder has a dedupe key, so running the job repeatedly (or two copies at once) creates each
reminder once. Only ACTIVE showrooms with a READY database are processed, and only active members are notified.

PROVISIONAL settings (OD-5, ADR-12 are open): REMINDER_LEAD_MINUTES (default 60) is how far ahead "upcoming"
reminders go out. MISSED_AFTER_HOURS is unset by default, so follow-ups are never marked MISSED automatically;
when set, SCHEDULED follow-ups that many hours overdue are marked MISSED by the system.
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
from qq.security import now
from qq.settings import BACKEND_DIR
from qq.showroom.crm_common import activity
from qq.showroom.notifications import _customer_name, _when, push
from qq.showroom.tenant_db import session_for
from qq.showroom_db.crm import FollowUp, TestRide

log = logging.getLogger("qq.jobs.reminders")


class ReminderSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", extra="ignore")
    lead_minutes: int = Field(60, alias="REMINDER_LEAD_MINUTES", ge=1, le=7 * 24 * 60)
    missed_after_hours: int | None = Field(None, alias="MISSED_AFTER_HOURS", ge=1)


@dataclass
class PassResult:
    showrooms: int = 0
    created: int = 0
    marked_missed: int = 0
    failed: int = 0


async def _eligible_showrooms() -> list[tuple[uuid.UUID, set[uuid.UUID]]]:
    """(tenant id, active member ids) for open showrooms whose plan includes in-app reminders."""
    out = []
    async with control_sessionmaker()() as control:
        tenants = (await control.execute(select(Tenant).join(TenantDatabase, TenantDatabase.tenant_id == Tenant.id)
                                         .where(Tenant.status == "ACTIVE", TenantDatabase.state == "READY"))).scalars()
        for tenant in list(tenants):
            plan = await resolve(control, tenant)
            if not plan.allows("reminders.in_app") or plan.standing in ("READ_ONLY", "SUSPENDED"):
                continue
            members = (await control.execute(select(TenantMembership.id).where(
                TenantMembership.tenant_id == tenant.id, TenantMembership.status == "ACTIVE"))).scalars().all()
            out.append((tenant.id, set(members)))
    return out


async def remind_showroom(tenant_id: uuid.UUID, active: set[uuid.UUID], cfg: ReminderSettings) -> tuple[int, int]:
    current = now()
    horizon = current + timedelta(minutes=cfg.lead_minutes)
    created = missed = 0
    async with await session_for(tenant_id) as db:
        upcoming = (await db.execute(select(FollowUp).where(
            FollowUp.status == "SCHEDULED", FollowUp.scheduled_at >= current, FollowUp.scheduled_at <= horizon)))\
            .scalars().all()
        for f in upcoming:
            if f.assigned_to_membership_id in active:
                created += await push(db, recipient=f.assigned_to_membership_id, type_="FOLLOW_UP_UPCOMING",
                                      title=f"Upcoming follow-up: {f.type.lower()}", body=_when(f.scheduled_at),
                                      link=f"/follow-ups/{f.id}", subject_type="FOLLOW_UP", subject_id=f.id,
                                      dedupe_key=f"follow-up-upcoming:{f.id}")
        overdue = (await db.execute(select(FollowUp).where(FollowUp.status == "SCHEDULED",
                                                           FollowUp.scheduled_at < current))).scalars().all()
        for f in overdue:
            if f.assigned_to_membership_id in active:
                created += await push(db, recipient=f.assigned_to_membership_id, type_="FOLLOW_UP_OVERDUE",
                                      title=f"Overdue follow-up: {f.type.lower()}",
                                      body=f"Was due {_when(f.scheduled_at)}", link=f"/follow-ups/{f.id}",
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
    return created, missed


async def run_once(cfg: ReminderSettings | None = None) -> PassResult:
    cfg = cfg or ReminderSettings()
    result = PassResult()
    for tenant_id, active in await _eligible_showrooms():
        result.showrooms += 1
        try:
            created, missed = await remind_showroom(tenant_id, active, cfg)
            result.created += created
            result.marked_missed += missed
        except Exception:  # one showroom's failure never stops the others
            result.failed += 1
            log.exception("Reminder pass failed for showroom %s", tenant_id)
    return result


async def run_forever(interval: float = 60.0) -> None:
    while True:
        await run_once()
        await asyncio.sleep(interval)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    asyncio.run(run_once() if parser.parse_args().once else run_forever())
