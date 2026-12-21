"""Subscription lifecycle job: moves subscriptions through overdue, grace and read-only, and sends billing and
trial notices.

    python -m qq.jobs.subscriptions            # loop: queued notices every minute, the lifecycle every 15
    python -m qq.jobs.subscriptions --once     # one pass

Each subscription is handled in its own transaction with its row locked (SKIP LOCKED), so two copies of the job
never act on the same subscription, and notices are recorded once per period, so reruns repeat nothing.
"""
import argparse
import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import or_, select

from qq.control.billing import advance, as_of, ist_date, read_only_from
from qq.control.billing_notices import deliver_queued, notify_owners
from qq.control.db import control_sessionmaker
from qq.control.models import Subscription, SubscriptionNotice, Tenant
from qq.control.orders import apply_switch

log = logging.getLogger("qq.jobs.subscriptions")
TRIAL_WARNING = timedelta(days=3)
NOTICE_FOR = {"PAST_DUE": "PAST_DUE", "GRACE": "GRACE", "CANCELLED": "READ_ONLY"}


@dataclass
class PassResult:
    checked: int = 0
    transitions: list = field(default_factory=list)
    notices: int = 0
    failed: int = 0


async def run_once(at: datetime | None = None) -> PassResult:
    at = as_of(at)
    result = PassResult()
    result.notices += await send_queued()
    async with control_sessionmaker()() as session:
        tenant_ids = (await session.execute(select(Subscription.tenant_id).where(
            Subscription.status.in_(("ACTIVE", "PAST_DUE", "GRACE")),
            Subscription.current_period_end.is_not(None), Subscription.tenant_id.in_(
                select(Tenant.id).where(Tenant.status != "CLOSED"))))).scalars().all()
    for tenant_id in tenant_ids:
        async with control_sessionmaker()() as session:
            try:
                sub = (await session.execute(select(Subscription).where(Subscription.tenant_id == tenant_id)
                                             .with_for_update(skip_locked=True))).scalar_one_or_none()
                if sub is None:
                    continue
                result.checked += 1
                tenant = await session.get(Tenant, tenant_id)
                await apply_switch(session, sub, at)
                for status in advance(session, sub, at):
                    result.transitions.append((tenant_id, status))
                    result.notices += await notify_owners(session, tenant, NOTICE_FOR[status], sub.current_period_end,
                                                          {"read_only_from": read_only_from(sub)})
                if sub.status == "ACTIVE" and not sub.cancel_at_period_end:
                    days = (ist_date(sub.current_period_end) - ist_date(at)).days
                    if 0 <= days <= 7:
                        result.notices += await notify_owners(session, tenant, "DUE_IN_7_DAYS", sub.current_period_end)
                    if 0 <= days <= 1:
                        result.notices += await notify_owners(session, tenant, "DUE_TOMORROW", sub.current_period_end)
                await session.commit()
            except Exception:
                await session.rollback()
                result.failed += 1
                log.exception("Subscription pass failed for showroom %s", tenant_id)
    await trial_notices(at, result)
    return result


async def trial_notices(at: datetime, result: PassResult) -> None:
    """Tells Owners 3 days before the free trial ends, and once it has. Only notices: the trial ends by its date
    (entitlements.standing_of), whether or not this job runs."""
    told = select(SubscriptionNotice.id).where(SubscriptionNotice.tenant_id == Tenant.id,
                                               SubscriptionNotice.kind == "TRIAL_ENDED").exists()
    due = (select(Tenant.id).outerjoin(Subscription, Subscription.tenant_id == Tenant.id)
           .where(Tenant.status == "ACTIVE", Tenant.trial_ends_at <= at + TRIAL_WARNING, ~told,
                  or_(Subscription.id.is_(None), Subscription.status == "PENDING")))
    async with control_sessionmaker()() as session:
        tenant_ids = (await session.execute(due)).scalars().all()
    for tenant_id in tenant_ids:
        async with control_sessionmaker()() as session:
            try:
                # Again, in case it has paid since the list was made.
                if (await session.execute(due.where(Tenant.id == tenant_id))).first() is None:
                    continue
                tenant = await session.get(Tenant, tenant_id)
                kind = "TRIAL_ENDED" if at >= tenant.trial_ends_at else "TRIAL_ENDING"
                result.notices += await notify_owners(session, tenant, kind, tenant.trial_ends_at)
                await session.commit()
            except Exception:
                await session.rollback()
                result.failed += 1
                log.exception("Trial notice failed for showroom %s", tenant_id)


async def send_queued() -> int:
    async with control_sessionmaker()() as session:
        return await deliver_queued(session)


async def run_forever(interval: float = 60.0, lifecycle_every: int = 15) -> None:
    turn = 0
    while True:
        await (run_once() if turn % lifecycle_every == 0 else send_queued())
        turn += 1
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
