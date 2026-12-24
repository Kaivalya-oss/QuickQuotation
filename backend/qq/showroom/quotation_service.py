"""Quotation building, the hash-chained audit trail, milestone snapshots and stored PDFs.

Every change to a quotation commits in the same transaction as its audit event. Each event's hash covers the
previous event's hash, so editing or removing any past event breaks the chain (history_intact finds it).
Identifying customer details are kept outside the hashed data so they can be redacted on erasure.
"""
import hashlib
import json
import logging
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import Text, cast, func, or_, select

from qq.errors import AppError, not_found
from qq.security import now
from qq.showroom.deps import Ctx
from qq.showroom.pricing import Discount, PricedOption, offer_amount, q
from qq.showroom_db.catalogue import (Accessory, Brand, Customer, Offer, OfferVariant, Variant, VariantAccessory,
                                      VehicleModel)
from qq.showroom_db.quotations import (Quotation, QuotationAuditEvent, QuotationDocument, QuotationOption,
                                       QuotationOptionItem, QuotationStateSnapshot)
from qq.storage import object_store, quotation_pdf_key

log = logging.getLogger("qq.quotations")

GENESIS = "0" * 64
TRANSITIONS = {
    "DRAFT": {"ISSUED", "CANCELLED"},
    "ISSUED": {"SENT", "ACCEPTED", "REJECTED", "EXPIRED", "CANCELLED"},
    "SENT": {"ACCEPTED", "REJECTED", "EXPIRED", "CANCELLED"},
    "ACCEPTED": {"CANCELLED"},
    "REJECTED": set(), "EXPIRED": set(), "CANCELLED": set(),
}
EDITABLE = {"DRAFT", "ISSUED", "SENT", "ACCEPTED"}


def canonical(data) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def _ts(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def event_hash(prev: str, seq: int, quotation_id, at: datetime, actor, op: str, commercial: dict, customer_id) -> str:
    preimage = "|".join(["v1:sha256", prev, str(seq), str(quotation_id), _ts(at), str(actor or "-"), op,
                         canonical(commercial), str(customer_id)])
    return hashlib.sha256(preimage.encode()).hexdigest()


# ---------- building options ----------

@dataclass
class OptionRequest:
    variant_id: uuid.UUID
    accessory_ids: list[uuid.UUID]
    custom_items: list[tuple[str, Decimal]]
    offer_id: uuid.UUID | None
    government: Discount
    company: Discount


async def price_option(ctx: Ctx, req: OptionRequest) -> tuple[PricedOption, dict]:
    """Looks up current catalogue prices and computes the option. Returns (priced, labels)."""
    row = (await ctx.db.execute(select(Variant, VehicleModel, Brand)
                                .join(VehicleModel, VehicleModel.id == Variant.model_id)
                                .join(Brand, Brand.id == VehicleModel.brand_id)
                                .where(Variant.id == req.variant_id, Variant.deleted_at.is_(None)))).first()
    if row is None or not row[0].is_active:
        raise not_found("Vehicle")
    variant, model, brand = row
    accessories = []
    if req.accessory_ids:
        found = (await ctx.db.execute(select(Accessory).join(
            VariantAccessory, VariantAccessory.accessory_id == Accessory.id).where(
            VariantAccessory.variant_id == variant.id, Accessory.id.in_(req.accessory_ids),
            Accessory.is_active.is_(True)))).scalars().all()
        if len(found) != len(set(req.accessory_ids)):
            raise AppError("INVALID_ACCESSORY", "One or more accessories don't fit this vehicle.", 422)
        accessories = [(a.id, a.name, a.price) for a in found]
    offer_discount, offer_title = Decimal("0"), None
    if req.offer_id:
        today = date.today()
        offer = (await ctx.db.execute(select(Offer).where(
            Offer.id == req.offer_id, Offer.is_active.is_(True), Offer.valid_from <= today, Offer.valid_to >= today,
            or_(Offer.applies_to_all.is_(True), Offer.id.in_(
                select(OfferVariant.offer_id).where(OfferVariant.variant_id == variant.id))))
        )).scalar_one_or_none()
        if offer is None:
            raise AppError("INVALID_OFFER", "That offer isn't available for this vehicle today.", 422)
        offer_discount, offer_title = offer_amount(offer.type, offer.value, variant.ex_showroom_price), offer.title
    priced = PricedOption(ex_showroom_price=variant.ex_showroom_price, insurance_price=variant.insurance_price,
                          rto_price=variant.rto_price, other_charges=variant.other_charges, accessories=accessories,
                          custom_items=[(label.strip(), q(amount)) for label, amount in req.custom_items],
                          offer_discount=offer_discount, government=req.government, company=req.company)
    priced.check()
    label = " ".join(x for x in (brand.name, model.name, variant.name) if x)
    return priced, {"vehicle_label": label, "offer_title": offer_title}


def option_row(quotation_id, position: int, req: OptionRequest, priced: PricedOption, labels: dict) -> QuotationOption:
    return QuotationOption(
        quotation_id=quotation_id, position=position, variant_id=req.variant_id, vehicle_label=labels["vehicle_label"],
        ex_showroom_price=priced.ex_showroom_price, insurance_price=priced.insurance_price,
        rto_price=priced.rto_price, other_charges=priced.other_charges,
        accessories_total=priced.accessories_total, custom_items_total=priced.custom_items_total,
        on_road_price=priced.on_road_price, offer_id=req.offer_id, offer_title=labels["offer_title"],
        offer_discount=priced.offer_discount,
        government_discount_type=req.government.type, government_discount_value=req.government.value,
        government_discount=priced.government_discount,
        company_discount_type=req.company.type, company_discount_value=req.company.value,
        company_discount=priced.company_discount, total_discount=priced.total_discount,
        final_price=priced.final_price)


def stored_priced(o: QuotationOption, items: list[QuotationOptionItem], government: Discount,
                  company: Discount) -> PricedOption:
    """The option's prices exactly as stored on the quotation, with the given discounts. Never reads the
    catalogue, so later price changes, expired offers or retired vehicles don't affect an existing quotation."""
    return PricedOption(
        ex_showroom_price=o.ex_showroom_price, insurance_price=o.insurance_price, rto_price=o.rto_price,
        other_charges=o.other_charges,
        accessories=[(i.accessory_id, i.label, i.amount) for i in items if i.kind == "ACCESSORY"],
        custom_items=[(i.label, i.amount) for i in items if i.kind == "CUSTOM"],
        offer_discount=o.offer_discount, government=government, company=company)


def apply_discounts(o: QuotationOption, priced: PricedOption) -> None:
    """Writes recomputed discount amounts and totals onto a stored option (prices themselves unchanged)."""
    priced.check()
    o.government_discount_type, o.government_discount_value = priced.government.type, priced.government.value
    o.government_discount = priced.government_discount
    o.company_discount_type, o.company_discount_value = priced.company.type, priced.company.value
    o.company_discount = priced.company_discount
    o.total_discount, o.final_price = priced.total_discount, priced.final_price


def same_selection(o: QuotationOption, items: list[QuotationOptionItem], req: OptionRequest) -> bool:
    """True when a requested option picks the same vehicle, accessories, custom items and offer as stored."""
    stored_custom = sorted((i.label, q(i.amount)) for i in items if i.kind == "CUSTOM")
    wanted_custom = sorted((label.strip(), q(amount)) for label, amount in req.custom_items)
    return (o.variant_id == req.variant_id and o.offer_id == req.offer_id
            and {i.accessory_id for i in items if i.kind == "ACCESSORY"} == set(req.accessory_ids)
            and stored_custom == wanted_custom)


def item_rows(option_id, priced: PricedOption) -> list[QuotationOptionItem]:
    rows = [QuotationOptionItem(option_id=option_id, kind="ACCESSORY", accessory_id=aid, label=name, amount=price)
            for aid, name, price in priced.accessories]
    rows += [QuotationOptionItem(option_id=option_id, kind="CUSTOM", label=label, amount=amount)
             for label, amount in priced.custom_items]
    return rows


# ---------- reading state ----------

async def options_of(ctx: Ctx, quotation_id) -> list[tuple[QuotationOption, list[QuotationOptionItem]]]:
    options = (await ctx.db.execute(select(QuotationOption).where(QuotationOption.quotation_id == quotation_id)
                                    .order_by(QuotationOption.position))).scalars().all()
    result = []
    for o in options:
        items = (await ctx.db.execute(select(QuotationOptionItem).where(QuotationOptionItem.option_id == o.id)
                                      .order_by(QuotationOptionItem.kind, QuotationOptionItem.label))).scalars().all()
        result.append((o, list(items)))
    return result


def m(v) -> str:
    return f"{v:.2f}"


def option_dict(o: QuotationOption, items: list[QuotationOptionItem]) -> dict:
    return {
        "position": o.position, "variant_id": str(o.variant_id), "vehicle": o.vehicle_label,
        "ex_showroom_price": m(o.ex_showroom_price), "insurance_price": m(o.insurance_price),
        "rto_price": m(o.rto_price), "other_charges": m(o.other_charges),
        "accessories": [{"id": str(i.accessory_id), "name": i.label, "price": m(i.amount)}
                        for i in items if i.kind == "ACCESSORY"],
        "custom_items": [{"label": i.label, "amount": m(i.amount)} for i in items if i.kind == "CUSTOM"],
        "accessories_total": m(o.accessories_total), "custom_items_total": m(o.custom_items_total),
        "on_road_price": m(o.on_road_price),
        "offer": None if not o.offer_id else {"id": str(o.offer_id), "title": o.offer_title},
        "offer_discount": m(o.offer_discount),
        "government_discount": {"type": o.government_discount_type, "value": m(o.government_discount_value),
                                "amount": m(o.government_discount)},
        "company_discount": {"type": o.company_discount_type, "value": m(o.company_discount_value),
                             "amount": m(o.company_discount)},
        "total_discount": m(o.total_discount), "final_price": m(o.final_price),
    }


async def commercial_state(ctx: Ctx, quote: Quotation) -> dict:
    """Everything commercial about the quotation, as stored. This is what audit events and snapshots record."""
    return {"quotation_number": quote.quotation_number, "status": quote.status, "version": quote.version,
            "payment_mode": quote.payment_mode, "valid_until": quote.valid_until.isoformat() if quote.valid_until
            else None, "notes": quote.notes, "customer_id": str(quote.customer_id),
            "options": [option_dict(o, items) for o, items in await options_of(ctx, quote.id)]}


async def identifying(ctx: Ctx, customer_id) -> dict:
    c = await ctx.db.get(Customer, customer_id)
    return {"name": c.name, "phone": c.phone, "email": c.email} if c else {}


async def document_people(ctx: Ctx, quote: Quotation) -> dict:
    """The people a PDF names. Kept with the identifying data, outside the hash, so deleting the customer removes it."""
    from qq.showroom_db.models import StaffProfile

    c = await ctx.db.get(Customer, quote.customer_id)
    staff = await ctx.db.get(StaffProfile, quote.created_by_membership_id)
    name = staff.display_name if staff else None
    return {**await identifying(ctx, quote.customer_id), "address": c.address if c else None,
            "salesperson": name if name and "@" not in name else None}  # someone with no name shows as their email


# ---------- audit ----------

async def record(ctx: Ctx, quote: Quotation, op: str, *, reason: str | None = None, changes: list | None = None,
                 extra: dict | None = None, source: str = "API") -> QuotationAuditEvent:
    """Appends the next audit event for this quotation. Call with the quotation row locked, after the change."""
    previous = (await ctx.db.execute(select(QuotationAuditEvent.event_hash).where(
        QuotationAuditEvent.quotation_id == quote.id,
        QuotationAuditEvent.sequence_number == quote.current_audit_sequence))).scalar_one_or_none()
    seq = quote.current_audit_sequence + 1
    commercial = {"state": await commercial_state(ctx, quote)}
    if changes:
        commercial["changes"] = changes
    if extra:
        commercial.update(extra)
    at = now()
    prev = previous or GENESIS
    event = QuotationAuditEvent(
        quotation_id=quote.id, sequence_number=seq, actor_membership_id=ctx.mid, actor_role=ctx.role,
        operation_type=op, customer_id=quote.customer_id, commercial_data=json.loads(canonical(commercial)),
        identifying_data=await identifying(ctx, quote.customer_id), change_reason=reason,
        is_post_acceptance=quote.accepted_at is not None and op != "CUSTOMER_ACCEPTANCE", source=source,
        previous_event_hash=prev, created_at=at,
        event_hash=event_hash(prev, seq, quote.id, at, ctx.mid, op, json.loads(canonical(commercial)),
                              quote.customer_id))
    ctx.db.add(event)
    quote.current_audit_sequence = seq
    return event


async def history_intact(db, quote: Quotation) -> bool:
    """Whether the quotation's history, snapshots and document records are all as they were written.

    Finds an edited, removed or reordered event, missing newest events, an edited snapshot, and a document record
    that doesn't match the event written when it was generated. It can't find a rewrite of everything at once by
    someone with the database owner's password: that needs a copy of the latest hash kept elsewhere."""
    if await _consistent(db, quote):
        return True
    # A change may have committed between the reads above. Look once more with the quotation locked.
    await db.refresh(quote, with_for_update={"read": True})
    return await _consistent(db, quote)


async def require_intact(db, quote: Quotation) -> None:
    if not await history_intact(db, quote):
        log.error("Integrity check failed for quotation %s", quote.id)
        raise AppError("AUDIT_INTEGRITY_COMPROMISED", "This quotation's stored history failed its integrity check, so "
                                                      "it can't be used. Please contact support.", 500)


async def _redacted_intact(db, model, original_hash, data, quote: Quotation) -> set:
    """Ids of rows whose notes were removed with a deleted customer, and that haven't changed since."""
    expected = func.encode(func.sha256(func.convert_to(original_hash + cast(data, Text), "UTF8")), "hex")
    return set((await db.execute(select(model.id).where(model.quotation_id == quote.id,
                                                        model.redacted_hash == expected))).scalars())


async def _consistent(db, quote: Quotation) -> bool:
    events = (await db.execute(select(QuotationAuditEvent).where(QuotationAuditEvent.quotation_id == quote.id)
                               .order_by(QuotationAuditEvent.sequence_number))).scalars().all()
    prev, documents = GENESIS, {}
    redacted = await _redacted_intact(db, QuotationAuditEvent, QuotationAuditEvent.event_hash,
                                      QuotationAuditEvent.commercial_data, quote) \
        if any(e.redacted_hash for e in events) else set()
    for expected_seq, e in enumerate(events, start=1):
        if e.sequence_number != expected_seq or e.previous_event_hash != prev:
            return False
        if e.redacted_hash:
            if e.id not in redacted:
                return False
        elif event_hash(prev, e.sequence_number, e.quotation_id, e.created_at, e.actor_membership_id, e.operation_type,
                        e.commercial_data, e.customer_id) != e.event_hash:
            return False
        prev = e.event_hash
        if e.operation_type == "DOCUMENT_GENERATED":
            documents[e.commercial_data["document"]["document_id"]] = e.commercial_data["document"]
    if len(events) != quote.current_audit_sequence:
        return False
    snapshots = {}
    rows = (await db.execute(select(QuotationStateSnapshot).where(
        QuotationStateSnapshot.quotation_id == quote.id))).scalars().all()
    redacted = await _redacted_intact(db, QuotationStateSnapshot, QuotationStateSnapshot.snapshot_hash,
                                      QuotationStateSnapshot.commercial_snapshot, quote) \
        if any(s.redacted_hash for s in rows) else set()
    for snap in rows:
        if snap.redacted_hash:
            if snap.id not in redacted:
                return False
        elif hashlib.sha256(canonical(snap.commercial_snapshot).encode()).hexdigest() != snap.snapshot_hash:
            return False
        snapshots[str(snap.id)] = snap.snapshot_hash
    stored = {str(d.id): d for d in (await db.execute(select(QuotationDocument).where(
        QuotationDocument.quotation_id == quote.id))).scalars()}
    return stored.keys() == documents.keys() and all(
        stored[key].content_hash == recorded["pdf_content_hash"]
        and snapshots.get(recorded["snapshot_id"]) == recorded["snapshot_hash"]
        for key, recorded in documents.items())


async def snapshot(ctx: Ctx, quote: Quotation, trigger: str, presentation: dict | None = None) -> QuotationStateSnapshot:
    """Freezes the quotation at a milestone. A DOCUMENT snapshot also freezes the presentation (branding, logo
    reference, verified legal identity) the PDF was rendered with."""
    existing = (await ctx.db.execute(select(QuotationStateSnapshot).where(
        QuotationStateSnapshot.quotation_id == quote.id, QuotationStateSnapshot.quotation_version == quote.version,
        QuotationStateSnapshot.trigger_event == trigger))).scalar_one_or_none()
    if existing is not None:
        return existing
    state = await commercial_state(ctx, quote)
    if presentation is not None:
        state = {**state, "presentation": presentation}
    snap = QuotationStateSnapshot(
        quotation_id=quote.id, quotation_version=quote.version, as_of_audit_sequence_number=quote.current_audit_sequence,
        trigger_event=trigger, customer_id=quote.customer_id, commercial_snapshot=state,
        identifying_snapshot=await (document_people(ctx, quote) if presentation is not None
                                    else identifying(ctx, quote.customer_id)),
        snapshot_hash=hashlib.sha256(canonical(state).encode()).hexdigest(), captured_by_membership_id=ctx.mid)
    ctx.db.add(snap)
    await ctx.db.flush()
    return snap


# ---------- stored PDFs ----------

async def stored_document(ctx: Ctx, quote: Quotation, source: str) -> QuotationDocument:
    """The stored PDF for the quotation's current version, generating and storing it the first time.
    Never overwrites: a new version gets a new document. Call with the quotation row locked."""
    from qq.showroom.pdf import render_quotation

    doc = (await ctx.db.execute(select(QuotationDocument).where(
        QuotationDocument.quotation_id == quote.id, QuotationDocument.quotation_version == quote.version)
        .order_by(QuotationDocument.generated_at.desc()))).scalars().first()
    if doc is not None:
        return doc
    from qq.showroom.branding import presentation_for

    snap = await snapshot(ctx, quote, "DOCUMENT", await presentation_for(ctx))
    pdf = render_quotation(snap.commercial_snapshot, snap.identifying_snapshot or {},
                           snap.commercial_snapshot.get("presentation") or {}, ctx.caller.tenant_id)
    key = quotation_pdf_key(ctx.caller.tenant_id, quote.id)
    object_store().put(key, pdf)  # stored before the row commits; an unreferenced file is harmless
    doc = QuotationDocument(quotation_id=quote.id, snapshot_id=snap.id, quotation_version=quote.version,
                            pdf_object_key=key, content_hash=hashlib.sha256(pdf).hexdigest(), size_bytes=len(pdf),
                            generated_by_membership_id=ctx.mid, generation_source=source)
    ctx.db.add(doc)
    await ctx.db.flush()
    await record(ctx, quote, "DOCUMENT_GENERATED", extra={"document": {
        "document_id": str(doc.id), "quotation_version": quote.version, "snapshot_id": str(snap.id),
        "snapshot_hash": snap.snapshot_hash, "pdf_content_hash": doc.content_hash, "source": source}})
    return doc


def read_document(doc: QuotationDocument, tenant_id: uuid.UUID) -> bytes:
    data = object_store().get(doc.pdf_object_key, tenant_id)
    if hashlib.sha256(data).hexdigest() != doc.content_hash:
        raise AppError("DOCUMENT_HASH_MISMATCH", "This document failed its integrity check and can't be served.", 500)
    return data
