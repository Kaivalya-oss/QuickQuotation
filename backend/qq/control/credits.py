"""Message credits: one credit sends one message, by WhatsApp or email, once the month's allowance is used up.

Credits never expire. Bought or given credits are entries that are never changed (credit_entries). Which messages used
one is recorded on the message in the showroom's own database, so a message that fails gives its credit back without
anything to undo. tenant_credit_usage is a copy of that count for the Platform Admin, and its row is what serialises
two sends going for the last credit. Automatic customer reminders
use the allowance only, never credits.
"""
import uuid
from calendar import monthrange
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from qq.control.models import BillingSettings, CreditEntry, TenantCreditUsage

IST = timedelta(hours=5, minutes=30)
FORECAST_FROM_DAY = 4  # before this a month's pace says little


async def credit_price(session: AsyncSession) -> Decimal | None:
    """Rupees for one credit, or None while the Platform Admin hasn't put credits on sale."""
    return (await session.execute(select(BillingSettings.credit_price))).scalar_one_or_none()


async def bought(control: AsyncSession, tenant_id: uuid.UUID) -> int:
    return (await control.execute(select(func.coalesce(func.sum(CreditEntry.credits), 0)).where(
        CreditEntry.tenant_id == tenant_id))).scalar_one()


async def lock_credits(control: AsyncSession, tenant_id: uuid.UUID) -> TenantCreditUsage:
    """Always after the month's usage row, never before it, so two sends can't wait for each other."""
    await control.execute(insert(TenantCreditUsage).values(tenant_id=tenant_id).on_conflict_do_nothing())
    return (await control.execute(select(TenantCreditUsage).where(TenantCreditUsage.tenant_id == tenant_id)
                                  .with_for_update())).scalar_one()


def forecast(used: int, at: datetime) -> int | None:
    """Messages by month end at the pace so far, or None while it is too early to say."""
    local = at + IST
    if local.day < FORECAST_FROM_DAY:
        return None
    days = monthrange(local.year, local.month)[1]
    gone = local.day - 1 + (local.hour * 60 + local.minute) / 1440
    return round(used * days / gone)
