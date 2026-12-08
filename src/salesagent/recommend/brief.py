"""Call briefs: everything the agent needs about one retailer, computed before the call.

    python -m salesagent.recommend.brief R022          # print one brief
    python -m salesagent.recommend.brief --all --store # build and store all 100

The brief is a hint for the conversation, never an authority: stock and price are
re-checked live on every cart change and at commit (ADR-005). Only `greeting_context`
may be shown to the agent before identity is confirmed (build-plan §4).
"""

from __future__ import annotations

import argparse
import json
import sys
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from salesagent.config import BusinessRules, business_rules
from salesagent.db import models as m
from salesagent.db.session import session_factory
from salesagent.domain import catalog, sessions
from salesagent.domain.clock import IST
from salesagent.domain.errors import DomainError
from salesagent.languages import CODES, TTS_LANGUAGES
from salesagent.recommend.rules import (
    History,
    ProductInfo,
    apply_placed_orders,
    cross_sell,
    due_reason,
    pack_base,
    suggest_quantity,
    trade_up,
)


def language_reasons(language: str, rules: BusinessRules) -> list[str]:
    if language not in TTS_LANGUAGES:
        return ["NO_VOICE_AVAILABLE"]  # no TTS voice exists: a person must call
    if language not in rules.calling.enabled_languages:
        return ["LANGUAGE_NOT_ENABLED"]  # a voice exists; templates not written yet
    return []


def build_brief(s: Session, retailer_id: str, rules: BusinessRules) -> dict:
    retailer = s.get(m.Retailer, retailer_id)
    if retailer is None:
        raise DomainError("UNKNOWN_RETAILER", f"No retailer {retailer_id}.")  # review T5
    pref = s.get(m.RetailerPreference, retailer_id)
    products = {p.sku_id: ProductInfo(p.sku_id, p.product_name, p.pack_size_label, pack_base(p.pack_qty, p.pack_uom),
                                      p.category, p.billing_price_inr, p.moq_units)
                for p in s.scalars(select(m.Product))}
    stock = dict(s.execute(select(m.DistributorInventory.sku_id, m.DistributorInventory.available_units)
                           .where(m.DistributorInventory.distributor_id == retailer.distributor_id)).all())
    history = [History(h.sku_id, h.last_qty, h.prev_qty, h.avg_monthly_qty, h.days_since_last_order)
               for h in s.scalars(select(m.PurchaseHistory).where(m.PurchaseHistory.retailer_id == retailer_id)
                                  .order_by(m.PurchaseHistory.sku_id))]
    placed = [(sku, qty, at.astimezone(IST).date()) for sku, qty, at in s.execute(
        select(m.OrderItem.sku_id, m.OrderItem.quantity, m.Order.confirmed_at)
        .join(m.Order, m.Order.order_id == m.OrderItem.order_id)
        .where(m.Order.retailer_id == retailer_id, m.Order.status != "REJECTED"))]
    history = apply_placed_orders(history, placed, rules.as_of_date)

    reasons = sessions.not_callable_reasons(s, retailer_id) + language_reasons(pref.preferred_language, rules)
    due, unavailable = [], []
    for h in history:
        p, units = products[h.sku_id], stock.get(h.sku_id, 0)
        reason = due_reason(h, pref.purchase_frequency_days, rules)
        if units < p.moq:
            unavailable.append({"sku_id": p.sku_id, "name": p.name, "pack": p.pack, "due": reason is not None,
                                "alternatives": catalog.alternatives(s, retailer.distributor_id, p.sku_id,
                                                                     rules.substitutes.order)})
            continue
        if reason is None:
            continue
        sug = suggest_quantity(h, purchase_frequency_days=pref.purchase_frequency_days, moq=p.moq,
                               available_units=units, rules=rules)
        if sug.status != "suggest":
            continue
        due.append({"sku_id": p.sku_id, "name": p.name, "pack": p.pack, "last_qty": h.last_qty,
                    "prev_qty": h.prev_qty, "avg_monthly_qty": h.avg_monthly_qty,
                    "days_since_last_order": h.days_since_last_order, "suggested_qty": sug.quantity,
                    "value_inr": str(p.price * sug.quantity), "available_units": units, "reason": reason,
                    "note": sug.note})
    due.sort(key=lambda d: (-Decimal(d["value_inr"]), d["sku_id"]))
    pitch, also_due = due[:rules.due.max_items_pitched], due[rules.due.max_items_pitched:]
    pitched_value = sum((Decimal(d["value_inr"]) for d in pitch), Decimal(0))
    typical = pref.typical_order_value_inr

    return {
        "retailer_id": retailer_id,
        "as_of_date": rules.as_of_date.isoformat(),
        "rules_version": rules.rules_version,
        "eligibility": {"callable": not reasons, "reasons": reasons},
        "language": CODES.get(pref.preferred_language, pref.preferred_language),
        "greeting_context": {"retailer_name": retailer.name, "city": retailer.city},
        "calling_window": [pref.window_start.strftime("%H:%M"), pref.window_end.strftime("%H:%M")],
        "placed_through_agent": [{"sku_id": sku, "quantity": qty, "date": day.isoformat()}
                                 for sku, qty, day in sorted(placed, key=lambda p: (p[2], p[0]))],
        "pitch": pitch,
        "also_due": also_due,
        "unavailable_regulars": unavailable,
        "cross_sell": cross_sell(workbook_flag=pref.cross_sell_flag, history=history, products=products,
                                 stock=stock, rules=rules),
        "trade_up": trade_up(history, products, stock, rules),
        "typical_order_value_inr": str(typical),
        # How hard the pitch pushes relative to this retailer's usual basket. Informational: the
        # agent offers, the retailer decides quantities (R022: pitch is 6.6x the typical order).
        "pitched_value_inr": str(pitched_value),
        "pitch_vs_typical": round(float(pitched_value / typical), 1) if typical else None,
        "priority_inr": str(sum((Decimal(d["value_inr"]) for d in due), Decimal(0))),
    }


def store_brief(s: Session, brief: dict) -> m.CallBrief:
    row = m.CallBrief(retailer_id=brief["retailer_id"], as_of_date=brief["as_of_date"],
                      rules_version=brief["rules_version"], payload=brief)
    s.add(row)
    s.flush()
    return row


def build_all(s: Session, rules: BusinessRules) -> list[dict]:
    ids = s.scalars(select(m.Retailer.retailer_id).order_by(m.Retailer.retailer_id))
    return [build_brief(s, rid, rules) for rid in ids]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("retailer_id", nargs="?")
    ap.add_argument("--all", action="store_true", help="build a brief for every retailer")
    ap.add_argument("--store", action="store_true", help="save the briefs in call_briefs")
    args = ap.parse_args(argv)
    if not args.all and not args.retailer_id:
        ap.error("give a retailer id or --all")
    rules = business_rules()
    try:
        with session_factory().begin() as s:
            briefs = build_all(s, rules) if args.all else [build_brief(s, args.retailer_id, rules)]
            if args.store:
                for b in briefs:
                    store_brief(s, b)
    except DomainError as e:
        print(f"error: {e.message}", file=sys.stderr)
        return 2
    if args.all:
        callable_ = [b for b in briefs if b["eligibility"]["callable"]]
        print(f"{len(briefs)} briefs{' stored' if args.store else ''}; {len(callable_)} callable by the AI; "
              f"{sum(1 for b in callable_ if b['pitch'])} of those have something due")
    else:
        print(json.dumps(briefs[0], indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
