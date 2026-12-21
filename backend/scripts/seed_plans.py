"""Creates or updates the three standard plans. Safe to run again.

    python -m scripts.seed_plans

Prices are confirmed. Staff limits and monthly message allowances are PROPOSED values (docs/ARCHITECTURE.md
ADR-07, ADR-08) and can be changed later from the admin console without code changes.
"""
import asyncio
from decimal import Decimal

from sqlalchemy import select

from qq.control.db import control_sessionmaker
from qq.control.entitlements import validate_grants
from qq.control.models import Plan, PlanEntitlement

BASIC = {
    "comm.whatsapp": True, "comm.email": True,
    "team.max_staff": 5,                      # proposed
    "comm.whatsapp_monthly_messages": 100,    # proposed
    "comm.email_monthly_messages": 500,       # proposed
}
INTERMEDIATE = {
    **BASIC,
    "pdf.advanced_branding": True, "reminders.configurable": True, "reminders.customer": True,
    "leads.inactivity_detection": True, "reports.unattended_leads": True,
    "team.max_staff": 10, "comm.whatsapp_monthly_messages": 300, "comm.email_monthly_messages": 1500,
}
ADVANCED = {
    **INTERMEDIATE,
    "pdf.custom_template": True, "leads.auto_escalation": True, "analytics.performance_comparison": True,
    "analytics.conversion_funnel": True, "analytics.response_time": True,
    "analytics.followup_effectiveness": True, "analytics.booking_forecast": True, "analytics.demand_stock": True,
    "analytics.discount_results": True, "analytics.stock_ageing": True, "support.priority": True,
    "team.max_staff": 20, "comm.whatsapp_monthly_messages": 750, "comm.email_monthly_messages": 4000,
}
PLANS = [
    ("BASIC", "Basic", Decimal("1500.00"), BASIC),
    ("INTERMEDIATE", "Intermediate", Decimal("1850.00"), INTERMEDIATE),
    ("ADVANCED", "Advanced", Decimal("2000.00"), ADVANCED),
]


async def seed() -> None:
    async with control_sessionmaker()() as session:
        for code, name, price, grants in PLANS:
            grants = validate_grants(grants)
            plan = (await session.execute(select(Plan).where(Plan.code == code))).scalar_one_or_none()
            if plan is None:
                plan = Plan(code=code, name=name, price=price)
                session.add(plan)
                await session.flush()
            plan.name, plan.price, plan.is_active = name, price, True
            existing = {r.feature_key: r for r in (await session.execute(
                select(PlanEntitlement).where(PlanEntitlement.plan_code == code))).scalars()}
            for key, row in existing.items():
                if key not in grants:
                    await session.delete(row)
            for key, value in grants.items():
                if key in existing:
                    existing[key].value = value
                else:
                    session.add(PlanEntitlement(plan_code=code, feature_key=key, value=value))
        await session.commit()
    print("Plans seeded: " + ", ".join(f"{c} Rs {p}" for c, _, p, _ in PLANS))


if __name__ == "__main__":
    asyncio.run(seed())
