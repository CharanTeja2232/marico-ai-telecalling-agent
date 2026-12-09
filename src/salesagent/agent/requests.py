"""Requests a retailer raises that the call must not end without handling (A14, ADR-017).

The first holdout showed the multi-intent failure: "the last bottles leaked, have the sales
officer call me" was handled as a complaint only, and the person request was lost. The LLM still
does the handling (log_case); this module only notices the requests so the backend can keep a
ledger of them and refuse to close the call while one is open.

Detection is deliberately strict, because a false request forces a needless case or person:
- a person request needs a person word ("sales officer", "प्रतिनिधि") AND a contact word ("call",
  "बात", "ఫోన్"): "I'll ask my manager and tell you" is not one;
- a complaint needs a defect word ("leak", "टूट", "పగిలి") AND an earlier-delivery word ("last
  delivery", "पिछली", "వచ్చ"), or "only N came": a read-back correction ("that's wrong, make it 5")
  is not one.
Phrase lists live in config/languages.yaml per language.
"""

from __future__ import annotations

import re

from salesagent.agent import templates

KINDS = ("complaint", "human_request")
_ONLY_N_CAME = re.compile(r"(only|sirf|सिर्फ़?|केवल|కేవలం|మాత్రమే)\s*\d+[^.!?।]{0,20}(came|arrived|आ|मिल|వచ్చ)", re.I)


def _contains(text: str, key: str) -> str | None:
    """Substring match: Indic words inflect (टूटा, टूटी, टूटे), so prefixes are listed."""
    low = text.lower()
    return next((p for p in templates.words(key) if p.lower() in low), None)


def detect(text: str) -> dict[str, str]:
    """{kind: the retailer's words} for each request kind the utterance raises."""
    found: dict[str, str] = {}
    if _contains(text, "person_words") and _contains(text, "contact_words"):
        found["human_request"] = text
    if (_contains(text, "defect_words") and _contains(text, "delivery_words")) or _ONLY_N_CAME.search(text):
        found["complaint"] = text
    return found


def describe(kinds: list[str]) -> str:
    names = {"complaint": "a complaint (log_case complaint)", "human_request": "a person to call them (log_case "
                                                                               "human_request)"}
    return " and ".join(names[k] for k in kinds)
