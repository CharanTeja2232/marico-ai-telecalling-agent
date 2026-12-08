"""Live stock: reads, and the locked decrement at order commit."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from salesagent.config import BusinessRules
from salesagent.db import models as m
from salesagent.domain.errors import DomainError


def available(s: Session, distributor_id: str, sku_id: str) -> int:
    units = s.scalar(select(m.DistributorInventory.available_units)
                     .where(m.DistributorInventory.distributor_id == distributor_id,
                            m.DistributorInventory.sku_id == sku_id))
    return int(units or 0)


def status_for(units: int, rules: BusinessRules) -> str:
    if units == 0:
        return "Out of stock"
    return "Low stock" if units <= rules.stock_status.low_stock_max_units else "Available"


def reserve(s: Session, distributor_id: str, quantities: dict[str, int], order_id: uuid.UUID,
            rules: BusinessRules) -> None:
    """Lock the stock rows, re-check, decrement and record movements, inside the caller's
    transaction. Rows are locked in sku_id order so two orders touching the same SKUs
    always queue in the same order and cannot deadlock."""
    rows = {r.sku_id: r for r in s.scalars(
        select(m.DistributorInventory)
        .where(m.DistributorInventory.distributor_id == distributor_id,
               m.DistributorInventory.sku_id.in_(quantities))
        .order_by(m.DistributorInventory.sku_id)
        .with_for_update())}
    short = [{"sku_id": sku, "requested": qty, "available_units": rows[sku].available_units if sku in rows else 0}
             for sku, qty in sorted(quantities.items())
             if sku not in rows or rows[sku].available_units < qty]
    if short:
        raise DomainError("STOCK_CHANGED", "Stock changed since the read-back.", lines=short)
    for sku, qty in quantities.items():
        row = rows[sku]
        row.available_units -= qty
        row.stock_status = status_for(row.available_units, rules)
        s.add(m.InventoryMovement(distributor_id=distributor_id, sku_id=sku, delta=-qty, reason="order",
                                  order_id=order_id))
