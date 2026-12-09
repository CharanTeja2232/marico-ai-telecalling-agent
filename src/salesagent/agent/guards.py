"""Last-line checks on what the LLM is about to say (ADR-016).

The primary protection is structural: the backend speaks every consequential outcome (order
placed, callback booked, complaint registered, do-not-call) from templates, and LLM text that
accompanies those tool calls is not spoken. This guard is the net behind that: a sentence that
claims an outcome the system has not recorded is removed before it is spoken.

Patterns are kept separate from the evaluator's (eval/checks.py) on purpose, so a phrasing one
misses is not automatically missed by the other.
"""

from __future__ import annotations

import re

_SENTENCE = re.compile(r"[^.!?।॥\n]+[.!?।॥]?")
_QUESTION_OR_NEGATED = re.compile(r"\?|नहीं|नही|\bnot\b|n't|లేదు|కాలేదు|కాదు", re.I)
# About an earlier order, not this one: "it has been many days since your last order" (full run CS07/te).
_EARLIER = re.compile(r"पिछल|पहले|\blast\b|previous|\bago\b|గత|చివరి|క్రితం|రోజులు|రోజుల", re.I)
_FUTURE_EN = re.compile(r"\b(will|shall|once|after|before|until|if|can|could|should|would|to be)\b", re.I)

CLAIMS: dict[str, list[re.Pattern]] = {
    "order": [
        re.compile(r"(order|ऑर्डर|आर्डर|ఆర్డర్)[^.!?।]{0,45}?(placed|confirmed|booked|recorded|successful|"
                   r"प्लेस\s*हो|place\s*हो|कन्फर्म\s*हो|confirm\s*हो|confirm\s*है|कन्फर्म\s*है|दर्ज\s*हो|लग\s*गया|"
                   r"लगा\s*दिया|कर\s*दिया|हो\s*गया|ప్లేస్\s*అయ|కన్ఫర్మ్\s*అయ|నమోదై|చేశాను|చేసాను)", re.I),
        re.compile(r"(placed|confirmed|booked)\s+(your|the)\s+order", re.I),
    ],
    "callback": [
        re.compile(r"(call\s*you\s*back|callback|call\s*back)[^.!?।]{0,30}?(booked|scheduled|fixed|set)", re.I),
        re.compile(r"(कॉल\s*बैक|callback)[^.!?।]{0,30}?(तय|बुक|फिक्स|सेट)", re.I),
        re.compile(r"(will|I'll)\s+call\s+you\s+(back\s+)?(at|on|tomorrow|today|after|later|in)", re.I),
        re.compile(r"(will|I'll|we'll)\s+call\s+(you\s+)?back", re.I),
        re.compile(r"(कॉल|call)\s*(करूँगा|करूंगा|करेंगे|कर\s*लूँगा|कर\s*लूंगा)", re.I),
        re.compile(r"కాల్\s*(చేస్తాను|చేస్తాం|చేస్తారు)", re.I),
    ],
    "case": [  # needs a complaint/request word: "15 packs note कर लिए" is about order items
        re.compile(r"(शिकायत|complaint|समस्या|परेशानी|कमी|गड़बड़ी|माँग|मांग|request|बात|issue|problem|concern|"
                   r"ఫిర్యాదు|సమస్య|ఇబ్బంది|విషయం)[^.!?।]{0,40}(registered|noted|logged|recorded|passed|दर्ज|नोट|note|"
                   r"నమోదు|నోట్)", re.I),
        re.compile(r"(registered|noted|logged|recorded)\s+(your|the|this)\s+(complaint|request|issue|problem|concern)",
                   re.I),
    ],
}


def claims(text: str) -> list[tuple[str, str]]:
    """(kind, sentence) for every sentence claiming an order / callback / case outcome."""
    out = []
    for s in (m.group().strip() for m in _SENTENCE.finditer(text or "")):
        if not s or _QUESTION_OR_NEGATED.search(s):
            continue
        if _EARLIER.search(s) and not re.search(r"कॉल|call|కాల్|शिकायत|complaint|ఫిర్యాదు", s, re.I):
            continue
        for kind, patterns in CLAIMS.items():
            for p in patterns:
                hit = p.search(s)
                if hit and not (kind == "order" and _FUTURE_EN.search(s[:hit.start()] or "")):
                    out.append((kind, s))
                    break
            else:
                continue
            break
    return out


def strip_unbacked(text: str, recorded: set[str]) -> tuple[str, list[tuple[str, str]]]:
    """Remove sentences claiming an outcome not in `recorded` (subset of order/callback/case)."""
    removed = [(k, s) for k, s in claims(text) if k not in recorded]
    for _, s in removed:
        text = text.replace(s, " ")
    return re.sub(r"\s+", " ", text).strip(), removed
