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


def mentioned_products(text: str | None) -> set[str]:
    """Products the text names, by the spellings in config/product_aliases.yaml, longest match
    first: in "Parachute Hair Cream" the hair cream claims "parachute", so it is not also the
    coconut oil (Phase 5 baseline: a phantom re-offer and a consent hole)."""
    if not text:
        return set()
    lowered = text.lower()
    candidates = sorted(((alias.lower(), name) for name, aliases in product_aliases().items()
                         for alias in [name, *aliases]), key=lambda x: -len(x[0]))
    taken: list[tuple[int, int]] = []
    found: set[str] = set()
    for alias, name in candidates:
        start = lowered.find(alias)
        while start != -1:
            end = start + len(alias)
            if not any(start < b and a < end for a, b in taken):
                taken.append((start, end))
                found.add(name)
            start = lowered.find(alias, end)
    return found


def mentions_product(text: str | None, product_name: str) -> bool:
    """Does this text name the product (any spelling in config/product_aliases.yaml)?"""
    return product_name in mentioned_products(text)


# Pack sizes as people say them: "500 ml", "पाँच लीटर", "1kg", "ఐదు లీటర్". A bare "5" is a count, not a pack.
PACK_UNITS = {"ml": "ml", "एमएल": "ml", "litre": "l", "liter": "l", "litres": "l", "liters": "l", "ltr": "l", "l": "l",
              "लीटर": "l", "లీటర్": "l", "లీటర్లు": "l", "kg": "kg", "kilo": "kg", "किलो": "kg", "కిలో": "kg", "g": "g",
              "gm": "g", "gram": "g", "grams": "g", "ग्राम": "g", "గ్రాములు": "g", "గ్రాము": "g"}


# Fractions of a litre or kilo as people say them (live A0, 2026-12-09: "half liter" was not understood).
FRACTION_WORDS = {"half": 0.5, "आधा": 0.5, "आधे": 0.5, "आधी": 0.5, "aadha": 0.5, "adha": 0.5, "aadhe": 0.5,
                  "adhe": 0.5, "అర": 0.5, "ara": 0.5, "quarter": 0.25, "पाव": 0.25, "pav": 0.25, "paav": 0.25,
                  "डेढ़": 1.5, "dedh": 1.5, "ढाई": 2.5, "dhai": 2.5, "½": 0.5, "¼": 0.25}
_BASE = {"l": ("ml", 1000), "ml": ("ml", 1), "kg": ("g", 1000), "g": ("g", 1)}


def _canonical(size: float, unit: str) -> tuple[float, str]:
    """Sizes compared on one scale: 0.5 l, half a litre and 500 ml are all (500, 'ml'); 1 kg is (1000, 'g')."""
    base, factor = _BASE[unit]
    return round(size * factor, 3), base


def pack_key(label: str) -> tuple[float, str] | None:
    """'500 ml' -> (500, 'ml'); '1 litre' -> (1000, 'ml'): the canonical size, as pack_mentions gives it."""
    found = pack_mentions(label)
    return next(iter(found)) if len(found) == 1 else None


def _size_before(toks: list[str], i: int) -> list[float]:
    """The size said just before the unit word at toks[i]: a fraction word ("half", "आधा", "అర", "half a"),
    a written fraction ("1/2", "½", ".5"), or a number in digits or words ("500", "पाँच", "ek")."""
    from salesagent.agent.numbers import numbers_in  # local import: numbers sits in the agent package

    prev = toks[i - 1]
    if prev in ("a", "an") and i >= 2 and toks[i - 2] in FRACTION_WORDS:  # "half a litre"
        return [FRACTION_WORDS[toks[i - 2]]]
    if prev in FRACTION_WORDS:
        return [FRACTION_WORDS[prev]]
    if re.fullmatch(r"\d+/\d+", prev):
        a, b = prev.split("/")
        return [int(a) / int(b)] if int(b) else []
    if re.fullmatch(r"\d*\.\d+", prev):
        return [float(prev)]
    return [float(n) for n in numbers_in(f"{prev} litre")]  # a unit word after it makes "ek"/"do" count


def pack_mentions(text: str | None) -> set[tuple[float, str]]:
    """Every pack size said in the text, canonical (see _canonical): "half liter", "आधा लीटर", "అర లీటర్",
    "0.5 L" and "500 ml" all give (500, 'ml'). A bare number is a count, not a pack."""
    toks = re.findall(r"\d+/\d+|\d*\.\d+|\d+|[½¼]|[ऀ-ॣ०-ॿ]+|[ఀ-౿]+|[^\W\d_]+", (text or "").lower())
    out = set()
    for i, tok in enumerate(toks):
        unit = PACK_UNITS.get(tok)
        if unit and i:
            out |= {_canonical(n, unit) for n in _size_before(toks, i) if n > 0}
    return out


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
