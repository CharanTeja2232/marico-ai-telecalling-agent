"""Recommendation rules (build-plan §9). Pure functions over plain data: no database.

Every suggestion carries a human-readable reason, so a brief can be reviewed before a
call and the agent can say *why* it suggests something.
"""

from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass
from decimal import Decimal

from salesagent.config import BusinessRules

# How to read the workbook's Cross_Sell_Opportunity flag. The flag is trusted only when the
# retailer's history agrees (data-quality finding 6: it often contradicts purchases).
FLAG_CROSS_SELL = {
    "Saffola Oats cross-sell": ["P009", "P010", "P011"],
    "Livon / Set Wet personal care cross-sell": ["P013", "P012", "P014", "P015"],
}


# Pack sizes compared in base units, so "1 litre" (1 l) is bigger than "500 ml" (review T1).
BASE_UNITS = {"ml": Decimal(1), "l": Decimal(1000), "g": Decimal(1), "kg": Decimal(1000)}


def pack_base(qty: Decimal, uom: str) -> Decimal:
    """Pack size in ml or g."""
    return Decimal(qty) * BASE_UNITS[uom]


@dataclass(frozen=True)
class ProductInfo:
    sku_id: str
    name: str
    pack: str
    pack_base: Decimal  # size in ml or g, from pack_base()
    category: str
    price: Decimal
    moq: int


@dataclass(frozen=True)
class History:
    sku_id: str
    last_qty: int
    prev_qty: int
    avg_monthly_qty: int
    days_since_last_order: int


@dataclass(frozen=True)
class Suggestion:
    quantity: int
    status: str  # "suggest" | "not_needed" | "unavailable"
    note: str = ""


# --------------------------------------------------------------------------- history


def apply_placed_orders(history: list[History], placed: list[tuple[str, int, dt.date]],
                        as_of: dt.date) -> list[History]:
    """Orders taken through the system are newer than the workbook snapshot: each becomes the
    SKU's last order, so what was just ordered stops being due (review T2). The monthly
    average is kept; a SKU never bought before gets no average (falls back to frequency)."""
    by_sku = {h.sku_id: h for h in history}
    for sku, qty, day in sorted(placed, key=lambda p: p[2]):
        old = by_sku.get(sku)
        by_sku[sku] = History(sku, qty, old.last_qty if old else 0, old.avg_monthly_qty if old else 0,
                              max(0, (as_of - day).days))
    return [by_sku[k] for k in sorted(by_sku)]


# --------------------------------------------------------------------------- replenishment


def days_of_cover(h: History) -> float | None:
    """How long the last order lasts at the average rate. None when there is no average."""
    if h.avg_monthly_qty <= 0:
        return None
    return h.last_qty / (h.avg_monthly_qty / 30)


def due_reason(h: History, purchase_frequency_days: int, rules: BusinessRules) -> str | None:
    """Why this SKU is due now, or None if it is not."""
    cover = days_of_cover(h)
    if cover is None:  # zero or missing average: fall back to the retailer's ordering rhythm
        if h.days_since_last_order >= purchase_frequency_days:
            return (f"No monthly average; last ordered {h.days_since_last_order} days ago and they usually order "
                    f"every {purchase_frequency_days} days")
        return None
    if h.days_since_last_order >= rules.due.cover_ratio * cover:
        return f"Last ordered {h.days_since_last_order} days ago; that order lasts about {round(cover)} days"
    return None


def suggest_quantity(h: History, *, purchase_frequency_days: int, moq: int, available_units: int,
                     rules: BusinessRules, reported_shelf_stock: int | None = None) -> Suggestion:
    """Enough to last until the next usual order, capped so we never push far above what they
    normally buy. Then: minus what they say is on the shelf, at least MOQ, at most live stock."""
    if h.avg_monthly_qty > 0:
        need = math.ceil(h.avg_monthly_qty * purchase_frequency_days / 30)
        biggest_recent = max(h.last_qty, h.prev_qty)
        if biggest_recent > 0:
            need = min(need, math.ceil(rules.quantity.cap_multiplier * biggest_recent))
    else:
        need = h.last_qty if h.last_qty > 0 else moq
    note = ""
    if reported_shelf_stock is not None:
        if reported_shelf_stock < 0:
            raise ValueError("reported_shelf_stock must be >= 0")
        need = max(0, need - reported_shelf_stock)
        note = f"{reported_shelf_stock} still on the shelf"
    if need <= 0:
        return Suggestion(0, "not_needed", note or "nothing needed")
    if available_units < moq:
        return Suggestion(0, "unavailable", f"only {available_units} in stock, minimum order {moq}")
    qty = max(need, moq)
    if qty > available_units:
        return Suggestion(available_units, "suggest", f"capped at the {available_units} in stock")
    return Suggestion(qty, "suggest", note)


# --------------------------------------------------------------------------- upsell and cross-sell


def trade_up(history: list[History], products: dict[str, ProductInfo], stock: dict[str, int],
             rules: BusinessRules) -> dict | None:
    """A bigger pack of something they buy a lot of, if it is in stock and they don't already
    buy it (e.g. Parachute 200 ml -> 500 ml)."""
    bought = {h.sku_id for h in history}
    best = None
    for h in sorted(history, key=lambda x: -x.avg_monthly_qty):
        if h.avg_monthly_qty < rules.upsell.trade_up_min_monthly_qty:
            break
        small = products[h.sku_id]
        bigger = [p for p in products.values()
                  if p.name == small.name and p.pack_base > small.pack_base and p.sku_id not in bought
                  and stock.get(p.sku_id, 0) >= p.moq]
        if bigger:
            target = min(bigger, key=lambda p: p.pack_base)  # the next size up
            best = {"from_sku": small.sku_id, "sku_id": target.sku_id, "name": target.name, "pack": target.pack,
                    "reason": f"Buys about {h.avg_monthly_qty} x {small.pack} a month; the {target.pack} pack is "
                              f"in stock"}
            break
    return best


def cross_sell(*, workbook_flag: str, history: list[History], products: dict[str, ProductInfo],
               stock: dict[str, int], rules: BusinessRules) -> dict | None:
    """One product they have never bought. The workbook flag is used only if history agrees;
    otherwise the category adjacency in config picks, starting from what they spend most on."""
    bought_skus = {h.sku_id for h in history}
    bought_names = {products[s].name for s in bought_skus}

    def first_available(skus: list[str]) -> ProductInfo | None:
        for sku in skus:
            p = products.get(sku)
            if p and p.name not in bought_names and stock.get(sku, 0) >= max(p.moq, 1):
                return p
        return None

    flag_skus = FLAG_CROSS_SELL.get(workbook_flag)
    if flag_skus and not (bought_skus & set(flag_skus)):
        pick = first_available(flag_skus)
        if pick:
            return _offer(pick, f"Never bought {pick.name}; flagged as a cross-sell opportunity", "workbook_flag",
                          rules)

    spend: dict[str, Decimal] = {}
    for h in history:
        p = products[h.sku_id]
        spend[p.category] = spend.get(p.category, Decimal(0)) + p.price * h.avg_monthly_qty
    for category in sorted(spend, key=lambda c: -spend[c]):
        pick = first_available(rules.cross_sell.adjacency.get(category, []))
        if pick:
            return _offer(pick, f"Buys {category.lower()} regularly but has never bought {pick.name}",
                          "category_adjacency", rules)
    return None


def _offer(p: ProductInfo, reason: str, source: str, rules: BusinessRules) -> dict:
    return {"sku_id": p.sku_id, "name": p.name, "pack": p.pack, "suggested_qty": max(rules.cross_sell.starter_qty,
                                                                                       p.moq),
            "reason": reason, "source": source}
