"""Checks open online orders with the payment provider and applies the paid ones (control/orders.py).

The app moves an order to the front when someone comes back from the payment page, so a payment shows up within
seconds. If they close the browser instead, it is still found here: often at first, then less, for five days (a bank
can take that long to confirm). Each order is handled in its own transaction with its row locked, so a payment is
applied once even with two copies of the job running.
"""
import logging
from datetime import datetime, timedelta

from sqlalchemy import select

from qq.control.db import control_sessionmaker
from qq.control.models import OnlineOrder
from qq.control.orders import apply
from qq.payments import ProviderError, provider
from qq.security import now

log = logging.getLogger("qq.jobs.payments")
GIVE_UP = timedelta(days=5)


def next_check(created: datetime, at: datetime) -> datetime:
    age = at - created
    wait = timedelta(seconds=20) if age < timedelta(minutes=20) else (
        timedelta(minutes=5) if age < timedelta(hours=3) else timedelta(hours=2))
    return at + wait


async def run_once(at: datetime | None = None) -> int:
    """Returns how many payments were applied or handed to the Platform Admin."""
    at, p, settled = at or now(), provider(), 0
    if p is None:
        return 0
    async with control_sessionmaker()() as session:
        ids = (await session.execute(select(OnlineOrder.id).where(
            OnlineOrder.status == "CREATED", OnlineOrder.provider == p.name, OnlineOrder.next_check_at <= at)
            .order_by(OnlineOrder.next_check_at).limit(50))).scalars().all()
    for order_id in ids:
        async with control_sessionmaker()() as session:
            try:
                order = (await session.execute(select(OnlineOrder).where(
                    OnlineOrder.id == order_id, OnlineOrder.status == "CREATED")
                    .with_for_update(skip_locked=True))).scalar_one_or_none()
                if order is None:
                    continue
                paid = await p.paid(order.provider_order_id, order.amount, order.currency, order.provider_payment_id)
                if paid:
                    await apply(session, order, paid.payment_id, at)
                    settled += 1
                elif at - order.created_at >= GIVE_UP:
                    order.status = "EXPIRED"
                else:
                    order.next_check_at = next_check(order.created_at, at)
                await session.commit()
            except Exception as exc:
                await session.rollback()
                if isinstance(exc, ProviderError):
                    log.warning("Order %s couldn't be checked: %s", order_id, exc)
                else:
                    log.exception("Order %s failed", order_id)
                # Later, so one bad order can't hold up the rest.
                order = await session.get(OnlineOrder, order_id, with_for_update=True)
                if order.status == "CREATED":
                    order.next_check_at = at + timedelta(minutes=1)
                await session.commit()
    return settled
