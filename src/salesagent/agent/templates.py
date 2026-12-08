"""Deterministic utterances (ADR-014) and per-language settings from config/languages.yaml."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml

from salesagent.config import ROOT

LANGUAGES_PATH = ROOT / "config" / "languages.yaml"


@lru_cache
def languages(path: Path = LANGUAGES_PATH) -> dict[str, dict]:
    data = yaml.safe_load(path.read_text())
    for code, cfg in data.items():
        for key in ("affirm", "negate"):
            if not all(isinstance(w, str) for w in cfg[key]):
                raise ValueError(f"{code}.{key} has a non-string word (quote yes/no in YAML)")
    return data


def lang(code: str) -> dict:
    try:
        return languages()[code]
    except KeyError:
        raise KeyError(f"No templates for language {code}; add it to config/languages.yaml") from None


def inr(amount) -> str:
    """Indian digit grouping, whole rupees: 123456 -> 1,23,456."""
    whole = str(int(round(amount)))
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join(groups + [tail])


def opening(code: str, shop: str) -> str:
    return lang(code)["opening"].format(shop=shop)


def readback(code: str, lines: list[dict], total) -> str:
    """`lines`: name, pack, quantity, selling_unit. Built from the cart by code, never by the LLM."""
    cfg = lang(code)
    parts = [cfg["readback_line"].format(product=x["name"], pack=x["pack"], qty=x["quantity"],
                                         unit=cfg["units"][x["selling_unit"]]) for x in lines]
    return cfg["readback"].format(lines="; ".join(parts), total=inr(total))


def closing(code: str, outcome: str, order_value=None) -> str:
    cfg = lang(code)
    if outcome == "ORDER_PLACED" and order_value is not None:
        return cfg["closing_order"].format(value=inr(order_value))
    return cfg["closing"]
