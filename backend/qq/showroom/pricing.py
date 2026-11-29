"""Quotation arithmetic. All totals are computed here, on the server; anything the client sends is ignored.

For each vehicle option:
    on-road  = ex-showroom + insurance + RTO + other charges + accessories + custom items
    discount = offer + government discount + company discount   (percentages are of the ex-showroom price)
    final    = on-road - discount
Total discount may not exceed the ex-showroom price.
"""
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from qq.errors import AppError

CENT = Decimal("0.01")


def q(value) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Discount:
    type: str = "AMOUNT"  # AMOUNT | PERCENTAGE
    value: Decimal = Decimal("0")

    def amount(self, base: Decimal) -> Decimal:
        if self.value < 0:
            raise AppError("INVALID_DISCOUNT", "Discounts can't be negative.", 422)
        if self.type == "PERCENTAGE":
            if self.value > 100:
                raise AppError("INVALID_DISCOUNT", "A percentage discount can't be more than 100%.", 422)
            return q(base * self.value / 100)
        return q(self.value)


@dataclass
class PricedOption:
    ex_showroom_price: Decimal
    insurance_price: Decimal
    rto_price: Decimal
    other_charges: Decimal
    accessories: list[tuple[object, str, Decimal]] = field(default_factory=list)  # (accessory id, label, price)
    custom_items: list[tuple[str, Decimal]] = field(default_factory=list)
    offer_discount: Decimal = Decimal("0")
    government: Discount = field(default_factory=Discount)
    company: Discount = field(default_factory=Discount)

    @property
    def accessories_total(self) -> Decimal:
        return q(sum((p for _, _, p in self.accessories), Decimal("0")))

    @property
    def custom_items_total(self) -> Decimal:
        return q(sum((a for _, a in self.custom_items), Decimal("0")))

    @property
    def on_road_price(self) -> Decimal:
        return q(self.ex_showroom_price + self.insurance_price + self.rto_price + self.other_charges
                 + self.accessories_total + self.custom_items_total)

    @property
    def government_discount(self) -> Decimal:
        return self.government.amount(self.ex_showroom_price)

    @property
    def company_discount(self) -> Decimal:
        return self.company.amount(self.ex_showroom_price)

    @property
    def total_discount(self) -> Decimal:
        return q(self.offer_discount + self.government_discount + self.company_discount)

    @property
    def final_price(self) -> Decimal:
        return q(self.on_road_price - self.total_discount)

    def check(self) -> None:
        if self.total_discount > self.ex_showroom_price:
            raise AppError("DISCOUNT_TOO_LARGE", "Total discounts can't exceed the ex-showroom price.", 422,
                           {"total_discount": str(self.total_discount),
                            "ex_showroom_price": str(self.ex_showroom_price)})


def offer_amount(offer_type: str, value: Decimal, ex_showroom: Decimal) -> Decimal:
    return Discount(offer_type, value).amount(ex_showroom)
