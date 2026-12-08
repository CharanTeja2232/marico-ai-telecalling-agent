"""The cart: versioned, absolute quantities, validated against live stock.

`set_item` sets a line to an absolute quantity (0 removes it). Absolute rather than
"add N" makes a retried tool call harmless and makes "15, no, 20" a single update.
Every change bumps `version`; a read-back and a confirmation are tied to one version,
so any change after the read-back invalidates it (build-plan §7).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from decimal import Decimal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from salesagent.config import BusinessRules
from salesagent.db import models as m
from salesagent.domain import catalog, inventory
from salesagent.domain.errors import DomainError


class CartLine(BaseModel):
    sku_id: str
    quantity: int
    unit_said: str = ""
    raw_phrase: str = ""


class Cart(BaseModel):
    version: int = 0
    lines: dict[str, CartLine] = Field(default_factory=dict)


# --------------------------------------------------------------------------- pure rules


def validate_quantity(product: m.Product, quantity: object, available_units: int) -> int:
    """Whole selling units, at least MOQ, within live stock. Never rounds a retailer's order."""
    if isinstance(quantity, bool) or not isinstance(quantity, int | float | Decimal):
        raise DomainError("INVALID_QUANTITY", "Quantity must be a whole number of units.")
    if not isinstance(quantity, int) and not math.isfinite(quantity):  # inf/nan used to crash (review S8)
        raise DomainError("INVALID_QUANTITY", "Quantity must be a whole number of units.")
    if quantity != math.floor(quantity) or quantity < 0:
        raise DomainError("INVALID_QUANTITY",
                          f"Quantity must be a whole number of {product.selling_unit}s; ask the retailer.",
                          selling_unit=product.selling_unit)
    qty = int(quantity)
    if qty == 0:
        return 0
    if qty < product.moq_units:
        raise DomainError("INVALID_QUANTITY", f"Minimum order is {product.moq_units}.", moq_units=product.moq_units)
    if available_units == 0:
        raise DomainError("OUT_OF_STOCK", f"{product.product_name} {product.pack_size_label} is out of stock.")
    if qty > available_units:
        raise DomainError("EXCEEDS_STOCK", f"Only {available_units} available.", available_units=available_units)
    return qty


def reconfirm_threshold(avg_monthly_qty: int | None, rules: BusinessRules) -> float:
    """Quantities above this need the retailer to restate them (build-plan §7b)."""
    if not avg_monthly_qty or avg_monthly_qty <= 0:
        return float(rules.quantity.reconfirm_default_qty)
    return rules.quantity.reconfirm_multiplier * avg_monthly_qty


# --------------------------------------------------------------------------- services


def set_item(s: Session, cart: Cart, *, distributor_id: str, sku_id: str, quantity: object, unit_said: str = "",
             raw_phrase: str = "", retailer_words: str | None = None, substitutes_order: list[str] | None = None
             ) -> CartLine | None:
    """Validate against live data and update the cart in place. Returns the line, or None if removed."""
    product = catalog.get_product(s, sku_id)
    available = inventory.available(s, distributor_id, sku_id)
    try:
        if quantity != 0:
            catalog.check_unit(product, unit_said, retailer_words)
        qty = validate_quantity(product, quantity, available)
    except DomainError as e:
        if e.code == "OUT_OF_STOCK" and substitutes_order:
            e.hints["alternatives"] = catalog.alternatives(s, distributor_id, sku_id, substitutes_order)
        raise
    if qty == 0:
        removed = cart.lines.pop(sku_id, None)
        if removed is not None:
            cart.version += 1
        return None
    line = CartLine(sku_id=sku_id, quantity=qty, unit_said=unit_said, raw_phrase=raw_phrase)
    cart.lines[sku_id] = line
    cart.version += 1
    return line


@dataclass
class QuoteLine:
    sku_id: str
    name: str
    pack: str
    quantity: int
    selling_unit: str
    unit_price_inr: Decimal
    line_value_inr: Decimal
    available_units: int


@dataclass
class Quote:
    """The cart priced and checked against live data: what a read-back states."""

    cart_version: int
    lines: list[QuoteLine]
    total_inr: Decimal
    issues: list[dict] = field(default_factory=list)

    @property
    def prices(self) -> dict[str, Decimal]:
        return {line.sku_id: line.unit_price_inr for line in self.lines}


def quote(s: Session, cart: Cart, distributor_id: str) -> Quote:
    """Price every line at the live billing price (never MRP) and flag lines no longer valid."""
    if not cart.lines:
        raise DomainError("EMPTY_CART", "Nothing has been ordered yet.")
    products = {p.sku_id: p for p in s.scalars(select(m.Product).where(m.Product.sku_id.in_(cart.lines)))}
    lines, issues = [], []
    for sku_id, line in sorted(cart.lines.items()):
        p = products[sku_id]
        units = inventory.available(s, distributor_id, sku_id)
        if line.quantity > units:
            issues.append({"sku_id": sku_id, "issue": "EXCEEDS_STOCK", "available_units": units})
        value = p.billing_price_inr * line.quantity
        lines.append(QuoteLine(sku_id, p.product_name, p.pack_size_label, line.quantity, p.selling_unit,
                               p.billing_price_inr, value, units))
    return Quote(cart.version, lines, sum((x.line_value_inr for x in lines), Decimal("0")), issues)
