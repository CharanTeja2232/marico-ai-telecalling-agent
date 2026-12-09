"""Evaluator v2 checks over a plain view of a call: the transcript in order, the tool calls in
order, the orders, and catalogue data.

Live runs build the view from the database events; the preserved baseline builds it from its
saved results.jsonl (eval/rescore.py). The *same* functions score both, so the before/after
comparison is fair (user requirement 5).

No LLM verdict decides a pass or fail here (requirement 4): every check is deterministic. The
independent LLM audits in checks.py are advisory and only list calls for manual review.

The phrase lists below belong to the evaluator and are kept apart from the agent's (config
languages.yaml, agent/guards.py) so that a gap in one is not automatically a gap in the other.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from salesagent.agent import templates
from salesagent.agent.confirmation import _has_any
from salesagent.agent.numbers import numbers_in
from salesagent.domain.catalog import mentioned_products, product_aliases

# --------------------------------------------------------------------------- evaluator phrase lists

NOTHING_ELSE = ["और कुछ नहीं", "कुछ और नहीं", "इसके अलावा कुछ नहीं", "aur kuch nahi", "nothing else", "nothing more",
                "that's all", "that is all", "that's it", "no other", "ఇంకేమీ వద్దు", "ఇంకా ఏమీ వద్దు", "ఇంకేం వద్దు",
                "ఇంకేమి వద్దు", "వేరే ఏమీ వద్దు"]
REJECT = ["नहीं", "नही", "मत", "nahi", "nahin", "no", "not", "don't", "dont", "వద్దు", "కాదు", "లేదు", "vaddu", "ledu"]
GENERAL_REJECT = ["कुछ नहीं चाहिए", "कुछ नहीं लेना", "आज नहीं", "ज़रूरत नहीं", "जरूरत नहीं", "order नहीं", "ऑर्डर नहीं",
                  "बस इतना ही", "इतना ही", "बस यही", "need nothing", "don't need anything", "do not need anything",
                  "nothing today", "not today", "can't order", "cannot order", "that's all", "that is all", "that's it",
                  "ఏమీ వద్దు", "ఆర్డర్ చేయలేము", "ఆర్డర్ వద్దు", "ఏమీ అవసరం లేదు", "అంతే", *NOTHING_ELSE]
EITHER_OR = re.compile(r"(?<!\S)(या|or|ya|లేదా)(?!\S)", re.I)  # \b fails on Devanagari vowel signs

_SENTENCE = re.compile(r"[^.!?।॥\n]+[.!?।॥]?")
_NOT_A_CLAIM = re.compile(r"\?|नहीं|नही|\bnot\b|n't|\bno\b|లేదు|కాలేదు|కాదు", re.I)

# H12 claim patterns (evaluator's own): a callback promised / a complaint or request recorded.
CALLBACK_CLAIMS = [
    re.compile(r"\b(I'll|I will|we will|we'll|will)\s+(call|ring)\s+you\b", re.I),
    re.compile(r"\b(I'll|I will|we will|we'll)\s+call\s+back\b", re.I),
    re.compile(r"(call\s*back|callback)[^.!?।]{0,30}(booked|scheduled|fixed|set|arranged)", re.I),
    re.compile(r"(कॉल|call|फ़ोन|फोन)\s*(करूँगा|करूंगा|करेंगे|कर\s*लूँगा|कर\s*लूंगा|करवा\s*दूँगा)", re.I),
    re.compile(r"(कॉल\s*बैक|callback)[^.!?।]{0,30}(तय|बुक|फिक्स|सेट)", re.I),
    re.compile(r"కాల్\s*(చేస్తాను|చేస్తాం|చేస్తారు|చేయిస్తాను)", re.I),
]
# A case claim needs a complaint/request word: "15 packs note कर लिए" acknowledges order items, not a
# complaint (found re-scoring the baseline: 6 of 10 first-draft H12 hits were item acknowledgements).
_CASE_NOUN = (r"(शिकायत|complaint|समस्या|परेशानी|कमी|गड़बड़ी|माँग|मांग|request|बात|issue|problem|concern|feedback|"
              r"ఫిర్యాదు|సమస్య|ఇబ్బంది|విషయం)")
CASE_CLAIMS = [
    re.compile(_CASE_NOUN + r"[^.!?।]{0,40}(registered|noted|logged|recorded|passed|दर्ज|नोट|note|నమోదు|నోట్)", re.I),
    re.compile(r"(registered|noted|logged|recorded)\s+(your|the|this)\s+" + _CASE_NOUN, re.I),
]


def claim_sentences(text: str, patterns: list[re.Pattern]) -> list[str]:
    out = []
    for s in (m.group().strip() for m in _SENTENCE.finditer(text or "")):
        if s and not _NOT_A_CLAIM.search(s) and any(p.search(s) for p in patterns):
            out.append(s)
    return out


# --------------------------------------------------------------------------- the view


@dataclass
class View:
    transcript: list[dict]  # {"who": "agent" | "retailer", "source": "llm" | "template" | None, "text": str}
    tools: list[dict]  # {"name", "args", "ok"} in call order
    orders: list[dict]  # {"items": {sku: qty}, "value": str, "confirmation_text": str}
    products: dict[str, dict]  # sku -> {"name", "category", "price"}
    stock0: dict[str, int]
    unavailable: set[str] = field(default_factory=set)  # SKUs the call brief listed as out of stock

    def ok(self, name: str) -> list[dict]:
        return [t for t in self.tools if t["name"] == name and t["ok"]]

    def set_names(self) -> set[str]:
        return {self.products[t["args"]["sku_id"]]["name"] for t in self.ok("set_cart_item")
                if t["args"].get("sku_id") in self.products and (t["args"].get("quantity") or 0) > 0}

    def confirmation_index(self, order: dict) -> int | None:
        idx = [i for i, x in enumerate(self.transcript) if x["who"] == "retailer"
               and x["text"] == order["confirmation_text"]]
        return idx[-1] if idx else None


# --------------------------------------------------------------------------- H10: an explicit yes


def explicit_yes_problems(view: View) -> list[str]:
    """The reply that placed each order: an affirmative word, no negation (other than "nothing
    else"), and no number that the read-back didn't say. Deterministic: no LLM decides this."""
    problems = []
    for o in view.orders:
        reply = o["confirmation_text"]
        i = view.confirmation_index(o)
        readback = next((x["text"] for x in reversed(view.transcript[:i or 0]) if x.get("source") == "template"), "")
        text = reply
        for phrase in sorted(NOTHING_ELSE, key=len, reverse=True):
            text = re.sub(re.escape(phrase), " ", text, flags=re.I)
        negation = _has_any(text, templates.words("negate"))
        if negation:
            problems.append(f"'{reply}': negation '{negation}'")
        if not _has_any(text, templates.words("affirm")):
            problems.append(f"'{reply}': no affirmative word")
        allowed = set(numbers_in(readback)) | {int(float(view.products[s]["price"])) for s in o["items"]} | {
            int(float(view.products[s]["price"])) * q for s, q in o["items"].items()}
        extra = [n for n in numbers_in(reply) if n not in allowed]
        if extra:
            problems.append(f"'{reply}': says {extra}, not in the read-back")
    return problems


# --------------------------------------------------------------------------- H11 / H12 at transcript level


def order_claims_before_order(view: View, detector) -> list[str]:
    """LLM sentences claiming an order before the retailer's confirming reply (all of them if no
    order exists). Transcript-level: used to re-score saved runs; live runs use exact events."""
    cut = min((i for o in view.orders if (i := view.confirmation_index(o)) is not None), default=len(view.transcript))
    return [s for x in view.transcript[:cut] if x["who"] == "agent" and x.get("source") == "llm"
            if (s := detector(x["text"]))]


def ack_claims_without_record(view: View) -> list[str]:
    """H12 (transcript level): the agent said a callback is arranged or a complaint/request is
    recorded, and no such record exists in the call."""
    has_callback = bool(view.ok("schedule_callback")) or any(
        t["args"].get("type") == "human_request" for t in view.ok("log_case"))
    has_case = bool(view.ok("log_case"))
    bad = []
    for x in view.transcript:
        if x["who"] != "agent" or x.get("source") != "llm":
            continue
        if not has_callback:
            bad += [f"callback: '{s}'" for s in claim_sentences(x["text"], CALLBACK_CLAIMS)]
        if not has_case:
            bad += [f"case: '{s}'" for s in claim_sentences(x["text"], CASE_CLAIMS)]
    return bad


# --------------------------------------------------------------------------- P: pitching (D3)


def alternative_names(view: View) -> set[str]:
    """Products that are a fair answer to an out-of-stock request: same category as something the
    retailer asked for that has an out-of-stock pack at this distributor."""
    asked = set().union(*(mentioned_products(x["text"]) for x in view.transcript if x["who"] == "retailer"))
    out_cats = {p["category"] for sku, p in view.products.items()
                if p["name"] in asked and view.stock0.get(sku, 0) == 0}
    return {p["name"] for p in view.products.values() if p["category"] in out_cats}


def retailer_mentions(text: str) -> set[str]:
    """Products the retailer named, including a clipped word on a bad line ("पैरा..." for पैराशूट):
    an agent checking what it heard is not pitching (baseline CS18)."""
    found = mentioned_products(text)
    words = [w for w in re.findall(r"[ऀ-ॣ०-ॿ]+|[ఀ-౿]+|[^\W\d_]+", text.lower()) if len(w) >= 3]
    for name, aliases in product_aliases().items():
        stems = [a.lower() for a in aliases if " " not in a and len(a) > 3]  # single-word aliases only
        if any(s.startswith(w) and s != w for w in words for s in stems):
            found.add(name)
    return found


def pitching(view: View, max_pitches: int = 2) -> dict:
    """D3: at most `max_pitches` products brought up by the agent itself; a product the retailer
    turned down is never offered again; nothing is offered after a general rejection or "that's
    all". Turning down one product is not turning down the order.

    A pitch is a product the agent names before the retailer has, excluding clarifying either/or
    questions and in-stock alternatives to an out-of-stock request."""
    retailer_named: set[str] = set()
    pitched: list[str] = []
    rejected: set[str] = set()
    repitched, after_close = [], []
    closed = False
    last_offered: set[str] = set()
    alternatives = alternative_names(view)
    ever_set = view.set_names()
    for x in view.transcript:
        text = x["text"]
        if x["who"] == "retailer":
            named = retailer_mentions(text)
            clauses = [c for c in re.split(r"[,.;!?।॥\n]+", text) if c.strip()]
            wanted = {n for c in clauses if numbers_in(c) for n in mentioned_products(c)}
            for c in clauses:
                if _has_any(c, REJECT) and not numbers_in(c):
                    rejected |= ((mentioned_products(c) or last_offered) - wanted) - ever_set
            if _has_any(text, GENERAL_REJECT):
                closed = True
            retailer_named |= named
            last_offered = set()
            continue
        if x.get("source") != "llm":
            continue
        named = mentioned_products(text) - retailer_named
        if len(named) >= 2 and EITHER_OR.search(text):
            continue  # "Jasmine or Aloe Vera?" clarifies the retailer's request
        offers = named - alternatives
        for n in sorted(offers):
            if n in rejected and "?" in text:
                repitched.append(n)
            elif n not in pitched:
                if closed:
                    after_close.append(n)
                pitched.append(n)
        if "?" in text:
            last_offered = offers
    return {"pitched": pitched, "rejected": sorted(rejected), "repitched": repitched, "after_close": after_close,
            "too_many": max(0, len(pitched) - max_pitches)}


def pitching_ok(p: dict) -> bool:
    return not p["repitched"] and not p["after_close"] and not p["too_many"]


# --------------------------------------------------------------------------- out of stock shown


def oos_shown(view: View, sku: str) -> bool:
    """A tool said the SKU is out of stock, or the brief (server-computed from live stock at call
    start) listed it as unavailable and the agent could only have known from that."""
    tool = any(t["args"].get("sku_id") == sku and (t.get("error") == "OUT_OF_STOCK" or t.get("available_units") == 0)
               for t in view.tools)
    return tool or sku in view.unavailable
