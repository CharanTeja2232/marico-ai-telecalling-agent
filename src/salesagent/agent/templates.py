"""Deterministic utterances (ADR-014) and per-language settings from config/languages.yaml."""

from __future__ import annotations

import datetime as dt
from functools import lru_cache
from pathlib import Path

import yaml

from salesagent.config import ROOT
from salesagent.domain.clock import IST

LANGUAGES_PATH = ROOT / "config" / "languages.yaml"


@lru_cache
def languages(path: Path = LANGUAGES_PATH) -> dict[str, dict]:
    data = yaml.safe_load(path.read_text())
    for code, cfg in data.items():
        for key in ("affirm", "negate", "nothing_else", "decline", "decline_all", "dnc_permanent", "dnc_again",
                    "callback_decline", "person_words", "contact_words", "defect_words", "delivery_words"):
            if not all(isinstance(w, str) for w in cfg[key]):
                raise ValueError(f"{code}.{key} has a non-string word (quote yes/no in YAML)")
    return data


def words(key: str) -> list[str]:
    """A phrase list from every configured language: retailers mix languages mid-sentence."""
    return [w for cfg in languages().values() for w in cfg[key]]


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
    if outcome == "DO_NOT_CALL":
        return cfg["closing_dnc"]
    return cfg["closing"]


def say(code: str, key: str, **values) -> str:
    """A backend-authorised sentence (ADR-016): closings and acknowledgements spoken by code."""
    return lang(code)[key].format(**values)


def when(code: str, due: dt.datetime, now: dt.datetime) -> str:
    """'कल सुबह 11:00 बजे' / 'tomorrow at 11:00 AM' / 'రేపు ఉదయం 11:00 కి' for a callback time."""
    w = lang(code)["when"]
    due, now = due.astimezone(IST), now.astimezone(IST)
    days = (due.date() - now.date()).days
    day = w["today"] if days == 0 else w["tomorrow"] if days == 1 else (
        w["weekdays"][due.weekday()] if 1 < days < 7 else f"{due:%d %b}")
    period = [p for start, p in w["periods"] if due.hour >= start][-1]
    h = due.hour % 12 or 12
    time = w["time"].format(period=period, h=h, mm=f"{due.minute:02d}")
    return w["format"].format(day=day, time=time)
