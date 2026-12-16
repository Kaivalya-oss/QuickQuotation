"""Local development only: fills the demo showrooms with three months of made-up leads and follow-ups, so Insights has
something to show. Adds two demo salespeople where a showroom has fewer than two. Safe to run again (it adds nothing twice).

    python -m scripts.dev_sample_leads
"""
import asyncio
import random
import secrets
from datetime import timedelta

from sqlalchemy import select

from qq.control.db import control_sessionmaker
from qq.control.models import Tenant, TenantMembership, UserAccount
from qq.security import hash_password, now
from qq.settings import get_settings
from qq.showroom.tenant_db import session_for
from qq.showroom_db.models import StaffProfile  # first: it registers every table module
from qq.showroom_db.catalogue import Customer
from qq.showroom_db.crm import CrmActivity, FollowUp, Lead

PREFIX = "+9190000"
FIRST = ("Aarav", "Diya", "Kabir", "Ananya", "Rohan", "Isha", "Vivaan", "Sara", "Arjun", "Pooja", "Karan", "Nisha")
LAST = ("Patel", "Shah", "Verma", "Reddy", "Nair", "Joshi", "Khan", "Das", "Mehta", "Singh")
SOURCES = ("Walk-in", "Phone", "Website", "Referral")
STAGES = ("NEW", "CONTACTED", "TEST_RIDE", "BOOKED")
# Chance of moving on from each stage, and of being lost there otherwise, for a stronger and a weaker salesperson.
CHANCE = ((0.92, 0.78, 0.62), (0.75, 0.6, 0.35))


async def staff(tenant: Tenant) -> list[tuple]:
    async with control_sessionmaker()() as s:
        for name, email in (("Vikram Sales", f"vikram@{tenant.slug}.example.com"),
                            ("Priya Sales", f"priya@{tenant.slug}.example.com")):
            people = (await s.execute(select(TenantMembership).where(
                TenantMembership.tenant_id == tenant.id, TenantMembership.role == "SALESPERSON",
                TenantMembership.status == "ACTIVE"))).scalars().all()
            if len(people) >= 2:
                break
            # A random password that is kept nowhere: nobody can sign in as these two.
            user = UserAccount(email=email, full_name=name,
                               password_hash=hash_password(secrets.token_urlsafe(24)))
            s.add(user)
            await s.flush()
            s.add(TenantMembership(tenant_id=tenant.id, user_id=user.id, email=email, role="SALESPERSON",
                                   status="ACTIVE", joined_at=now()))
            await s.commit()
        rows = await s.execute(select(TenantMembership.id, TenantMembership.user_id, UserAccount.full_name,
                                      TenantMembership.email)
                               .join(UserAccount, UserAccount.id == TenantMembership.user_id)
                               .where(TenantMembership.tenant_id == tenant.id, TenantMembership.role == "SALESPERSON",
                                      TenantMembership.status == "ACTIVE").order_by(TenantMembership.created_at))
        return list(rows.tuples().all())


async def fill(tenant: Tenant, count: int) -> int:
    rng = random.Random(tenant.slug)
    people = await staff(tenant)
    async with await session_for(tenant.id) as db:
        if (await db.execute(select(Customer.id).where(Customer.phone.like(f"{PREFIX}%")).limit(1))).first():
            return 0
        for mid, user_id, name, email in people:
            if await db.get(StaffProfile, mid) is None:
                db.add(StaffProfile(membership_id=mid, user_id=user_id, display_name=name, email=email,
                                    role="SALESPERSON"))
        for i in range(count):
            who = rng.randrange(2)
            mid = people[who][0]
            at = now() - timedelta(days=rng.uniform(0.5, 150))
            customer = Customer(name=f"{rng.choice(FIRST)} {rng.choice(LAST)}", phone=f"{PREFIX}{i:05d}",
                                created_by_membership_id=mid, created_at=at)
            db.add(customer)
            await db.flush()
            lead = Lead(customer_id=customer.id, created_by_membership_id=mid, source=rng.choice(SOURCES), status="NEW",
                        assigned_to_membership_id=None if i % 17 == 0 else mid, created_at=at)
            db.add(lead)
            await db.flush()
            db.add(CrmActivity(lead_id=lead.id, subject_type="LEAD", subject_id=lead.id, action="LEAD_CREATED",
                               actor_membership_id=mid, created_at=at))
            for step in range(3):
                forward = rng.random() < CHANCE[who][step]
                # A recent lead may simply not have got further yet; an old one that stopped is mostly lost.
                if not forward and (now() - at < timedelta(days=12) or rng.random() < 0.12):
                    break
                new = STAGES[step + 1] if forward else "LOST"
                at = min(at + timedelta(days=rng.uniform(0.2, 4)), now() - timedelta(minutes=5))
                db.add(CrmActivity(lead_id=lead.id, subject_type="LEAD", subject_id=lead.id, created_at=at,
                                   action="LEAD_STATUS_CHANGED", actor_membership_id=mid,
                                   details={"from": lead.status, "to": new, "reason": None if forward else "Sample"}))
                lead.status = new
                lead.version += 1
                if new in ("BOOKED", "LOST"):
                    lead.closed_at, lead.lost_reason = at, "Sample" if new == "LOST" else None
                    break
            lead.last_activity_at = at
        await db.commit()
    return count


async def fill_follow_ups(tenant: Tenant) -> int:
    """One past follow-up for most sample leads: the stronger salesperson does them on time more often."""
    rng, added = random.Random(tenant.slug), 0
    async with await session_for(tenant.id) as db:
        sample = select(Lead).join(Customer, Customer.id == Lead.customer_id).where(
            Customer.phone.like(f"{PREFIX}%"), Lead.created_at < now() - timedelta(days=3))
        if (await db.execute(select(FollowUp.id).where(FollowUp.lead_id.in_(
                sample.with_only_columns(Lead.id)), FollowUp.outcome == "Sample").limit(1))).first():
            return 0
        strong = None
        for lead in (await db.execute(sample.order_by(Customer.phone))).scalars().all():
            mid = lead.assigned_to_membership_id
            strong = strong or mid
            if mid is None or rng.random() < 0.2:
                continue
            due = min(lead.created_at + timedelta(days=rng.uniform(0.1, 2)), now() - timedelta(days=2))
            done = None if rng.random() > (0.95 if mid == strong else 0.75) else \
                due + timedelta(minutes=rng.uniform(5, 90) if rng.random() < (0.85 if mid == strong else 0.5) else 1700)
            f = FollowUp(lead_id=lead.id, assigned_to_membership_id=mid, created_by_membership_id=mid, scheduled_at=due,
                         type=rng.choice(("CALL", "CALL", "CALL", "VISIT", "WHATSAPP")), created_at=lead.created_at,
                         status="COMPLETED" if done else "MISSED", completed_at=done,
                         outcome="Sample" if done else None, closed_reason=None if done else "Sample")
            db.add(f)
            await db.flush()
            db.add(CrmActivity(lead_id=lead.id, subject_type="FOLLOW_UP", subject_id=f.id, actor_membership_id=mid,
                               action="FOLLOW_UP_COMPLETED" if done else "FOLLOW_UP_MISSED", created_at=done or due))
            added += 1
        await db.commit()
    return added


async def main() -> None:
    if get_settings().is_production:
        raise SystemExit("dev_sample_leads is for local development only")
    async with control_sessionmaker()() as s:
        tenants = (await s.execute(select(Tenant).where(Tenant.status == "ACTIVE").order_by(Tenant.name))).scalars().all()
    for tenant in tenants:
        print(f"{tenant.name}: {await fill(tenant, 80)} sample leads, "
              f"{await fill_follow_ups(tenant)} follow-ups added")


if __name__ == "__main__":
    asyncio.run(main())
