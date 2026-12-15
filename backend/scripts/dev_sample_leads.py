"""Local development only: fills the demo showrooms with three months of made-up leads, so Insights has something to
show. Adds two demo salespeople where a showroom has fewer than two. Safe to run again (it adds nothing twice).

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
from qq.showroom_db.crm import CrmActivity, Lead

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


async def main() -> None:
    if get_settings().is_production:
        raise SystemExit("dev_sample_leads is for local development only")
    async with control_sessionmaker()() as s:
        tenants = (await s.execute(select(Tenant).where(Tenant.status == "ACTIVE").order_by(Tenant.name))).scalars().all()
    for tenant in tenants:
        print(f"{tenant.name}: {await fill(tenant, 80)} sample leads added")


if __name__ == "__main__":
    asyncio.run(main())
