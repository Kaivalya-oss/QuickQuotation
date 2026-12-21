"""Billing notices to a showroom's active Owners, in-app and by platform email (approved 2026-11-30).

Each notice is recorded once per showroom, kind and billing period (subscription_notices); it is sent in the same
step, and if sending fails the record is rolled back so the next run tries again. Platform email doesn't count
against the showroom's own sending allowance.
"""
import logging
import uuid
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from qq import mail
from qq.control.models import SubscriptionNotice, Tenant, TenantDatabase, TenantMembership, UserAccount
from qq.errors import DatabaseUnavailable
from qq.security import now

log = logging.getLogger("qq.billing")
IST = timedelta(hours=5, minutes=30)


def _day(at: datetime | None) -> str:
    return (at + IST).strftime("%d %b %Y") if at else "-"


def texts(kind: str, tenant: Tenant, due: datetime | None, extra: dict) -> tuple[str, str]:
    name = tenant.name
    return {
        "TRIAL_ENDING": (f"{name}: free trial ends on {_day(due)}",
                         f"Your free QuickQuotation trial for {name} ends on {_day(due)}. It includes the "
                         "Advanced plan's features. To keep working after that, open Plans and ask for the one you want."),
        "TRIAL_ENDED": (f"{name}: free trial ended",
                        f"The free trial for {name} has ended, so it is read-only. You can still sign in, view and "
                        "export your records; open Plans to choose a plan. Your first payment restores access "
                        "straight away."),
        "PLAN_APPROVED": (f"{name}: your plan has been changed",
                          f"The plan you asked for is now set for {name}. Open Plans to see what it includes."),
        "PLAN_REJECTED": (f"{name}: your plan request was declined",
                          f"Your plan stays as it is. Open Plans in {name} to see the reason."),
        "PLAN_UPGRADED": (f"{name}: your new plan is active",
                          f"Thank you. {name} has moved up to the plan you paid for. The date it is paid until "
                          "hasn't changed."),
        "CREDITS_ADDED": (f"{name}: message credits added",
                          f"Thank you. The message credits you paid for have been added to {name}. They are used once "
                          "the month's own allowance runs out, and they don't expire."),
        "CREDITS_GIVEN": (f"{name}: message credits added",
                          f"Message credits have been added to {name}. They are used once the month's own allowance "
                          "runs out, and they don't expire."),
        "DUE_IN_7_DAYS": (f"{name}: subscription due on {_day(due)}",
                          f"Your QuickQuotation subscription for {name} is due on {_day(due)}."),
        "DUE_TOMORROW": (f"{name}: subscription due tomorrow",
                         f"Your QuickQuotation subscription for {name} is due tomorrow ({_day(due)})."),
        "PAST_DUE": (f"{name}: subscription payment overdue",
                     f"The payment due on {_day(due)} hasn't been received. Everything keeps working for now; "
                     f"{name} becomes read-only on {_day(extra.get('read_only_from'))} if it stays unpaid."),
        "GRACE": (f"{name}: grace period started",
                  f"{name} is in its grace period. It becomes read-only on {_day(extra.get('read_only_from'))} "
                  "unless the subscription is paid."),
        "READ_ONLY": (f"{name} is now read-only",
                      f"{name} is read-only because the subscription ended. You can still sign in, view and export "
                      "your records; paying the subscription restores full access straight away."),
        "REACTIVATED": (f"{name}: subscription active",
                        f"Thank you. {name}'s subscription is active until {_day(due)}."),
    }[kind]


def _link(kind: str) -> str:
    if kind.startswith("CREDITS_"):
        return "/credits"
    return "/plans" if kind.startswith(("PLAN_", "TRIAL_")) else "/settings/subscription"


async def _owners(control: AsyncSession, tenant_id: uuid.UUID) -> list[tuple[uuid.UUID, str]]:
    rows = await control.execute(select(TenantMembership.id, UserAccount.email).join(
        UserAccount, UserAccount.id == TenantMembership.user_id).where(
        TenantMembership.tenant_id == tenant_id, TenantMembership.role == "OWNER",
        TenantMembership.status == "ACTIVE"))
    return list(rows.tuples().all())


async def notify_owners(control: AsyncSession, tenant: Tenant, kind: str, period_end: datetime,
                        extra: dict | None = None) -> bool:
    """Sends the notice unless it was already sent for this period. Returns True if it was sent now.
    The caller commits the control session afterwards."""
    if not await _record(control, tenant, kind, period_end, sent_at=now()):
        return False
    await _deliver(control, tenant, kind, period_end, extra)
    return True


async def queue_notice(control: AsyncSession, tenant: Tenant, kind: str, period_end: datetime) -> bool:
    """For the admin API, which can't open a showroom's database: the subscriptions job sends it within a minute."""
    return await _record(control, tenant, kind, period_end, sent_at=None)


async def deliver_queued(control: AsyncSession) -> int:
    """Sends queued notices, oldest first, each committed on its own. One that fails stays queued."""
    ids = (await control.execute(select(SubscriptionNotice.id).where(SubscriptionNotice.sent_at.is_(None))
                                 .order_by(SubscriptionNotice.created_at))).scalars().all()
    sent = 0
    for notice_id in ids:
        try:
            notice = (await control.execute(select(SubscriptionNotice).where(
                SubscriptionNotice.id == notice_id, SubscriptionNotice.sent_at.is_(None))
                .with_for_update(skip_locked=True))).scalar_one_or_none()
            if notice is None:
                continue
            notice.sent_at = now()
            await _deliver(control, await control.get(Tenant, notice.tenant_id), notice.kind, notice.period_end, None)
            await control.commit()
            sent += 1
        except Exception:
            await control.rollback()
            log.exception("Billing notice %s failed; it stays queued", notice_id)
    return sent


async def _record(control: AsyncSession, tenant: Tenant, kind: str, period_end: datetime,
                  sent_at: datetime | None) -> bool:
    return (await control.execute(insert(SubscriptionNotice).values(
        tenant_id=tenant.id, kind=kind, period_end=period_end, sent_at=sent_at).on_conflict_do_nothing(
        constraint="uq_subscription_notices").returning(SubscriptionNotice.id))).first() is not None


async def _deliver(control: AsyncSession, tenant: Tenant, kind: str, period_end: datetime,
                   extra: dict | None) -> None:
    title, body = texts(kind, tenant, period_end, extra or {})
    owners = await _owners(control, tenant.id)
    db_row = await control.get(TenantDatabase, tenant.id)
    if db_row is not None and db_row.state == "READY" and owners:
        from qq.showroom.notifications import push
        from qq.showroom.tenant_db import session_for

        try:
            async with await session_for(tenant.id) as db:
                for membership_id, _ in owners:
                    await push(db, recipient=membership_id, type_=f"BILLING_{kind}", title=title, body=body,
                               link=_link(kind),
                               dedupe_key=f"billing:{kind}:{period_end.isoformat()}")
                await db.commit()
        except DatabaseUnavailable:
            log.warning("The in-app notice for showroom %s was skipped; the email still goes", tenant.id)
    for _, email in owners:
        await mail.send(mail.Mail(to=email, subject=title, text=f"{body}\n\nQuickQuotation"))
