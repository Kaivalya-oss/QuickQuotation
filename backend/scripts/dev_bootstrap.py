"""Local development only: prepares the dev control database and a demo showroom. Safe to run again.

    python -m scripts.dev_bootstrap

Creates (once): the three plans, the Platform Admin, and "Demo Motors" with an Owner, a Head of Sales and a
Salesperson, a paid Basic subscription and a small catalogue. Generated passwords are written to
backend/.dev-credentials.json (gitignored) and never printed.
"""
import asyncio
import json
import os
import secrets
import subprocess
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select

from qq.admin.bootstrap import create_platform_admin
from qq.control.billing import record_payment
from qq.control.db import control_sessionmaker
from qq.control.models import (Plan, PlatformAdmin, Subscription, Tenant, TenantDatabase, TenantMembership,
                               UserAccount)
from qq.control.team import lock_tenant, refresh_activation
from qq.provisioning.worker import names_for, provision
from qq.secrets_store import owner_secret_store, secret_store
from qq.security import hash_password, now
from qq.settings import BACKEND_DIR, get_settings
from qq.showroom.tenant_db import session_for
from scripts.seed_plans import seed

CREDENTIALS = BACKEND_DIR / ".dev-credentials.json"
SLUG = "demo-motors"
PEOPLE = [("OWNER", "demo-owner@example.com", "Asha Owner"), ("HEAD_OF_SALES", "demo-head@example.com", "Vikram Head"),
          ("SALESPERSON", "demo-sales@example.com", "Neha Sales")]


def _password() -> str:
    return secrets.token_urlsafe(12)


def _load() -> dict:
    return json.loads(CREDENTIALS.read_text()) if CREDENTIALS.exists() else {}


def _save(creds: dict) -> None:
    CREDENTIALS.write_text(json.dumps(creds, indent=2))
    try:
        os.chmod(CREDENTIALS, 0o600)
    except OSError:
        pass


async def _catalogue(tenant_id, owner_membership_id) -> None:
    from qq.showroom_db.catalogue import Accessory, Brand, Customer, Offer, OfferVariant, Variant, VariantAccessory, \
        VehicleModel

    async with await session_for(tenant_id) as db:
        if (await db.execute(select(Brand.id))).first():
            return
        brand = Brand(name="Velo")
        db.add(brand)
        await db.flush()
        model = VehicleModel(brand_id=brand.id, name="Sprint 125", category="Scooter")
        db.add(model)
        await db.flush()
        variants = [Variant(model_id=model.id, name=n, ex_showroom_price=Decimal(p), insurance_price=Decimal("6000"),
                            rto_price=Decimal("7000")) for n, p in (("Standard", "80000"), ("Deluxe", "90000"))]
        db.add_all(variants)
        await db.flush()
        guard = Accessory(name="Crash guard", price=Decimal("1200"))
        db.add(guard)
        await db.flush()
        db.add_all([VariantAccessory(variant_id=v.id, accessory_id=guard.id) for v in variants])
        offer = Offer(title="Festive 5%", type="PERCENTAGE", value=Decimal("5"), valid_from=date.today(),
                      valid_to=date.today() + timedelta(days=60))
        db.add(offer)
        await db.flush()
        db.add(OfferVariant(offer_id=offer.id, variant_id=variants[0].id))
        db.add_all([Customer(name=n, phone=p, email=e, whatsapp_consent=True, consent_at=now(),
                             consent_source="DEV_SEED", created_by_membership_id=owner_membership_id)
                    for n, p, e in (("Ravi Kumar", "+919876543210", "ravi@example.com"),
                                    ("Meena Iyer", "+919812345678", None))])
        await db.commit()


async def main() -> None:
    if get_settings().is_production:
        raise SystemExit("dev_bootstrap is for local development only")
    subprocess.run([sys.executable, "-m", "alembic", "-c", "alembic_control.ini", "upgrade", "head"], check=True)
    await seed()
    creds = _load()
    async with control_sessionmaker()() as s:
        admin = (await s.execute(select(PlatformAdmin))).scalar_one_or_none()
        if admin is None:
            creds["platform_admin"] = {"email": "admin@example.com", "password": _password(),
                                       "note": "First sign-in sets up two-step verification (authenticator app)."}
            admin = await create_platform_admin(s, creds["platform_admin"]["email"], creds["platform_admin"]["password"])
            _save(creds)
        tenant = (await s.execute(select(Tenant).where(Tenant.slug == SLUG))).scalar_one_or_none()
        if tenant is None:
            tenant = Tenant(name="Demo Motors", slug=SLUG, status="PROVISIONING")
            s.add(tenant)
            await s.flush()
            s.add(TenantDatabase(tenant_id=tenant.id, cluster_ref=get_settings().cluster_ref,
                                 runtime_secret_ref=secret_store().new_ref(),
                                 owner_secret_ref=owner_secret_store().new_ref(),
                                 **names_for(tenant.id)))
            s.add(Subscription(tenant_id=tenant.id, plan_code="BASIC", status="PENDING"))
            await s.commit()
        tenant_id = tenant.id
    if await provision(tenant_id) != "READY":
        raise SystemExit("Provisioning the demo showroom failed; see the worker log")

    async with control_sessionmaker()() as s:
        owner_mid = None
        for role, email, name in PEOPLE:
            user = (await s.execute(select(UserAccount).where(UserAccount.email == email))).scalar_one_or_none()
            if user is None:
                password = _password()
                user = UserAccount(email=email, full_name=name, password_hash=hash_password(password))
                s.add(user)
                await s.flush()
                creds.setdefault("showroom_users", {})[role] = {"email": email, "password": password}
            m = (await s.execute(select(TenantMembership).where(TenantMembership.tenant_id == tenant_id,
                                                                TenantMembership.email == email))).scalar_one_or_none()
            if m is None:
                m = TenantMembership(tenant_id=tenant_id, user_id=user.id, email=email, role=role, status="ACTIVE",
                                     joined_at=now())
                s.add(m)
                await s.flush()
            if role == "OWNER":
                owner_mid = m.id
        tenant = await lock_tenant(s, tenant_id)
        await refresh_activation(s, tenant)
        sub = (await s.execute(select(Subscription).where(Subscription.tenant_id == tenant_id)
                               .with_for_update())).scalar_one()
        if sub.status == "PENDING":
            admin = (await s.execute(select(PlatformAdmin))).scalar_one()
            plan = (await s.execute(select(Plan).where(Plan.code == sub.plan_code))).scalar_one()
            record_payment(s, tenant, sub, plan, amount=plan.price, months=1, method="OTHER",
                           reference="DEV-SEED-PAYMENT", paid_at=now(), override_reason=None, admin_id=admin.id)
        await s.commit()
        _save(creds)
    await _catalogue(tenant_id, owner_mid)
    print("Demo showroom ready. Sign-in details: backend/.dev-credentials.json")


if __name__ == "__main__":
    asyncio.run(main())
