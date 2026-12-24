"""Plan entitlements: which features and limits a showroom has, resolved centrally and denied by default.

Kinds:
    CORE        always available to an open showroom (part of every plan)
    RESTRICTED  available only when the showroom's plan grants it (default: denied)
    LIMIT       a number; the plan's value when the subscription is in good standing, otherwise the base

Code checks keys, never plan names. A plan can make a feature available to the showroom; the caller's role
still decides who may use it.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum

from sqlalchemy import String, cast, select
from sqlalchemy.ext.asyncio import AsyncSession

from qq.control.models import Plan, PlanEntitlement, Subscription, Tenant
from qq.errors import AppError, forbidden
from qq.security import now


class Kind(str, Enum):
    CORE = "CORE"
    RESTRICTED = "RESTRICTED"
    LIMIT = "LIMIT"


@dataclass(frozen=True)
class Feature:
    key: str
    kind: Kind
    label: str
    base: int | bool = False
    maximum: int = 1_000_000
    available: bool = True  # False: promised in a plan but not built yet; customers see "coming soon"


CATALOGUE: dict[str, Feature] = {f.key: f for f in (
    # Basic plan content: CORE, so every open showroom has it.
    Feature("quotations.core", Kind.CORE, "Quotations with price breakdown and discounts", True),
    Feature("quotations.comparison", Kind.CORE, "Two-vehicle comparison", True),
    Feature("quotations.print", Kind.CORE, "Printing and PDF download", True),
    Feature("quotations.history", Kind.CORE, "Quotation history", True),
    Feature("pdf.standard_templates", Kind.CORE, "Standard PDF templates and basic branding", True),
    Feature("reminders.in_app", Kind.CORE, "In-app follow-up reminders", True),
    Feature("reports.salesperson_activity", Kind.CORE, "Salesperson activity reports", True),
    # Sharing: granted per plan, with monthly allowances.
    Feature("comm.whatsapp", Kind.RESTRICTED, "Send quotations by WhatsApp"),
    Feature("comm.email", Kind.RESTRICTED, "Send quotations by email"),
    # Intermediate and Advanced content.
    Feature("pdf.advanced_branding", Kind.RESTRICTED, "PDFs with your footer text, signature, banner, social links and payment QR"),
    Feature("pdf.custom_template", Kind.RESTRICTED, "Custom PDF template", available=False),
    Feature("reminders.configurable", Kind.RESTRICTED, "Configurable reminder intervals", available=False),
    Feature("reminders.customer", Kind.RESTRICTED, "Automatic email reminders to customers"),
    Feature("leads.inactivity_detection", Kind.RESTRICTED, "Leads gone quiet, with daily alerts"),
    Feature("reports.unattended_leads", Kind.RESTRICTED, "Unattended leads by salesperson"),
    Feature("leads.auto_escalation", Kind.RESTRICTED, "Ignored leads reported to the Head of Sales, then the Owner"),
    Feature("analytics.performance_comparison", Kind.RESTRICTED, "Team performance comparison"),
    Feature("analytics.conversion_funnel", Kind.RESTRICTED, "Conversion funnel analytics"),
    Feature("analytics.response_time", Kind.RESTRICTED, "Response-time tracking"),
    Feature("analytics.followup_effectiveness", Kind.RESTRICTED, "Follow-up effectiveness reports"),
    Feature("analytics.booking_forecast", Kind.RESTRICTED, "Expected bookings this month"),
    Feature("analytics.demand_stock", Kind.RESTRICTED, "Demand compared with stock"),
    Feature("analytics.discount_results", Kind.RESTRICTED, "Discounts compared with results"),
    Feature("analytics.stock_ageing", Kind.RESTRICTED, "Ageing stock"),
    Feature("support.priority", Kind.RESTRICTED, "Priority support"),
    # Limits.
    Feature("team.max_staff", Kind.LIMIT, "Staff (Heads of Sales and Salespersons)", 5, 10_000),
    Feature("comm.whatsapp_monthly_messages", Kind.LIMIT, "WhatsApp messages per month", 0),
    Feature("comm.email_monthly_messages", Kind.LIMIT, "Quotation emails per month", 0),
)}

# Subscription states in which the plan's grants apply. Otherwise the showroom gets CORE features and base limits.
GOOD_STANDING = ("ACTIVE", "PAST_DUE", "GRACE")

# Free trial (approved 2026-12-15): a new showroom gets the Advanced plan's features with the Basic plan's limits
# (staff, messages), whichever plan it is down for, for 14 days from opening. If nothing has been paid by then it is read-only until the first payment.
TRIAL_DAYS = 14
TRIAL_PLAN = "ADVANCED"
TRIAL_LIMITS_PLAN = "BASIC"


def trial_end(opened_at: datetime) -> datetime:
    return opened_at + timedelta(days=TRIAL_DAYS)


def never_paid(sub: Subscription | None) -> bool:
    return sub is None or sub.status == "PENDING"


@dataclass
class Entitlements:
    plan_code: str | None
    standing: str  # TRIAL, ACTIVE, GRACE, READ_ONLY, SUSPENDED, NONE (not open yet)
    features: dict[str, bool] = field(default_factory=dict)
    limits: dict[str, int] = field(default_factory=dict)
    trial_ends_at: datetime | None = None  # only while the trial is what counts (nothing paid yet)

    def allows(self, key: str) -> bool:
        return self.features.get(key, False)

    def limit(self, key: str) -> int:
        return self.limits[key]

    def as_dict(self) -> dict:
        return {"plan_code": self.plan_code, "standing": self.standing, "features": self.features,
                "limits": self.limits, "trial_ends_at": self.trial_ends_at}

    def read_only_error(self, hint: str = "") -> AppError:
        ended = "free trial" if self.trial_ends_at else "subscription"
        return forbidden(f"This showroom is read-only because its {ended} has ended.{hint}", "SHOWROOM_READ_ONLY")


def standing_of(tenant: Tenant, sub: Subscription | None, at: datetime | None = None) -> str:
    if tenant.status in ("SUSPENDED", "CLOSED"):
        return "SUSPENDED"
    if never_paid(sub):
        if tenant.trial_ends_at is None:
            return "NONE"
        return "TRIAL" if (at or now()) < tenant.trial_ends_at else "READ_ONLY"
    if sub.status == "CANCELLED":
        return "READ_ONLY"
    return "GRACE" if sub.status in ("PAST_DUE", "GRACE") else "ACTIVE"


def compute(tenant: Tenant, sub: Subscription | None, grants: dict[str, object]) -> Entitlements:
    standing = standing_of(tenant, sub)
    plan_applies = standing in ("TRIAL", "ACTIVE", "GRACE")
    result = Entitlements(plan_code=sub.plan_code if sub else None, standing=standing,
                          trial_ends_at=tenant.trial_ends_at if never_paid(sub) else None)
    for key, feature in CATALOGUE.items():
        granted = grants.get(key) if plan_applies else None
        if feature.kind == Kind.LIMIT:
            result.limits[key] = int(granted) if isinstance(granted, (int, float)) and not isinstance(granted, bool) \
                else int(feature.base)
        elif feature.kind == Kind.CORE:
            result.features[key] = True
        else:
            result.features[key] = granted is True
    return result


async def resolve(session: AsyncSession, tenant: Tenant) -> Entitlements:
    sub = (await session.execute(select(Subscription).where(Subscription.tenant_id == tenant.id))).scalar_one_or_none()
    if never_paid(sub):
        limits = {k for k, f in CATALOGUE.items() if f.kind == Kind.LIMIT}
        grants = {k: v for k, v in (await _grants(session, TRIAL_PLAN)).items() if k not in limits}
        grants |= {k: v for k, v in (await _grants(session, TRIAL_LIMITS_PLAN)).items() if k in limits}
    else:
        grants = await _grants(session, sub.plan_code)
    return compute(tenant, sub, grants)


async def _grants(session: AsyncSession, plan_code: str) -> dict[str, object]:
    rows = await session.execute(select(PlanEntitlement.feature_key, PlanEntitlement.value)
                                 .where(PlanEntitlement.plan_code == plan_code))
    return dict(rows.tuples().all())


async def cheapest_plan_with(session: AsyncSession, key: str) -> str | None:
    """The name of the lowest-priced plan on offer that includes a feature."""
    return (await session.execute(
        select(Plan.name).join(PlanEntitlement, PlanEntitlement.plan_code == Plan.code)
        .where(Plan.is_active, PlanEntitlement.feature_key == key, cast(PlanEntitlement.value, String) == "true")
        .order_by(Plan.price).limit(1))).scalar_one_or_none()


def validate_grants(features: dict[str, object]) -> dict[str, object]:
    """Checks a plan's grants against the catalogue. Unknown keys and wrong types are refused."""
    errors, clean = [], {}
    for key, value in features.items():
        feature = CATALOGUE.get(key)
        if feature is None:
            errors.append({"loc": ["body", "features", key], "msg": "Unknown feature", "type": "value_error"})
        elif feature.kind == Kind.CORE:
            errors.append({"loc": ["body", "features", key], "msg": "Included in every plan", "type": "value_error"})
        elif feature.kind == Kind.LIMIT:
            if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= feature.maximum:
                errors.append({"loc": ["body", "features", key],
                               "msg": f"Must be a whole number from 0 to {feature.maximum}", "type": "value_error"})
            else:
                clean[key] = value
        elif not isinstance(value, bool):
            errors.append({"loc": ["body", "features", key], "msg": "Must be true or false", "type": "value_error"})
        else:
            clean[key] = value
    if errors:
        raise AppError("VALIDATION_ERROR", "Some entitlements are invalid.", 422, errors)
    return clean


def require(entitlements: Entitlements, key: str) -> None:
    if not entitlements.allows(key):
        raise forbidden(f"{CATALOGUE[key].label} isn't included in your plan.", "PLAN_FEATURE_NOT_INCLUDED",
                        {"feature": key})
