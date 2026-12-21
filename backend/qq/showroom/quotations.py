"""Quotations. Scope: Owners and Heads of Sales see all; Salespersons see their own. Editing: Owners edit any,
everyone else their own (Head of Sales editing others' is an open decision, so it defaults to own).

Issued quotations are edited in place. Each edit bumps `version`; every change (status included) must send it back
as If-Match: 428 without it, 412 when stale. After issue, price or discount changes need a reason.

A quotation whose stored history fails its integrity check can't be viewed, printed, changed or sent
(500 AUDIT_INTEGRITY_COMPROMISED); its history stays readable so the problem can be investigated.
"""
import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, Header, Response
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, or_, select, text

from qq.types import Day, Moment, Text
from qq.errors import AppError, conflict, not_found, ok
from qq.security import now
from qq.showroom.context import ALL_ROLES
from qq.showroom.crm_common import check_version
from qq.showroom.customers import get_visible
from qq.showroom.deps import Ctx, Paging, business, like
from qq.showroom.pricing import Discount
from qq.showroom.customer_deletion import require_customer
from qq.showroom.quotation_service import (EDITABLE, TRANSITIONS, OptionRequest, apply_discounts, commercial_state,
                                           history_intact, item_rows, option_row, options_of, price_option,
                                           read_document, record, require_intact, same_selection, snapshot,
                                           stored_document, stored_priced)
from qq.showroom_db.catalogue import Customer
from qq.showroom_db.quotations import Quotation, QuotationAuditEvent, QuotationDocument

router = APIRouter(prefix="/quotations", tags=["quotations"])
DEFAULT_VALIDITY_DAYS = 15


class DiscountIn(BaseModel):
    type: str = Field("AMOUNT", pattern=r"^(AMOUNT|PERCENTAGE)$")
    value: Decimal = Field(Decimal("0"), ge=0, max_digits=12, decimal_places=2)

    def to(self) -> Discount:
        return Discount(self.type, self.value)


class CustomItemIn(BaseModel):
    label: Text(150)
    amount: Decimal = Field(ge=0, max_digits=12, decimal_places=2)


class QuotationIn(BaseModel):
    customer_id: uuid.UUID
    variant_id: uuid.UUID
    compare_variant_id: uuid.UUID | None = None
    accessory_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    compare_accessory_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    custom_items: list[CustomItemIn] = Field(default_factory=list, max_length=20)
    offer_id: uuid.UUID | None = None
    compare_offer_id: uuid.UUID | None = None
    payment_mode: str = Field("CASH", pattern=r"^(CASH|FINANCE)$")
    government_discount: DiscountIn = Field(default_factory=DiscountIn)
    company_discount: DiscountIn = Field(default_factory=DiscountIn)
    compare_government_discount: DiscountIn | None = None
    compare_company_discount: DiscountIn | None = None
    valid_until: Day | None = None
    notes: str | None = Field(None, max_length=2000)
    change_reason: str | None = Field(None, max_length=500)
    # Used when creating only: the lead to add this quotation to (else found or started automatically),
    # and an optional call-back and test ride to book on that lead.
    lead_id: uuid.UUID | None = None
    call_back_at: Moment | None = None
    test_ride_at: Moment | None = None
    source: str | None = Field(None, max_length=60)  # how the customer found the showroom
    urgency: Literal["HOT", "WARM", "COLD"] | None = None  # how soon they need the vehicle

    @model_validator(mode="after")
    def _distinct(self):
        if self.compare_variant_id and self.compare_variant_id == self.variant_id:
            raise ValueError("Choose a different vehicle to compare with")
        return self

    def option_requests(self) -> list[OptionRequest]:
        custom = [(c.label, c.amount) for c in self.custom_items]
        reqs = [OptionRequest(self.variant_id, self.accessory_ids, custom, self.offer_id,
                              self.government_discount.to(), self.company_discount.to())]
        if self.compare_variant_id:
            reqs.append(OptionRequest(self.compare_variant_id, self.compare_accessory_ids, custom, self.compare_offer_id,
                                      (self.compare_government_discount or self.government_discount).to(),
                                      (self.compare_company_discount or self.company_discount).to()))
        return reqs


class DiscountsIn(BaseModel):
    government_discount: DiscountIn | None = None
    company_discount: DiscountIn | None = None
    compare_government_discount: DiscountIn | None = None
    compare_company_discount: DiscountIn | None = None
    reason: str | None = Field(None, max_length=500)


class StatusIn(BaseModel):
    status: str = Field(pattern=r"^(ISSUED|SENT|ACCEPTED|REJECTED|EXPIRED|CANCELLED)$")
    reason: str | None = Field(None, max_length=500)


# ---------- helpers ----------

def _visible(ctx: Ctx, query):
    return query if ctx.is_manager else query.where(Quotation.created_by_membership_id == ctx.mid)


async def _get(ctx: Ctx, quotation_id: uuid.UUID, lock: bool = False) -> Quotation:
    query = _visible(ctx, select(Quotation).where(Quotation.id == quotation_id))
    if lock:
        query = query.with_for_update()
    quote = (await ctx.db.execute(query)).scalar_one_or_none()
    if quote is None:
        raise not_found("Quotation")
    return quote


def _can_edit(ctx: Ctx, quote: Quotation) -> None:
    if not ctx.is_owner and quote.created_by_membership_id != ctx.mid:
        raise AppError("FORBIDDEN", "You can only change your own quotations.", 403)


async def _view(ctx: Ctx, quote: Quotation, response: Response | None = None) -> dict:
    state = await commercial_state(ctx, quote)
    customer = await ctx.db.get(Customer, quote.customer_id)
    if response is not None:
        response.headers["ETag"] = f'"{quote.version}"'
    return {"id": str(quote.id), "number": quote.quotation_number, "status": quote.status, "version": quote.version,
            "payment_mode": quote.payment_mode, "valid_until": quote.valid_until, "notes": quote.notes,
            "customer": {"id": str(customer.id), "name": customer.name, "phone": customer.phone,
                         "email": customer.email, "deleted": customer.deleted_at is not None},
            "created_by": str(quote.created_by_membership_id), "created_at": quote.created_at,
            "updated_at": quote.updated_at, "issued_at": quote.issued_at, "accepted_at": quote.accepted_at,
            "primary": state["options"][0], "comparison": state["options"][1] if len(state["options"]) > 1 else None}


async def _replace_options(ctx: Ctx, quote: Quotation, requests: list[OptionRequest]) -> None:
    """Sets the quotation's options. An option whose vehicle, accessories, custom items and offer are unchanged
    keeps its stored prices (only its discounts are recomputed); only a changed selection is priced afresh
    from the current catalogue."""
    existing = {o.position: (o, items) for o, items in await options_of(ctx, quote.id)}
    keep, fresh = {}, {}
    for position, req in enumerate(requests, start=1):
        stored = existing.get(position)
        if stored and same_selection(stored[0], stored[1], req):
            keep[position] = (stored[0], stored_priced(stored[0], stored[1], req.government, req.company))
        else:
            fresh[position] = (req, await price_option(ctx, req))
    for position, (o, _) in existing.items():
        if position not in keep:
            await ctx.db.delete(o)
    await ctx.db.flush()
    for o, priced in keep.values():
        apply_discounts(o, priced)
    for position, (req, (p, labels)) in fresh.items():
        row = option_row(quote.id, position, req, p, labels)
        ctx.db.add(row)
        await ctx.db.flush()
        ctx.db.add_all(item_rows(row.id, p))
    await ctx.db.flush()


def _diff(before: dict, after: dict) -> list:
    """Field-level changes between two commercial states (for history views)."""
    changes = []
    for key in ("payment_mode", "valid_until", "notes", "status"):
        if before.get(key) != after.get(key):
            changes.append({"field": key, "old": before.get(key), "new": after.get(key)})
    for b, a in zip(before["options"] + [None] * 2, after["options"] + [None] * 2):
        if b is None and a is None:
            continue
        pos = (a or b)["position"]
        if b is None or a is None or b["variant_id"] != a["variant_id"]:
            changes.append({"field": f"option{pos}.vehicle", "old": b and b["vehicle"], "new": a and a["vehicle"]})
            continue
        for key in ("government_discount", "company_discount"):
            if b[key] != a[key]:
                changes.append({"field": f"option{pos}.{key}", "old": b[key], "new": a[key]})
        for key in ("offer_discount", "on_road_price", "final_price", "accessories_total", "custom_items_total"):
            if b[key] != a[key]:
                changes.append({"field": f"option{pos}.{key}", "old": b[key], "new": a[key]})
    return changes


def _needs_reason(quote: Quotation, changes: list, reason: str | None) -> None:
    commercial = [c for c in changes if c["field"].startswith("option")]
    if quote.status != "DRAFT" and commercial and not (reason and reason.strip()):
        raise AppError("CHANGE_REASON_REQUIRED", "Give a reason for changing prices or discounts on an issued "
                                                 "quotation.", 422)


# ---------- routes ----------

@router.post("", status_code=201)
async def create(body: QuotationIn, response: Response, ctx: Ctx = Depends(business(*ALL_ROLES, write=True))):
    await get_visible(ctx, body.customer_id, attach=True)
    seq = (await ctx.db.execute(text("SELECT nextval('quotation_number_seq')"))).scalar_one()
    quote = Quotation(quotation_number=f"QQ-{date.today().year}-{seq:06d}", customer_id=body.customer_id,
                      created_by_membership_id=ctx.mid, status="DRAFT", payment_mode=body.payment_mode,
                      notes=body.notes, valid_until=body.valid_until or date.today() + timedelta(DEFAULT_VALIDITY_DAYS))
    ctx.db.add(quote)
    await ctx.db.flush()
    await _replace_options(ctx, quote, body.option_requests())
    await ctx.touch_profile()
    await record(ctx, quote, "CREATE")
    from qq.showroom.quotation_lead import attach

    lead = await attach(ctx, quote, body.variant_id, lead_id=body.lead_id, call_back_at=body.call_back_at,
                        test_ride_at=body.test_ride_at, source=body.source, urgency=body.urgency)
    await ctx.db.commit()
    return ok({**await _view(ctx, quote, response), "lead": lead})


@router.get("")
async def list_quotations(status: str | None = None, customer_id: uuid.UUID | None = None,
                          search: str | None = None, paging: Paging = Depends(),
                          ctx: Ctx = Depends(business(*ALL_ROLES))):
    query = _visible(ctx, select(Quotation)).order_by(Quotation.created_at.desc())
    if status:
        query = query.where(Quotation.status == status)
    if customer_id:
        query = query.where(Quotation.customer_id == customer_id)
    if search:
        term = like(search)
        query = query.where(or_(Quotation.quotation_number.ilike(term), Quotation.customer_id.in_(
            select(Customer.id).where(or_(Customer.name.ilike(term), Customer.phone.ilike(term))))))
    page = await paging.run(ctx.db, query, lambda q: q)
    page["items"] = [await _view(ctx, q) for q in page["items"]]
    return ok(page)


@router.get("/{quotation_id}")
async def get_quotation(quotation_id: uuid.UUID, response: Response, ctx: Ctx = Depends(business(*ALL_ROLES))):
    quote = await _get(ctx, quotation_id)
    await require_intact(ctx.db, quote)
    return ok(await _view(ctx, quote, response))


@router.put("/{quotation_id}")
async def edit(quotation_id: uuid.UUID, body: QuotationIn, response: Response,
               if_match: str | None = Header(None), ctx: Ctx = Depends(business(*ALL_ROLES, write=True))):
    quote = await _get(ctx, quotation_id, lock=True)
    _can_edit(ctx, quote)
    check_version(quote.version, if_match, "quotation")
    await require_intact(ctx.db, quote)
    if quote.status not in EDITABLE:
        raise conflict(f"A {quote.status.lower()} quotation can't be changed.")
    await require_customer(ctx, quote)
    if body.customer_id != quote.customer_id:
        raise AppError("BAD_REQUEST", "A quotation's customer can't be changed. Create a new quotation.", 400)
    before = await commercial_state(ctx, quote)
    await _replace_options(ctx, quote, body.option_requests())
    quote.payment_mode, quote.notes = body.payment_mode, body.notes
    quote.valid_until = body.valid_until or quote.valid_until
    after = await commercial_state(ctx, quote)
    changes = _diff(before, after)
    if not changes:
        await ctx.db.rollback()
        return ok(await _view(ctx, await _get(ctx, quotation_id), response))
    _needs_reason(quote, changes, body.change_reason)
    quote.version += 1
    await record(ctx, quote, "UPDATE_OPTIONS", reason=body.change_reason, changes=changes)
    await ctx.db.commit()
    return ok(await _view(ctx, quote, response))


@router.put("/{quotation_id}/discounts")
async def change_discounts(quotation_id: uuid.UUID, body: DiscountsIn, response: Response,
                           if_match: str | None = Header(None), ctx: Ctx = Depends(business(*ALL_ROLES, write=True))):
    quote = await _get(ctx, quotation_id, lock=True)
    _can_edit(ctx, quote)
    check_version(quote.version, if_match, "quotation")
    await require_intact(ctx.db, quote)
    if quote.status not in EDITABLE:
        raise conflict(f"A {quote.status.lower()} quotation can't be changed.")
    await require_customer(ctx, quote)
    before = await commercial_state(ctx, quote)
    # Discounts only: the stored prices stay as they are; the catalogue is never consulted.
    for o, items in await options_of(ctx, quote.id):
        gov = body.government_discount if o.position == 1 else body.compare_government_discount
        co = body.company_discount if o.position == 1 else body.compare_company_discount
        apply_discounts(o, stored_priced(
            o, items, gov.to() if gov else Discount(o.government_discount_type, o.government_discount_value),
            co.to() if co else Discount(o.company_discount_type, o.company_discount_value)))
    await ctx.db.flush()
    changes = _diff(before, await commercial_state(ctx, quote))
    if not changes:
        await ctx.db.rollback()
        return ok(await _view(ctx, await _get(ctx, quotation_id), response))
    _needs_reason(quote, changes, body.reason)
    quote.version += 1
    await record(ctx, quote, "UPDATE_DISCOUNT", reason=body.reason, changes=changes)
    await ctx.db.commit()
    return ok(await _view(ctx, quote, response))


@router.put("/{quotation_id}/status")
async def change_status(quotation_id: uuid.UUID, body: StatusIn, response: Response,
                        if_match: str | None = Header(None), ctx: Ctx = Depends(business(*ALL_ROLES, write=True))):
    quote = await _get(ctx, quotation_id, lock=True)
    _can_edit(ctx, quote)
    check_version(quote.version, if_match, "quotation")
    await require_intact(ctx.db, quote)
    if body.status not in TRANSITIONS[quote.status]:
        raise conflict(f"A {quote.status.lower()} quotation can't become {body.status.lower()}.",
                       details={"from": quote.status, "to": body.status})
    old, quote.status = quote.status, body.status
    stamp = now()
    if body.status == "ISSUED":
        quote.issued_at = stamp
    elif body.status == "SENT":
        quote.sent_at = stamp
    op = "CUSTOMER_ACCEPTANCE" if body.status == "ACCEPTED" else "STATUS_CHANGE"
    await record(ctx, quote, op, reason=body.reason, changes=[{"field": "status", "old": old, "new": body.status}])
    if body.status == "ISSUED":
        await snapshot(ctx, quote, "ISSUANCE")
    if body.status == "ACCEPTED":
        quote.accepted_at, quote.accepted_by_membership_id, quote.accepted_at_version = stamp, ctx.mid, quote.version
        await snapshot(ctx, quote, "ACCEPTANCE")
        doc = await stored_document(ctx, quote, "MANUAL_PRINT")
        quote.accepted_document_id = doc.id
        from qq.showroom.quotation_lead import book_leads

        await book_leads(ctx, quote)
    await ctx.db.commit()
    return ok(await _view(ctx, quote, response))


@router.get("/{quotation_id}/history")
async def history(quotation_id: uuid.UUID, ctx: Ctx = Depends(business(*ALL_ROLES))):
    quote = await _get(ctx, quotation_id)
    events = (await ctx.db.execute(select(QuotationAuditEvent).where(QuotationAuditEvent.quotation_id == quote.id)
                                   .order_by(QuotationAuditEvent.sequence_number))).scalars().all()
    return ok({"integrity_ok": await history_intact(ctx.db, quote), "events": [
        {"sequence": e.sequence_number, "operation": e.operation_type, "actor": str(e.actor_membership_id),
         "actor_role": e.actor_role, "reason": e.change_reason, "post_acceptance": e.is_post_acceptance,
         "changes": e.commercial_data.get("changes", []), "version": e.commercial_data["state"]["version"],
         "at": e.created_at} for e in events]})


@router.get("/{quotation_id}/discount-history")
async def discount_history(quotation_id: uuid.UUID, ctx: Ctx = Depends(business(*ALL_ROLES))):
    quote = await _get(ctx, quotation_id)
    events = (await ctx.db.execute(select(QuotationAuditEvent).where(QuotationAuditEvent.quotation_id == quote.id)
                                   .order_by(QuotationAuditEvent.sequence_number))).scalars().all()
    rows = []
    for e in events:
        for c in e.commercial_data.get("changes", []):
            if "discount" in c["field"]:
                rows.append({**c, "changed_by": str(e.actor_membership_id), "reason": e.change_reason,
                             "at": e.created_at})
    return ok(rows)


def _pdf_response(data: bytes, filename: str) -> Response:
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{filename}"'})


@router.get("/{quotation_id}/pdf")
async def pdf(quotation_id: uuid.UUID, ctx: Ctx = Depends(business(*ALL_ROLES))):
    """Drafts render on the fly, marked DRAFT. Issued quotations print the stored PDF for their current
    version, generated and stored the first time it's needed."""
    quote = await _get(ctx, quotation_id, lock=True)
    await require_customer(ctx, quote)
    await require_intact(ctx.db, quote)
    if quote.status == "DRAFT":
        from qq.showroom.branding import presentation_for
        from qq.showroom.pdf import render_quotation
        from qq.showroom.quotation_service import identifying

        data = render_quotation(await commercial_state(ctx, quote), await identifying(ctx, quote.customer_id),
                                await presentation_for(ctx), ctx.caller.tenant_id)
        filename = f"{quote.quotation_number}-draft.pdf"
        await ctx.db.rollback()
        return _pdf_response(data, filename)
    if ctx.plan.standing == "READ_ONLY":
        doc = (await ctx.db.execute(select(QuotationDocument).where(QuotationDocument.quotation_id == quote.id)
                                    .order_by(QuotationDocument.generated_at.desc()))).scalars().first()
        if doc is None:
            raise AppError("SHOWROOM_READ_ONLY", "No stored PDF exists and the showroom is read-only.", 403)
    else:
        doc = await stored_document(ctx, quote, "MANUAL_PRINT")
        await ctx.db.commit()
    return _pdf_response(read_document(doc, ctx.caller.tenant_id), f"{quote.quotation_number}-v{doc.quotation_version}.pdf")


@router.get("/{quotation_id}/documents")
async def documents(quotation_id: uuid.UUID, ctx: Ctx = Depends(business(*ALL_ROLES))):
    quote = await _get(ctx, quotation_id)
    rows = (await ctx.db.execute(select(QuotationDocument).where(QuotationDocument.quotation_id == quote.id)
                                 .order_by(QuotationDocument.generated_at.desc()))).scalars().all()
    return ok([{"id": str(d.id), "version": d.quotation_version, "generated_at": d.generated_at,
                "source": d.generation_source, "size_bytes": d.size_bytes, "content_hash": d.content_hash}
               for d in rows])


@router.get("/{quotation_id}/documents/{document_id}/pdf")
async def document_pdf(quotation_id: uuid.UUID, document_id: uuid.UUID, ctx: Ctx = Depends(business(*ALL_ROLES))):
    quote = await _get(ctx, quotation_id)
    doc = await ctx.db.get(QuotationDocument, document_id)
    if doc is None or doc.quotation_id != quote.id:
        raise not_found("Document")
    await require_customer(ctx, quote)
    await require_intact(ctx.db, quote)
    return _pdf_response(read_document(doc, ctx.caller.tenant_id), f"{quote.quotation_number}-v{doc.quotation_version}.pdf")
