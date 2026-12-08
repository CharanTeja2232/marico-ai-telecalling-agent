"""Order commit: the one place money changes hands, so it is one transaction.

Steps, all inside the caller's transaction (any DomainError rolls back everything):
1. Advisory lock on the idempotency key, so concurrent commits of the same cart version
   queue instead of racing; then return the existing order if the key was already used.
2. Re-check prices against the read-back the retailer agreed to (PRICE_CHANGED).
3. Insert the order with oms_status PENDING: the order row is the OMS outbox (ADR-010).
4. Lock, re-check and decrement stock, with movements (STOCK_CHANGED).
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from salesagent.config import BusinessRules
from salesagent.db import models as m
from salesagent.domain import inventory
from salesagent.domain.cart import Cart
from salesagent.domain.errors import DomainError


def idempotency_key(session_id: uuid.UUID, cart_version: int) -> str:
    return f"{session_id}:{cart_version}"


def commit_order(s: Session, *, session_id: uuid.UUID, cart: Cart, agreed_prices: dict[str, Decimal],
                 confirmation_text: str, language: str, rules: BusinessRules, now: dt.datetime) -> m.Order:
    """Commit the confirmed cart. `agreed_prices` are the unit prices stated in the read-back;
    `now` is business time. Calling again with the same session and cart version returns the
    same order."""
    key = idempotency_key(session_id, cart.version)
    s.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))
    existing = s.scalar(select(m.Order).where(m.Order.idempotency_key == key))
    if existing is not None:
        return existing
    if not cart.lines:
        raise DomainError("EMPTY_CART", "Nothing to order.")

    call = s.get(m.CallSession, session_id)
    if call is None:
        raise DomainError("UNKNOWN_SESSION", f"No call session {session_id}.")
    if call.stage == "ENDED":
        # Checked after the idempotency lookup, so retrying an order committed before the call
        # ended still returns it; a new order on a finished call is refused (review S7).
        raise DomainError("SESSION_ENDED", "The call has ended; no new order can be placed on it.")
    retailer = s.get(m.Retailer, call.retailer_id)

    products = {p.sku_id: p for p in s.scalars(select(m.Product).where(m.Product.sku_id.in_(cart.lines)))}
    changed = [{"sku_id": sku, "agreed_inr": str(agreed_prices.get(sku)), "now_inr": str(p.billing_price_inr)}
               for sku, p in sorted(products.items()) if agreed_prices.get(sku) != p.billing_price_inr]
    if changed:
        raise DomainError("PRICE_CHANGED", "Price changed since the read-back; read back again.", lines=changed)

    order_id = uuid.uuid4()
    items = []
    for line_no, (sku, line) in enumerate(sorted(cart.lines.items()), start=1):
        price = products[sku].billing_price_inr
        items.append(m.OrderItem(order_id=order_id, line_no=line_no, sku_id=sku, quantity=line.quantity,
                                 selling_unit=products[sku].selling_unit, unit_price_inr=price,
                                 line_value_inr=price * line.quantity))
    total = sum((i.line_value_inr for i in items), Decimal("0"))
    order = m.Order(order_id=order_id, session_id=session_id, retailer_id=retailer.retailer_id,
                    distributor_id=retailer.distributor_id, idempotency_key=key, cart_version=cart.version,
                    order_value_inr=total, confirmation_text=confirmation_text, language=language,
                    oms_status="PENDING", confirmed_at=now)
    s.add(order)
    s.add_all(items)
    s.flush()  # movements reference the order
    inventory.reserve(s, retailer.distributor_id, {i.sku_id: i.quantity for i in items}, order_id, rules)
    order.oms_payload = oms_payload(order, items)
    s.flush()
    return order


def oms_payload(order: m.Order, items: list[m.OrderItem]) -> dict:
    """The structured order record a distributor order-management system receives."""
    return {
        "order_id": str(order.order_id),
        "idempotency_key": order.idempotency_key,
        "source": "ai_voice_agent",
        "retailer_id": order.retailer_id,
        "distributor_id": order.distributor_id,
        "currency": "INR",
        "order_value": str(order.order_value_inr),
        "lines": [{"line_no": i.line_no, "sku_id": i.sku_id, "quantity": i.quantity, "unit": i.selling_unit,
                   "unit_price": str(i.unit_price_inr), "line_value": str(i.line_value_inr)} for i in items],
        "confirmation": {"status": "CONFIRMED_BY_RETAILER", "language": order.language,
                         "retailer_words": order.confirmation_text},
    }
