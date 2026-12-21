"""Vehicle catalogue, accessories, offers and inventory. Owners and Heads of Sales manage; everyone reads."""
import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError

import math

from qq.types import Day, Text
from qq.errors import AppError, conflict, not_found, ok
from qq.security import now
from qq.showroom.context import ALL_ROLES, MANAGERS, OWNER
from qq.showroom.deps import Ctx, Paging, business, like
from qq.showroom.reports import ist_today
from qq.showroom_db.catalogue import (Accessory, Brand, InventoryUnit, Offer, OfferVariant, Variant, VariantAccessory,
                                      VehicleModel)

router = APIRouter(tags=["catalogue"])
Money = Field(ge=0, max_digits=12, decimal_places=2)
PRICE_FIELDS = ("ex_showroom_price", "insurance_price", "rto_price", "other_charges")


class NameIn(BaseModel):
    name: Text(100)


class ModelIn(BaseModel):
    brand_id: uuid.UUID
    name: Text(100)
    category: str | None = Field(None, max_length=50)


class AccessoryIn(BaseModel):
    name: Text(120)
    price: Decimal = Money
    variant_ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)
    is_active: bool = True


class VariantIn(BaseModel):
    model_id: uuid.UUID
    name: Text(100)
    fuel_type: str | None = Field(None, max_length=30)
    colour: str | None = Field(None, max_length=50)
    ex_showroom_price: Decimal = Money
    insurance_price: Decimal = Field(Decimal("0"), ge=0, max_digits=12, decimal_places=2)
    rto_price: Decimal = Field(Decimal("0"), ge=0, max_digits=12, decimal_places=2)
    other_charges: Decimal = Field(Decimal("0"), ge=0, max_digits=12, decimal_places=2)
    is_active: bool = True


class OfferIn(BaseModel):
    title: Text(150)
    type: str = Field(pattern=r"^(AMOUNT|PERCENTAGE)$")
    value: Decimal = Money
    valid_from: Day
    valid_to: Day
    applies_to_all: bool = False
    variant_ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)
    is_active: bool = True


class UnitIn(BaseModel):
    variant_id: uuid.UUID
    chassis_number: str = Field(min_length=3, max_length=100)
    engine_number: str | None = Field(None, max_length=100)
    colour: str | None = Field(None, max_length=50)
    arrived_on: Day | None = None


class ReserveIn(BaseModel):
    quotation_id: uuid.UUID | None = None


def m(v) -> str:
    return f"{v:.2f}"


def variant_dict(v: Variant, model: VehicleModel | None = None, brand: Brand | None = None) -> dict:
    return {"id": str(v.id), "model_id": str(v.model_id), "name": v.name, "fuel_type": v.fuel_type, "colour": v.colour,
            "ex_showroom_price": m(v.ex_showroom_price), "insurance_price": m(v.insurance_price),
            "rto_price": m(v.rto_price), "other_charges": m(v.other_charges), "is_active": v.is_active,
            "model_name": model.name if model else None, "brand_name": brand.name if brand else None}


def offer_dict(o: Offer, variant_ids: list) -> dict:
    return {"id": str(o.id), "title": o.title, "type": o.type, "value": m(o.value), "valid_from": o.valid_from,
            "valid_to": o.valid_to, "applies_to_all": o.applies_to_all, "is_active": o.is_active,
            "variant_ids": [str(v) for v in variant_ids]}


def unit_dict(u: InventoryUnit) -> dict:
    return {"id": str(u.id), "variant_id": str(u.variant_id), "chassis_number": u.chassis_number,
            "engine_number": u.engine_number, "colour": u.colour, "status": u.status,
            "reserved_for_quotation_id": str(u.reserved_for_quotation_id) if u.reserved_for_quotation_id else None,
            "reserved_at": u.reserved_at, "arrived_on": u.arrived_on, "sold_at": u.sold_at}


def check_arrival(arrived_on: date | None) -> None:
    if arrived_on is not None and arrived_on > ist_today():
        raise AppError("VALIDATION_ERROR", "The arrival date can't be in the future.", 422)


async def _flush_unique(ctx: Ctx, what: str) -> None:
    try:
        await ctx.db.flush()
    except IntegrityError:
        raise conflict(f"{what} already exists.", "DUPLICATE")


# ---------- brands and models ----------

@router.get("/catalog/brands")
async def brands(ctx: Ctx = Depends(business(*ALL_ROLES))):
    rows = (await ctx.db.execute(select(Brand).order_by(func.lower(Brand.name)))).scalars().all()
    return ok([{"id": str(b.id), "name": b.name} for b in rows])


@router.post("/catalog/brands", status_code=201)
async def add_brand(body: NameIn, ctx: Ctx = Depends(business(*MANAGERS, write=True))):
    brand = Brand(name=body.name.strip())
    ctx.db.add(brand)
    await _flush_unique(ctx, "A brand with that name")
    ctx.log("BRAND_CREATED", "brand", brand.id, brand.name)
    await ctx.db.commit()
    return ok({"id": str(brand.id), "name": brand.name})


@router.get("/catalog/models")
async def models(brand_id: uuid.UUID | None = None, ctx: Ctx = Depends(business(*ALL_ROLES))):
    query = select(VehicleModel).order_by(func.lower(VehicleModel.name))
    if brand_id:
        query = query.where(VehicleModel.brand_id == brand_id)
    rows = (await ctx.db.execute(query)).scalars().all()
    return ok([{"id": str(x.id), "brand_id": str(x.brand_id), "name": x.name, "category": x.category} for x in rows])


@router.post("/catalog/models", status_code=201)
async def add_model(body: ModelIn, ctx: Ctx = Depends(business(*MANAGERS, write=True))):
    if await ctx.db.get(Brand, body.brand_id) is None:
        raise not_found("Brand")
    model = VehicleModel(brand_id=body.brand_id, name=body.name.strip(), category=body.category)
    ctx.db.add(model)
    await _flush_unique(ctx, "A model with that name for this brand")
    ctx.log("MODEL_CREATED", "vehicle_model", model.id, model.name)
    await ctx.db.commit()
    return ok({"id": str(model.id), "brand_id": str(model.brand_id), "name": model.name, "category": model.category})


# ---------- variants ----------

@router.get("/vehicles")
async def vehicles(search: str | None = None, model_id: uuid.UUID | None = None, include_inactive: bool = False,
                   paging: Paging = Depends(), ctx: Ctx = Depends(business(*ALL_ROLES))):
    query = (select(Variant, VehicleModel, Brand).join(VehicleModel, VehicleModel.id == Variant.model_id)
             .join(Brand, Brand.id == VehicleModel.brand_id).where(Variant.deleted_at.is_(None))
             .order_by(func.lower(Brand.name), func.lower(VehicleModel.name), func.lower(Variant.name)))
    if not include_inactive:
        query = query.where(Variant.is_active.is_(True))
    if model_id:
        query = query.where(Variant.model_id == model_id)
    if search:
        term = like(search)
        query = query.where(or_(Variant.name.ilike(term), VehicleModel.name.ilike(term), Brand.name.ilike(term)))
    total = (await ctx.db.execute(select(func.count()).select_from(query.order_by(None).subquery()))).scalar_one()
    rows = (await ctx.db.execute(query.offset((paging.page - 1) * paging.page_size).limit(paging.page_size))).all()
    return ok({"items": [variant_dict(v, mo, b) for v, mo, b in rows], "total": total, "page": paging.page,
               "page_size": paging.page_size, "pages": math.ceil(total / paging.page_size) if total else 0})


async def _variant(ctx: Ctx, variant_id: uuid.UUID) -> Variant:
    v = await ctx.db.get(Variant, variant_id)
    if v is None or v.deleted_at is not None:
        raise not_found("Vehicle")
    return v


@router.get("/vehicles/{variant_id}")
async def vehicle(variant_id: uuid.UUID, ctx: Ctx = Depends(business(*ALL_ROLES))):
    v = await _variant(ctx, variant_id)
    model = await ctx.db.get(VehicleModel, v.model_id)
    return ok(variant_dict(v, model, await ctx.db.get(Brand, model.brand_id)))


@router.post("/vehicles", status_code=201)
async def add_vehicle(body: VariantIn, ctx: Ctx = Depends(business(*MANAGERS, write=True))):
    if await ctx.db.get(VehicleModel, body.model_id) is None:
        raise not_found("Model")
    v = Variant(**body.model_dump())
    v.name = v.name.strip()
    ctx.db.add(v)
    await _flush_unique(ctx, "A variant with that name for this model")
    ctx.log("VEHICLE_CREATED", "variant", v.id, v.name)
    await ctx.db.commit()
    return ok(variant_dict(v))


@router.put("/vehicles/{variant_id}")
async def edit_vehicle(variant_id: uuid.UUID, body: VariantIn, ctx: Ctx = Depends(business(*MANAGERS, write=True))):
    v = await _variant(ctx, variant_id)
    before = variant_dict(v)
    for key, value in body.model_dump().items():
        setattr(v, key, value)
    await _flush_unique(ctx, "A variant with that name for this model")
    after = variant_dict(v)
    changes = {k: [before[k], after[k]] for k in PRICE_FIELDS if before[k] != after[k]}
    ctx.log("VEHICLE_UPDATED", "variant", v.id, v.name, {"price_changes": changes} if changes else None)
    await ctx.db.commit()
    return ok(after)


@router.delete("/vehicles/{variant_id}")
async def remove_vehicle(variant_id: uuid.UUID, ctx: Ctx = Depends(business(OWNER, write=True))):
    v = await _variant(ctx, variant_id)
    v.deleted_at, v.is_active = now(), False
    ctx.log("VEHICLE_REMOVED", "variant", v.id, v.name)
    await ctx.db.commit()
    return ok(None)


# ---------- accessories ----------

async def _accessory_variants(ctx: Ctx, accessory_id) -> list:
    return list((await ctx.db.execute(select(VariantAccessory.variant_id).where(
        VariantAccessory.accessory_id == accessory_id))).scalars())


def accessory_dict(a: Accessory, variant_ids: list) -> dict:
    return {"id": str(a.id), "name": a.name, "price": m(a.price), "is_active": a.is_active,
            "variant_ids": [str(v) for v in variant_ids]}


@router.get("/catalog/accessories")
async def accessories(variant_id: uuid.UUID | None = None, include_inactive: bool = False,
                      ctx: Ctx = Depends(business(*ALL_ROLES))):
    """Switched-off accessories are listed only for managers who ask for them (to switch them back on)."""
    query = select(Accessory).order_by(func.lower(Accessory.name))
    if not (include_inactive and ctx.is_manager):
        query = query.where(Accessory.is_active.is_(True))
    if variant_id:
        query = query.join(VariantAccessory, VariantAccessory.accessory_id == Accessory.id).where(
            VariantAccessory.variant_id == variant_id)
    rows = (await ctx.db.execute(query)).scalars().all()
    return ok([accessory_dict(a, await _accessory_variants(ctx, a.id)) for a in rows])


async def _set_accessory_variants(ctx: Ctx, a: Accessory, variant_ids: list[uuid.UUID]) -> None:
    await ctx.db.execute(VariantAccessory.__table__.delete().where(VariantAccessory.accessory_id == a.id))
    for vid in set(variant_ids):
        await _variant(ctx, vid)
        ctx.db.add(VariantAccessory(variant_id=vid, accessory_id=a.id))


@router.post("/catalog/accessories", status_code=201)
async def add_accessory(body: AccessoryIn, ctx: Ctx = Depends(business(*MANAGERS, write=True))):
    a = Accessory(name=body.name.strip(), price=body.price, is_active=body.is_active)
    ctx.db.add(a)
    await ctx.db.flush()
    await _set_accessory_variants(ctx, a, body.variant_ids)
    ctx.log("ACCESSORY_CREATED", "accessory", a.id, a.name)
    await ctx.db.commit()
    return ok(accessory_dict(a, body.variant_ids))


@router.put("/catalog/accessories/{accessory_id}")
async def edit_accessory(accessory_id: uuid.UUID, body: AccessoryIn,
                         ctx: Ctx = Depends(business(*MANAGERS, write=True))):
    """Quotations already made keep the name and price they were made with."""
    a = await ctx.db.get(Accessory, accessory_id, with_for_update=True)
    if a is None:
        raise not_found("Accessory")
    a.name, a.price, a.is_active = body.name.strip(), body.price, body.is_active
    await _set_accessory_variants(ctx, a, body.variant_ids)
    ctx.log("ACCESSORY_UPDATED", "accessory", a.id, a.name)
    await ctx.db.commit()
    return ok(accessory_dict(a, body.variant_ids))


# ---------- offers ----------

async def _offer_variants(ctx: Ctx, offer_id) -> list:
    return list((await ctx.db.execute(select(OfferVariant.variant_id).where(OfferVariant.offer_id == offer_id)))
                .scalars())


@router.get("/offers")
async def offers(variant_id: uuid.UUID | None = None, active: bool = True, ctx: Ctx = Depends(business(*ALL_ROLES))):
    query = select(Offer).order_by(Offer.valid_to)
    if active:
        today = date.today()
        query = query.where(Offer.is_active.is_(True), Offer.valid_from <= today, Offer.valid_to >= today)
    if variant_id:
        query = query.where(or_(Offer.applies_to_all.is_(True), Offer.id.in_(
            select(OfferVariant.offer_id).where(OfferVariant.variant_id == variant_id))))
    rows = (await ctx.db.execute(query)).scalars().all()
    return ok([offer_dict(o, await _offer_variants(ctx, o.id)) for o in rows])


def _check_offer(body: OfferIn) -> None:
    if body.valid_to < body.valid_from:
        raise AppError("VALIDATION_ERROR", "The offer must end on or after its start date.", 422)
    if body.type == "PERCENTAGE" and body.value > 100:
        raise AppError("VALIDATION_ERROR", "A percentage offer can't be more than 100%.", 422)


async def _set_offer_variants(ctx: Ctx, o: Offer, variant_ids: list[uuid.UUID]) -> None:
    await ctx.db.execute(OfferVariant.__table__.delete().where(OfferVariant.offer_id == o.id))
    for vid in set(variant_ids):
        await _variant(ctx, vid)
        ctx.db.add(OfferVariant(offer_id=o.id, variant_id=vid))


@router.post("/offers", status_code=201)
async def add_offer(body: OfferIn, ctx: Ctx = Depends(business(*MANAGERS, write=True))):
    _check_offer(body)
    o = Offer(**body.model_dump(exclude={"variant_ids"}))
    o.title = body.title.strip()
    ctx.db.add(o)
    await ctx.db.flush()
    await _set_offer_variants(ctx, o, body.variant_ids)
    ctx.log("OFFER_CREATED", "offer", o.id, o.title)
    await ctx.db.commit()
    return ok(offer_dict(o, body.variant_ids))


@router.put("/offers/{offer_id}")
async def edit_offer(offer_id: uuid.UUID, body: OfferIn, ctx: Ctx = Depends(business(*MANAGERS, write=True))):
    """Quotations already made keep the discount they were made with."""
    _check_offer(body)
    o = await ctx.db.get(Offer, offer_id, with_for_update=True)
    if o is None:
        raise not_found("Offer")
    for key, value in body.model_dump(exclude={"variant_ids"}).items():
        setattr(o, key, value)
    o.title = body.title.strip()
    await _set_offer_variants(ctx, o, body.variant_ids)
    ctx.log("OFFER_UPDATED", "offer", o.id, o.title)
    await ctx.db.commit()
    return ok(offer_dict(o, body.variant_ids))


# ---------- inventory ----------

@router.get("/inventory")
async def inventory(variant_id: uuid.UUID | None = None, status: str | None = None, paging: Paging = Depends(),
                    ctx: Ctx = Depends(business(*ALL_ROLES))):
    query = select(InventoryUnit).order_by(InventoryUnit.created_at.desc())
    if variant_id:
        query = query.where(InventoryUnit.variant_id == variant_id)
    if status:
        query = query.where(InventoryUnit.status == status)
    return ok(await paging.run(ctx.db, query, unit_dict))


@router.get("/inventory/summary/{variant_id}")
async def inventory_summary(variant_id: uuid.UUID, ctx: Ctx = Depends(business(*ALL_ROLES))):
    if await ctx.db.get(Variant, variant_id) is None:
        raise not_found("Vehicle")
    rows = dict((await ctx.db.execute(select(InventoryUnit.status, func.count()).where(
        InventoryUnit.variant_id == variant_id).group_by(InventoryUnit.status))).tuples().all())
    return ok({"available": rows.get("AVAILABLE", 0), "reserved": rows.get("RESERVED", 0), "sold": rows.get("SOLD", 0)})


_CLOSED_QUOTATIONS = ("REJECTED", "EXPIRED", "CANCELLED")


async def _check_quotation_for_unit(ctx: Ctx, unit_id: uuid.UUID, quotation_id: uuid.UUID) -> None:
    """A unit can be held for a quotation the caller can see, that is still open and offers this unit's vehicle."""
    from qq.showroom.quotations import _get as get_quotation  # here, not at the top: quotations imports this module's neighbours
    from qq.showroom_db.quotations import QuotationOption

    u = await ctx.db.get(InventoryUnit, unit_id)
    if u is None:
        raise not_found("Unit")
    quote = await get_quotation(ctx, quotation_id)
    if quote.status in _CLOSED_QUOTATIONS:
        raise conflict("That quotation is closed, so a unit can't be held for it.", "QUOTATION_CLOSED")
    offered = (await ctx.db.execute(select(QuotationOption.id).where(
        QuotationOption.quotation_id == quote.id, QuotationOption.variant_id == u.variant_id).limit(1))).first()
    if offered is None:
        raise AppError("QUOTATION_VEHICLE_MISMATCH", "That quotation is for a different vehicle.", 422)


@router.get("/inventory/{unit_id}")
async def unit(unit_id: uuid.UUID, ctx: Ctx = Depends(business(*ALL_ROLES))):
    u = await ctx.db.get(InventoryUnit, unit_id)
    if u is None:
        raise not_found("Unit")
    return ok(unit_dict(u))


@router.post("/inventory", status_code=201)
async def add_unit(body: UnitIn, ctx: Ctx = Depends(business(*MANAGERS, write=True))):
    await _variant(ctx, body.variant_id)
    check_arrival(body.arrived_on)
    u = InventoryUnit(**body.model_dump())
    u.chassis_number = u.chassis_number.strip().upper()
    ctx.db.add(u)
    await _flush_unique(ctx, "A unit with that chassis number")
    ctx.log("INVENTORY_ADDED", "inventory_unit", u.id, u.chassis_number)
    await ctx.db.commit()
    return ok(unit_dict(u))


@router.put("/inventory/{unit_id}")
async def edit_unit(unit_id: uuid.UUID, body: UnitIn, ctx: Ctx = Depends(business(*MANAGERS, write=True))):
    u = await ctx.db.get(InventoryUnit, unit_id, with_for_update=True)
    if u is None:
        raise not_found("Unit")
    if body.variant_id != u.variant_id:  # a unit of a vehicle no longer on sale can still be corrected
        await _variant(ctx, body.variant_id)
    check_arrival(body.arrived_on)
    for key, value in body.model_dump().items():
        setattr(u, key, value)
    u.chassis_number = u.chassis_number.strip().upper()
    await _flush_unique(ctx, "A unit with that chassis number")
    await ctx.db.commit()
    return ok(unit_dict(u))


@router.post("/inventory/{unit_id}/reserve")
async def reserve(unit_id: uuid.UUID, body: ReserveIn, ctx: Ctx = Depends(business(*ALL_ROLES, write=True))):
    """Atomic: only one of several concurrent requests can reserve an available unit."""
    if body.quotation_id is not None:
        await _check_quotation_for_unit(ctx, unit_id, body.quotation_id)
    result = await ctx.db.execute(update(InventoryUnit).where(InventoryUnit.id == unit_id,
                                                              InventoryUnit.status == "AVAILABLE")
                                  .values(status="RESERVED", reserved_at=now(), reserved_by_membership_id=ctx.mid,
                                          reserved_for_quotation_id=body.quotation_id)
                                  .returning(InventoryUnit.id))
    if result.first() is None:
        if await ctx.db.get(InventoryUnit, unit_id) is None:
            raise not_found("Unit")
        raise conflict("This unit isn't available.", "INVENTORY_UNAVAILABLE")
    ctx.log("INVENTORY_RESERVED", "inventory_unit", unit_id)
    await ctx.db.commit()
    return ok(unit_dict(await ctx.db.get(InventoryUnit, unit_id)))


@router.post("/inventory/{unit_id}/release")
async def release(unit_id: uuid.UUID, ctx: Ctx = Depends(business(*ALL_ROLES, write=True))):
    u = await ctx.db.get(InventoryUnit, unit_id, with_for_update=True)
    if u is None:
        raise not_found("Unit")
    if u.status != "RESERVED":
        raise conflict("This unit isn't reserved.")
    if not ctx.is_manager and u.reserved_by_membership_id != ctx.mid:
        raise not_found("Unit")
    u.status, u.reserved_at, u.reserved_by_membership_id, u.reserved_for_quotation_id = "AVAILABLE", None, None, None
    ctx.log("INVENTORY_RELEASED", "inventory_unit", unit_id)
    await ctx.db.commit()
    return ok(unit_dict(u))


@router.post("/inventory/{unit_id}/sell")
async def sell(unit_id: uuid.UUID, ctx: Ctx = Depends(business(*MANAGERS, write=True))):
    """Marks an available or reserved unit sold. Who it was reserved for stays on record."""
    u = await ctx.db.get(InventoryUnit, unit_id, with_for_update=True)
    if u is None:
        raise not_found("Unit")
    if u.status == "SOLD":
        raise conflict("This unit is already sold.")
    u.status, u.sold_at, u.sold_by_membership_id = "SOLD", now(), ctx.mid
    ctx.log("INVENTORY_SOLD", "inventory_unit", unit_id, u.chassis_number)
    await ctx.db.commit()
    return ok(unit_dict(u))


@router.post("/inventory/{unit_id}/unsell")
async def unsell(unit_id: uuid.UUID, ctx: Ctx = Depends(business(*MANAGERS, write=True))):
    """Undoes a unit marked sold by mistake: it is available again."""
    u = await ctx.db.get(InventoryUnit, unit_id, with_for_update=True)
    if u is None:
        raise not_found("Unit")
    if u.status != "SOLD":
        raise conflict("This unit isn't sold.")
    u.status, u.sold_at, u.sold_by_membership_id = "AVAILABLE", None, None
    u.reserved_at, u.reserved_by_membership_id, u.reserved_for_quotation_id = None, None, None
    ctx.log("INVENTORY_SALE_UNDONE", "inventory_unit", unit_id, u.chassis_number)
    await ctx.db.commit()
    return ok(unit_dict(u))
