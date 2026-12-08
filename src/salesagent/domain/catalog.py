"""Products, selling units and substitutes."""

from __future__ import annotations

import re
from functools import lru_cache

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from salesagent.config import ROOT
from salesagent.db import models as m
from salesagent.domain.errors import DomainError

# Count words just count selling units, whatever the pack ("Saffola Gold के 10 पीस" = 10 packs),
# in English, Hindi and Telugu.
COUNT_WORDS = {"piece", "pieces", "pc", "pcs", "bottle", "bottles", "packet", "packets", "pack", "packs", "unit",
               "units", "jar", "jars", "can", "cans", "tin", "tins", "pouch", "pouches", "sachet", "sachets", "nag",
               "पीस", "बोतल", "पैकेट", "पैक", "नग", "जार", "पाउच", "सैशे",
               "పీస్", "పీసులు", "బాటిల్", "ప్యాకెట్", "ప్యాక్", "నగ", "సాషే"}
# Measure words hide a conversion unless the pack is exactly one of that measure:
# "10 litre" of a 1-litre pack is 10 packs; of a 5-litre pack it is 2, which we never assume.
LITRE_WORDS = {"litre", "litres", "liter", "liters", "l", "ltr", "लीटर", "లీటర్"}
MEASURE_ALLOWED = {"1-litre pack": LITRE_WORDS}


def normalise_unit(unit: str) -> str:
    """'5 litre pack', '5-Litre  Pack' and '5-litre pack' are the same unit (Phase 4 real-LLM run)."""
    return re.sub(r"[-\s]+", " ", (unit or "").strip().lower())


def accepted_units(selling_unit: str) -> set[str]:
    words = COUNT_WORDS | MEASURE_ALLOWED.get(selling_unit, set()) | {selling_unit}
    return {normalise_unit(w) for w in words}
# Containers with no conversion factor in the data: always ask, never guess (CS07).
NO_CONVERSION_UNITS = {"box", "boxes", "peti", "carton", "cartons", "case", "cases", "crate", "crates",
                       "डब्बा", "बॉक्स", "पेटी", "कार्टन", "బాక్స్", "పెట్టె"}


@lru_cache
def product_aliases() -> dict[str, list[str]]:
    return yaml.safe_load((ROOT / "config" / "product_aliases.yaml").read_text())


def mentions_product(text: str | None, product_name: str) -> bool:
    """Does this text name the product (any spelling in config/product_aliases.yaml)?"""
    if not text:
        return False
    lowered = text.lower()
    return any(alias.lower() in lowered for alias in product_aliases().get(product_name, [product_name]))


def get_product(s: Session, sku_id: str) -> m.Product:
    product = s.get(m.Product, sku_id)
    if product is None:
        raise DomainError("UNKNOWN_SKU", f"No product {sku_id}.")
    return product


def no_conversion_unit_in(text: str | None) -> str | None:
    """The first box/peti/carton-style word in the retailer's own words, if any."""
    if not text:
        return None
    lowered = text.lower()
    return next((w for w in NO_CONVERSION_UNITS if re.search(rf"(?<!\w){re.escape(w)}(?!\w)", lowered)), None)


def check_unit(product: m.Product, unit_said: str | None, retailer_words: str | None = None) -> None:
    """Refuse units that need a conversion we don't have, judging both the LLM's `unit`
    argument and the retailer's own words (Phase 0: the model logged '2 boxes' as pieces 9/9)."""
    heard = no_conversion_unit_in(retailer_words)
    unit = normalise_unit(unit_said)
    if heard or unit in NO_CONVERSION_UNITS:
        raise DomainError("UNIT_CONVERSION_UNKNOWN",
                          f"There is no conversion from '{heard or unit}' to {product.selling_unit}. "
                          f"Ask how many {product.selling_unit}s.", selling_unit=product.selling_unit)
    if unit and unit.replace(" ", "") == normalise_unit(product.pack_size_label).replace(" ", ""):
        return  # the pack size, e.g. "500 ml": "3 of the 500 ml" is 3 units; no conversion implied
    if unit and unit not in accepted_units(product.selling_unit):
        raise DomainError("UNIT_MISMATCH",
                          f"{product.product_name} {product.pack_size_label} is sold per {product.selling_unit}. "
                          f"Ask how many {product.selling_unit}s.", selling_unit=product.selling_unit)


def alternatives(s: Session, distributor_id: str, sku_id: str, order: list[str], limit: int = 3) -> list[dict]:
    """In-stock substitutes in the configured preference order: the same product in another
    pack first, then products of the same category."""
    product = get_product(s, sku_id)
    rows = s.execute(
        select(m.Product, m.DistributorInventory.available_units)
        .join(m.DistributorInventory, m.DistributorInventory.sku_id == m.Product.sku_id)
        .where(m.DistributorInventory.distributor_id == distributor_id, m.DistributorInventory.available_units > 0,
               m.Product.sku_id != sku_id)
        .order_by(m.Product.sku_id)
    ).all()
    tiers = {
        "same_product_other_pack": lambda p: p.product_name == product.product_name,
        "same_category_marico": lambda p: p.category == product.category and p.product_name != product.product_name,
    }
    picked: list[dict] = []
    for tier in order:
        for p, units in rows:
            if tiers[tier](p) and p.sku_id not in {x["sku_id"] for x in picked}:
                picked.append({"sku_id": p.sku_id, "name": p.product_name, "pack": p.pack_size_label,
                               "available_units": units, "why": tier})
    return picked[:limit]
