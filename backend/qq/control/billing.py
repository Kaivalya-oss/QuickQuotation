"""Subscription lifecycle and payments (decisions approved 2026-11-30).

    PENDING (free trial for 14 days from opening, then read-only; see entitlements.standing_of)
    PENDING --payment--> ACTIVE --period ends unpaid--> PAST_DUE --3 days--> GRACE --7 days--> CANCELLED
    any state --payment--> ACTIVE (immediately; the new paid month starts on the payment date)
    ACTIVE with cancel_at_period_end --period ends--> CANCELLED (no overdue or grace stages)

PAST_DUE and GRACE keep full access. CANCELLED makes the showroom read-only (entitlements.standing_of): sign-in,
viewing, exports and reactivation still work. Billing periods are whole calendar months in IST, starting at
midnight IST on the payment date; paying while ACTIVE extends the current period instead.
"""
import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from qq.control.audit import audit
from qq.control.entitlements import never_paid
from qq.control.models import Plan, Subscription, SubscriptionEvent, SubscriptionPayment, Tenant
from qq.errors import AppError
from qq.security import now

OVERDUE_DAYS = 3
GRACE_DAYS = 7
# Months sold together, and the discount (%) for paying for them all at once (decided 2026-12-25).
TERMS = {1: 0, 3: 5, 6: 15, 12: 25}
IST = timedelta(hours=5, minutes=30)


def ist_date(at: datetime) -> date:
    return (at + IST).date()


def ist_midnight(d: date) -> datetime:
    return datetime.combine(d, time.min, tzinfo=timezone.utc) - IST


def add_months(start: datetime, months: int) -> datetime:
    """The same IST calendar day `months` later (clamped to the month's last day), at IST midnight."""
    d = ist_date(start)
    y, m = divmod(d.month - 1 + months, 12)
    y, m = d.year + y, m + 1
    last = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)).day
    return ist_midnight(date(y, m, min(d.day, last)))


def term_price(monthly: Decimal, months: int) -> Decimal:
    """What `months` cost when paid together. Lengths that aren't in TERMS get no discount."""
    return (monthly * months * (100 - TERMS.get(months, 0)) / 100).quantize(Decimal("0.01"), ROUND_HALF_UP)


def terms_of(monthly: Decimal) -> list[dict]:
    """The lengths on offer at this monthly price, for the pages that sell or record them."""
    return [{"months": n, "discount_percent": percent, "amount": f"{term_price(monthly, n):.2f}",
             "saving": f"{monthly * n - term_price(monthly, n):.2f}"} for n, percent in TERMS.items()]


def grace_starts(sub: Subscription) -> datetime:
    return sub.current_period_end + timedelta(days=OVERDUE_DAYS)


def read_only_from(sub: Subscription) -> datetime:
    return sub.current_period_end + timedelta(days=OVERDUE_DAYS + GRACE_DAYS)


def _event(session: AsyncSession, sub: Subscription, kind: str, old, new, actor: str, reason: str | None = None):
    session.add(SubscriptionEvent(tenant_id=sub.tenant_id, kind=kind, old_value=old, new_value=new, actor=actor,
                                  reason=reason))


def advance(session: AsyncSession, sub: Subscription, at: datetime) -> list[str]:
    """Moves a subscription through every stage that is due at `at` (catching up after downtime).
    Returns the statuses entered, in order. Call with the row locked."""
    entered = []
    while sub.current_period_end is not None:
        old = sub.status
        if old == "ACTIVE" and at >= sub.current_period_end:
            if sub.cancel_at_period_end:
                sub.status, sub.cancelled_at = "CANCELLED", sub.current_period_end
            else:
                sub.status = "PAST_DUE"
        elif old == "PAST_DUE" and at >= grace_starts(sub):
            sub.status, sub.grace_until = "GRACE", read_only_from(sub)
        elif old == "GRACE" and at >= (sub.grace_until or read_only_from(sub)):
            sub.status, sub.cancelled_at = "CANCELLED", sub.grace_until or read_only_from(sub)
        else:
            break
        _event(session, sub, "STATUS_CHANGED", old, sub.status, "system")
        audit(session, actor_type="SYSTEM", action="SUBSCRIPTION_STATUS_CHANGED", tenant_id=sub.tenant_id,
              target_type="subscription", target_id=sub.tenant_id, summary=f"{old} -> {sub.status}")
        entered.append(sub.status)
    return entered


def record_payment(session: AsyncSession, tenant: Tenant, sub: Subscription, plan: Plan, *, amount: Decimal,
                   months: int, method: str, reference: str, paid_at: datetime, override_reason: str | None,
                   admin_id: uuid.UUID | None) -> tuple[SubscriptionPayment, str]:
    """Records a payment and starts or extends the paid period. Returns (payment, previous status).
    Call with the subscription row locked. Without an admin_id it was paid online, at the price of the day it was
    ordered, so the amount isn't compared with today's price."""
    actor = f"admin:{admin_id}" if admin_id else "online"
    expected = term_price(plan.price, months)
    if admin_id and amount != expected and not (override_reason and override_reason.strip()):
        raise AppError("AMOUNT_MISMATCH", f"{plan.name} for {months} month(s) is Rs {expected}. Give a reason to "
                                          "record a different amount.", 422,
                       {"expected": str(expected), "amount": str(amount)})
    previous = sub.status
    extending = previous == "ACTIVE" and sub.current_period_end is not None and sub.current_period_end > paid_at
    start = sub.current_period_end if extending else ist_midnight(ist_date(paid_at))
    end = add_months(start, months)
    payment = SubscriptionPayment(tenant_id=tenant.id, plan_code=plan.code, amount=amount, months=months,
                                  method=method, reference=reference.strip(), paid_at=paid_at, period_start=start,
                                  period_end=end, price_override_reason=override_reason, recorded_by=admin_id)
    session.add(payment)
    if not extending:
        sub.current_period_start = start
    sub.current_period_end = end
    sub.status, sub.grace_until, sub.cancelled_at, sub.cancel_at_period_end = "ACTIVE", None, None, False
    if previous != "ACTIVE":
        _event(session, sub, "STATUS_CHANGED", previous, "ACTIVE", actor, f"Payment {reference}")
    _event(session, sub, "PAYMENT_RECORDED", None, f"{amount} x{months}", actor, reference)
    return payment, previous


def billing_view(sub: Subscription | None, at: datetime, tenant: Tenant | None = None) -> dict | None:
    """What the Owner and the Platform Admin see about where the subscription stands."""
    trial_ends = tenant.trial_ends_at if tenant is not None and never_paid(sub) else None
    if sub is None and trial_ends is None:
        return None
    if trial_ends is not None:
        return {"status": "PENDING", "current_period_start": None, "due_date": None, "cancel_at_period_end": False,
                "grace_until": None, "cancelled_at": None, "read_only": at >= trial_ends, "days_until_due": None,
                "days_overdue": None, "read_only_from": None, "trial_ends_at": trial_ends,
                "trial_days_left": max(0, (ist_date(trial_ends) - ist_date(at)).days) if at < trial_ends else None}
    due = sub.current_period_end
    view = {"status": sub.status, "current_period_start": sub.current_period_start, "due_date": due,
            "cancel_at_period_end": sub.cancel_at_period_end, "grace_until": sub.grace_until,
            "cancelled_at": sub.cancelled_at, "read_only": sub.status == "CANCELLED",
            "days_until_due": None, "days_overdue": None, "read_only_from": None,
            "trial_ends_at": None, "trial_days_left": None}
    if due is not None:
        days = (ist_date(due) - ist_date(at)).days
        if days >= 0 and sub.status == "ACTIVE":
            view["days_until_due"] = days
        if sub.status in ("PAST_DUE", "GRACE"):
            view["days_overdue"] = (ist_date(at) - ist_date(due)).days
            view["read_only_from"] = read_only_from(sub)
    return view


def payment_dict(p: SubscriptionPayment) -> dict:
    return {"id": str(p.id), "plan_code": p.plan_code, "amount": f"{p.amount:.2f}", "currency": p.currency,
            "months": p.months, "method": p.method, "reference": p.reference, "paid_at": p.paid_at,
            "period_start": p.period_start, "period_end": p.period_end,
            "price_override_reason": p.price_override_reason, "recorded_at": p.created_at}


def as_of(at: datetime | None) -> datetime:
    return at or now()
