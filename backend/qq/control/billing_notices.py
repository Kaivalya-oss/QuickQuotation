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

log = logging.getLogger("qq.billing")
IST = timedelta(hours=5, minutes=30)


def _day(at: datetime | None) -> str:
    return (at + IST).strftime("%d %b %Y") if at else "-"


def texts(kind: str, tenant: Tenant, due: datetime | None, extra: dict) -> tuple[str, str]:
    name = tenant.name
    return {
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
    inserted = (await control.execute(insert(SubscriptionNotice).values(
        tenant_id=tenant.id, kind=kind, period_end=period_end).on_conflict_do_nothing(
        constraint="uq_subscription_notices").returning(SubscriptionNotice.id))).first()
    if inserted is None:
        return False
    title, body = texts(kind, tenant, period_end, extra or {})
    owners = await _owners(control, tenant.id)
    db_row = await control.get(TenantDatabase, tenant.id)
    if db_row is not None and db_row.state == "READY" and owners:
        from qq.showroom.notifications import push
        from qq.showroom.tenant_db import session_for

        async with await session_for(tenant.id) as db:
            for membership_id, _ in owners:
                await push(db, recipient=membership_id, type_=f"BILLING_{kind}", title=title, body=body,
                           link="/settings/subscription", dedupe_key=f"billing:{kind}:{period_end.isoformat()}")
            await db.commit()
    for _, email in owners:
        await mail.send(mail.Mail(to=email, subject=title, text=f"{body}\n\nQuickQuotation"))
    return True
