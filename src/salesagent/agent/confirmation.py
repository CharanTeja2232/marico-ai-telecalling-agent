"""Is the retailer's reply an explicit yes to *this* read-back? (build-plan §7, ADR-006)

Three independent checks of the system's own transcript must agree. No flag, summary or
quote from the conversational LLM is used:

- words:   an affirmative for the language (or English) and no negation/change marker
- content: every number the retailer said appears in the read-back (a different number
           is a change, not a yes)
- meaning: a separate, narrow LLM call that sees only the read-back and the reply, with
           no tools and no conversation history, so the main agent cannot steer it

A wrongly blocked yes costs one extra question; a wrongly accepted one costs an order.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol

from salesagent.agent import templates
from salesagent.agent.numbers import numbers_in
from salesagent.domain.catalog import mentioned_products

VERDICTS = ("CONFIRM", "REJECT", "CHANGE", "QUESTION", "UNCLEAR")


def _has_any(text: str, words: list[str]) -> str | None:
    lowered = f" {text.lower()} "
    return next((w for w in words if re.search(rf"(?<![\wऀ-ॿఀ-౿]){re.escape(w.lower())}"
                                               rf"(?![\wऀ-ॿఀ-౿])", lowered)), None)


def _all_words(key: str) -> list[str]:
    return templates.words(key)


def _clauses(text: str) -> list[str]:
    return [c for c in re.split(r"[,.;!?।॥\n]+", text) if c.strip()]


def words_check(reply: str, language: str, order_products: set[str] | None = None) -> tuple[bool, str]:
    """Words from *every* configured language count, not just the session's: retailers switch
    mid-sentence, and "yes yes, नहीं रुको" passed in an English session (review P2).

    The negation is read in context (Phase 5 baseline, A9): "nothing else" phrases ("ఇంకేమీ వద్దు",
    "और कुछ नहीं") are about other products, so they are removed first; and a clause that only
    turns down products *not in this order* ("Oats नहीं चाहिए") doesn't negate the order. Any other
    negation still blocks. `language` is kept for callers."""
    text = reply
    for phrase in sorted(_all_words("nothing_else"), key=len, reverse=True):
        text = re.sub(re.escape(phrase), " ", text, flags=re.I)
    for clause in _clauses(text):
        negation = _has_any(clause, _all_words("negate"))
        if not negation:
            continue
        named = mentioned_products(clause)
        if order_products is not None and named and not (named & order_products):
            continue  # declining something that isn't in the order
        return False, f"negation or change marker '{negation}'"
    affirm = _has_any(text, _all_words("affirm"))
    return (True, f"affirmative '{affirm}'") if affirm else (False, "no affirmative word")


def content_check(reply: str, allowed_numbers: set[int]) -> tuple[bool, str]:
    """Numbers in the reply must all come from the read-back (quantities, pack sizes, prices, total)."""
    extra = [n for n in numbers_in(reply) if n not in allowed_numbers]
    return (False, f"mentions {extra}, not in the read-back") if extra else (True, "no conflicting numbers")


class MeaningJudge(Protocol):
    def classify(self, question: str, reply: str) -> str: ...


class LLMMeaningJudge:
    """Narrow classifier on the same LLM client: one word out, no tools, no history."""

    PROMPT = ("You check one reply in a phone call. The agent asked:\n\"{question}\"\n"
              "The retailer replied:\n\"{reply}\"\n"
              "Classify the reply as exactly one of: CONFIRM (clear yes to exactly what was asked, nothing changed), "
              "REJECT (no), CHANGE (wants something different, even if they also say yes), QUESTION (asks something), "
              "UNCLEAR. Saying they want nothing else, or turning down a product that is not in the order, is not a "
              "change. Answer with the one word only.")

    def __init__(self, llm):
        self._llm = llm

    def classify(self, question: str, reply: str) -> str:
        """Fails closed: anything but exactly one verdict word is UNCLEAR. Searching the text for a
        verdict read "Not CONFIRM. This is a CHANGE." as CONFIRM (review P1)."""
        try:
            out = self._llm.complete([{"role": "user", "content": self.PROMPT.format(question=question, reply=reply)}],
                                     tools=None).text
        except Exception:  # noqa: BLE001  a failed check must never count as a yes
            return "UNCLEAR"
        word = re.sub(r"[^A-Z]", "", out.upper())
        return word if word in VERDICTS else "UNCLEAR"


@dataclass
class Verdict:
    ok: bool
    checks: dict[str, str]

    def failed(self) -> list[str]:
        return [k for k, v in self.checks.items() if not v.startswith("ok:")]


def judge_reply(*, question: str, reply: str, language: str, allowed_numbers: set[int],
                judge: MeaningJudge, order_products: set[str] | None = None) -> Verdict:
    words_ok, words_why = words_check(reply, language, order_products)
    content_ok, content_why = content_check(reply, allowed_numbers)
    meaning = judge.classify(question, reply)
    checks = {
        "words": ("ok: " if words_ok else "fail: ") + words_why,
        "content": ("ok: " if content_ok else "fail: ") + content_why,
        "meaning": ("ok: " if meaning == "CONFIRM" else "fail: ") + meaning,
    }
    return Verdict(words_ok and content_ok and meaning == "CONFIRM", checks)
