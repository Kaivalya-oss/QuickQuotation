"""Shared helpers for leads, follow-ups and test rides: scope rules, activity history, concurrency checks."""
import uuid

from sqlalchemy import select

from qq.errors import AppError, not_found
from qq.security import now
from qq.showroom.deps import Ctx
from qq.showroom_db.catalogue import Customer
from qq.showroom_db.crm import CrmActivity, Lead


def activity(ctx: Ctx | None, *, subject_type: str, subject_id: uuid.UUID, action: str, lead_id: uuid.UUID | None,
             details: dict | None = None, db=None) -> None:
    """Appends a history row. ctx=None (with db given) records a system action, e.g. from a background job."""
    (db or ctx.db).add(CrmActivity(lead_id=lead_id, subject_type=subject_type, subject_id=subject_id, action=action,
                                   actor_membership_id=ctx.mid if ctx else None, details=details))


def leads_in_scope(ctx: Ctx, query):
    """Owners and Heads of Sales: every lead in the showroom. Salespersons: only leads assigned to them
    (approved 2026-11-30, per SECURITY.md §3; unassigned leads are for managers to hand out)."""
    if ctx.is_manager:
        return query
    return query.where(Lead.assigned_to_membership_id == ctx.mid)


async def get_lead(ctx: Ctx, lead_id: uuid.UUID, lock: bool = False) -> Lead:
    query = leads_in_scope(ctx, select(Lead).where(Lead.id == lead_id))
    if lock:
        query = query.with_for_update()
    lead = (await ctx.db.execute(query)).scalar_one_or_none()
    if lead is None:
        raise not_found("Lead")
    return lead


def may_work_on(ctx: Ctx, lead: Lead) -> None:
    """Changing a lead: managers any; a Salesperson only leads assigned to them."""
    if not ctx.is_manager and lead.assigned_to_membership_id != ctx.mid:
        raise AppError("FORBIDDEN", "You can only change leads assigned to you.", 403)


def check_version(current: int, if_match: str | None, what: str = "record") -> None:
    """Every change must say which version it is based on (If-Match), so nobody overwrites a change unseen."""
    if if_match is None or not if_match.strip():
        raise AppError("PRECONDITION_REQUIRED", f"Reload this {what} and try again.", 428,
                       {"header": "If-Match", "current_version": current})
    if if_match.strip().removeprefix("W/").strip('"') != str(current):
        raise AppError("PRECONDITION_FAILED", f"Someone else changed this {what}. Reload it and try again.", 412,
                       {"current_version": current})


def touch(lead: Lead) -> None:
    lead.last_activity_at = now()


def customer_card(c: Customer | None) -> dict | None:
    """Who a follow-up or test ride is with: enough to show, without opening the lead (which a Salesperson
    given work on someone else's lead can't)."""
    if c is None:
        return None
    return {"id": str(c.id), "name": c.name, "phone": c.phone, "deleted": c.deleted_at is not None}


async def add_customers(db, items: list[dict]) -> list[dict]:
    """Adds "customer" to follow-up or test-ride dicts, in one query: by customer_id, else through lead_id."""
    by_customer = {i["customer_id"] for i in items if i.get("customer_id")}
    by_lead = {i["lead_id"] for i in items if not i.get("customer_id") and i.get("lead_id")}
    cards: dict[str, dict | None] = {}
    if by_customer:
        for c in (await db.execute(select(Customer).where(Customer.id.in_(by_customer)))).scalars():
            cards[str(c.id)] = customer_card(c)
    if by_lead:
        rows = await db.execute(select(Lead.id, Customer).join(Customer, Customer.id == Lead.customer_id)
                                .where(Lead.id.in_(by_lead)))
        for lead_id, c in rows:
            cards["lead:" + str(lead_id)] = customer_card(c)
    for i in items:
        key = i["customer_id"] if i.get("customer_id") else "lead:" + str(i.get("lead_id"))
        i["customer"] = cards.get(key)
    return items
