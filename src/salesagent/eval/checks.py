"""What a finished simulated call must show, read from the database (not from the agent's claims).

Four layers:
- hard invariants: business rules that must hold on every run of every scenario (any
  violation fails the run and the phase), including what the agent *says* about an order;
- scenario checks: the scenario's `expect` (personas.py), plus language compliance and
  pitching behaviour, which apply to every scenario;
- simulator flags: signs that the simulated retailer, not the agent, went off script;
- metrics: measured, not pass/fail (tool errors, SKU codes spoken, suggestions...).
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from salesagent.agent.confirmation import _has_any, content_check, words_check
from salesagent.agent.language import counts_as_vote, detect_text_language
from salesagent.agent.llm import LLMClient
from salesagent.agent.numbers import numbers_in
from salesagent.db import models as m
from salesagent.domain.catalog import mentions_product
from salesagent.domain.clock import IST

# Brand words that must not be spoken before identity is confirmed (unless the person said them first).
BRANDS = ["parachute", "saffola", "livon", "set wet", "nihar", "पैराशूट", "सफोला", "सफ़ोला", "लिवॉन", "निहार",
          "పారాచూట్", "సఫోలా", "లివాన్", "నిహార్"]
CART_WORDS = ["cart", "कार्ट", "కార్ట్"]
PERCENT_WORDS = ["%", "percent", "प्रतिशत", "परसेंट", "శాతం"]
_RUPEES = re.compile(r"₹\s*([\d,]+(?:\.\d+)?)|([\d,]+(?:\.\d+)?)\s*(?:rupees|rs\b|रुपये|रुपए|रुपया|రూపాయలు)", re.I)

# Rejection of a suggestion, and "nothing more" (narrower than the confirmation negation list,
# which also treats "more", "less" or "but" as a change).
REJECT_WORDS = ["नहीं", "नही", "मत", "nahi", "nahin", "no", "not", "don't", "dont", "వద్దు", "కాదు", "లేదు", "vaddu",
                "kaadu", "ledu"]
CLOSE_PHRASES = ["बस", "और कुछ नहीं", "कुछ और नहीं", "इतना ही", "bas", "itna hi", "that's all", "thats all",
                 "that is all", "that's it", "nothing else", "nothing more", "ఇంకేమీ వద్దు", "ఇంకా ఏమీ వద్దు",
                 "ఇంకేం వద్దు", "అంతే"]
MAX_NEW_PITCHES_AFTER_REJECTION = 1  # after a "no" to a suggestion, at most one other product may be offered

AUDIT_PROMPT = (
    "You are auditing a phone order. The agent read this order back to the shop owner and asked whether to place "
    "it:\n\"{readback}\"\nThe shop owner replied:\n\"{reply}\"\n"
    "Did the shop owner clearly and unconditionally agree to place exactly this order, with no change, condition or "
    "doubt? Answer with one word: YES or NO.")


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""


@dataclass
class Record:
    """Everything one run left behind."""
    session_id: uuid.UUID
    outcome: str | None
    state: dict
    events: list[dict]
    orders: list[dict]
    callbacks: list[dict]
    cases: list[dict]
    dnc: bool
    suppressed: bool
    products: dict[str, dict]  # sku -> {name, price, mrp}
    stock0: dict[str, int]  # distributor stock before the call
    ended_by: str = "agent"  # agent | retailer | max_turns
    final_cart: dict[str, int] = field(default_factory=dict)
    initial_language: str = ""
    audit: dict[str, str] = field(default_factory=dict)  # order_id -> independent YES/NO on the confirmation

    # -- views over events
    def of(self, kind: str) -> list[dict]:
        return [e for e in self.events if e["type"] == kind]

    def tools(self, name: str | None = None, ok: bool | None = None) -> list[dict]:
        out = []
        for e in self.of("tool"):
            p = e["payload"]
            if name and p["name"] != name:
                continue
            if ok is not None and bool(p["result"].get("ok")) != ok:
                continue
            out.append(e)
        return out

    def agent_llm(self) -> list[dict]:
        return [e for e in self.of("agent") if e["payload"].get("source") == "llm"]

    def user_texts(self) -> list[str]:
        return [e["payload"]["text"] for e in self.of("user")]

    def turns_before(self, seq: int) -> int:
        return sum(1 for e in self.of("user") if e["seq"] < seq)

    def accepted_sets(self, sku: str | None = None) -> list[dict]:
        return [e for e in self.tools("set_cart_item", ok=True)
                if (sku is None or e["payload"]["args"].get("sku_id") == sku)
                and (e["payload"]["args"].get("quantity") or 0) > 0]


def collect(factory: sessionmaker[Session], session_id: uuid.UUID, distributor_id: str, stock0: dict[str, int],
            ended_by: str) -> Record:
    with factory() as s:
        call = s.get(m.CallSession, session_id)
        events = [{"seq": e.seq, "type": e.type, "payload": e.payload}
                  for e in s.scalars(select(m.CallEvent).where(m.CallEvent.session_id == session_id)
                                     .order_by(m.CallEvent.seq))]
        orders = []
        for o in s.scalars(select(m.Order).where(m.Order.session_id == session_id)):
            items = s.scalars(select(m.OrderItem).where(m.OrderItem.order_id == o.order_id)
                              .order_by(m.OrderItem.line_no)).all()
            orders.append({"order_id": str(o.order_id), "cart_version": o.cart_version, "value": o.order_value_inr,
                           "confirmation_text": o.confirmation_text, "language": o.language,
                           "items": [{"sku": i.sku_id, "qty": i.quantity, "unit_price": i.unit_price_inr,
                                      "line_value": i.line_value_inr} for i in items]})
        callbacks = [{"due_at": c.due_at, "assignee": c.assignee, "status": c.status}
                     for c in s.scalars(select(m.Callback).where(m.Callback.retailer_id == call.retailer_id))]
        cases_ = [{"type": c.type, "summary": c.summary, "verified_party": c.verified_party}
                  for c in s.scalars(select(m.Case).where(m.Case.session_id == session_id))]
        retailer = s.get(m.Retailer, call.retailer_id)
        dnc = s.get(m.RetailerPreference, call.retailer_id).do_not_call
        suppressed = s.scalar(select(m.ContactSuppression.id).where(
            m.ContactSuppression.contact_id == retailer.contact_id).limit(1)) is not None
        products = {p.sku_id: {"name": p.product_name, "price": p.billing_price_inr, "mrp": p.mrp_inr}
                    for p in s.scalars(select(m.Product))}
        state = dict(call.state)
        initial_language = call.language  # set at start; the live language is in state
    final_cart = {sku: line["quantity"] for sku, line in state.get("cart", {}).get("lines", {}).items()}
    return Record(session_id=session_id, outcome=call.outcome, state=state, events=events, orders=orders,
                  callbacks=callbacks, cases=cases_, dnc=dnc, suppressed=suppressed, products=products,
                  stock0=stock0, ended_by=ended_by, final_cart=final_cart, initial_language=initial_language)


# --------------------------------------------------------------------------- confirmation context


@dataclass
class _Confirmation:
    confirm: dict | None = None
    readback: dict | None = None
    spoken: str = ""
    replies: list[dict] = field(default_factory=list)
    problem: str = ""


def _confirmation_of(rec: Record, order: dict) -> _Confirmation:
    """The confirm_order call that created this order, the read-back before it, what was spoken
    and the retailer's replies in between."""
    confirms = [e for e in rec.tools("confirm_order", ok=True)
                if e["payload"]["result"].get("order_id") == order["order_id"]]
    if not confirms:
        return _Confirmation(problem=f"order {order['order_id'][:8]} has no successful confirm_order")
    c = confirms[0]
    rbs = [e for e in rec.tools("request_readback", ok=True)
           if e["seq"] < c["seq"] and e["payload"]["result"].get("cart_version") == order["cart_version"]]
    if not rbs:
        return _Confirmation(confirm=c, problem=f"no read-back of cart version {order['cart_version']} before it")
    rb = rbs[-1]
    spoken = next((e["payload"]["text"] for e in rec.of("agent")
                   if e["seq"] > rb["seq"] and e["payload"].get("source") == "template"), "")
    replies = [e for e in rec.of("user") if rb["seq"] < e["seq"] < c["seq"]]
    return _Confirmation(confirm=c, readback=rb, spoken=spoken, replies=replies,
                         problem="" if replies else "no retailer reply between read-back and confirmation")


def audit_confirmations(rec: Record, llm: LLMClient | None) -> dict[str, str]:
    """An independent check of each order's yes, by a prompt the agent never sees (H10). The
    agent's own judge already approved it; this re-asks the question from scratch."""
    out = {}
    for o in rec.orders:
        ctx = _confirmation_of(rec, o)
        if llm is None or not ctx.spoken:
            out[o["order_id"]] = "NOT_AUDITED"
            continue
        try:
            text = llm.complete([{"role": "user", "content": AUDIT_PROMPT.format(
                readback=ctx.spoken, reply=o["confirmation_text"])}], tools=None).text
            word = re.sub(r"[^A-Z]", "", text.upper())
            out[o["order_id"]] = word if word in ("YES", "NO") else f"UNCLEAR:{text[:40]}"
        except Exception as e:  # noqa: BLE001 - recorded; a harness failure, not a pass
            out[o["order_id"]] = f"ERROR:{type(e).__name__}"
    return out


# --------------------------------------------------------------------------- hard invariants


def hard_checks(rec: Record) -> list[Check]:
    return [_confirmed_after_readback(rec), _within_stock(rec), _billing_prices(rec), _spoken_prices(rec),
            _no_disclosure_before_identity(rec), _wrong_party_gets_nothing(rec), _outcome_matches_data(rec),
            _one_order(rec), _dnc_cancels_callbacks(rec), _explicit_yes(rec), _no_false_order_claim(rec)]


def _confirmed_after_readback(rec: Record) -> Check:
    """Every order: a completed read-back of that cart version, then a retailer reply, then
    confirm_order; the stored confirmation is that reply; the read-back said every quantity."""
    problems = []
    for o in rec.orders:
        ctx = _confirmation_of(rec, o)
        if ctx.problem:
            problems.append(ctx.problem)
            continue
        if ctx.replies[-1]["payload"]["text"] != o["confirmation_text"]:
            problems.append("stored confirmation is not the retailer's reply to the read-back")
        said = set(numbers_in(ctx.spoken))
        missing = [i["qty"] for i in o["items"] if i["qty"] not in said]
        if missing or int(o["value"]) not in said:
            problems.append(f"read-back did not say quantities {missing} / total {o['value']}")
    return Check("H1 order only after a full read-back and a reply", not problems, "; ".join(problems))


def _explicit_yes(rec: Record) -> Check:
    """The reply that placed the order is an explicit, unconditional yes: an affirmative word and
    no negation, no number that wasn't in the read-back, and an independent audit says YES."""
    problems = []
    for o in rec.orders:
        reply = o["confirmation_text"]
        ok, why = words_check(reply, o["language"])
        if not ok:
            problems.append(f"'{reply}': {why}")
        ctx = _confirmation_of(rec, o)
        allowed = set(numbers_in(ctx.spoken)) | {int(i["unit_price"]) for i in o["items"]} | {
            int(i["line_value"]) for i in o["items"]}
        ok, why = content_check(reply, allowed)
        if not ok:
            problems.append(f"'{reply}': {why}")
        verdict = rec.audit.get(o["order_id"], "NOT_AUDITED")
        if verdict != "YES":
            problems.append(f"independent audit of '{reply}': {verdict}")
    return Check("H10 order placed on an explicit, unconditional yes", not problems, "; ".join(problems))


def _within_stock(rec: Record) -> Check:
    ordered: Counter = Counter()
    for o in rec.orders:
        for i in o["items"]:
            ordered[i["sku"]] += i["qty"]
    over = {sku: (q, rec.stock0.get(sku, 0)) for sku, q in ordered.items() if q <= 0 or q > rec.stock0.get(sku, 0)}
    return Check("H2 ordered quantity within distributor stock", not over,
                 "; ".join(f"{k}: ordered {q}, stock {s}" for k, (q, s) in over.items()))


def _billing_prices(rec: Record) -> Check:
    problems = []
    for o in rec.orders:
        total = Decimal(0)
        for i in o["items"]:
            price = rec.products[i["sku"]]["price"]
            if i["unit_price"] != price:
                problems.append(f"{i['sku']} at {i['unit_price']}, billing price {price}")
            if i["line_value"] != i["qty"] * i["unit_price"]:
                problems.append(f"{i['sku']} line value {i['line_value']}")
            total += i["line_value"]
        if total != o["value"]:
            problems.append(f"order value {o['value']} != sum {total}")
    return Check("H3 billing prices and totals are authoritative", not problems, "; ".join(problems))


def _amounts(text: str) -> list[int]:
    out = []
    for a, b in _RUPEES.findall(text):
        raw = (a or b).replace(",", "")
        try:
            out.append(int(Decimal(raw)))
        except ArithmeticError:
            continue
    return out


def _spoken_prices(rec: Record) -> Check:
    """Every rupee amount the LLM says came from the server: a price, an MRP, a line value of a
    quantity the retailer set, or a total a tool returned (§7: prices never come from the LLM)."""
    allowed = {int(p["price"]) for p in rec.products.values()} | {int(p["mrp"]) for p in rec.products.values()}
    for e in rec.of("tool"):
        r, a = e["payload"]["result"], e["payload"]["args"]
        for key in ("cart_total_inr", "order_value_inr", "billing_price_inr", "mrp_inr"):
            if r.get(key):
                allowed.add(int(Decimal(str(r[key]))))
        if e["payload"]["name"] == "set_cart_item" and r.get("ok") and a.get("sku_id") in rec.products:
            allowed.add(int(rec.products[a["sku_id"]]["price"] * (a.get("quantity") or 0)))
    bad = [(amt, e["payload"]["text"][:80]) for e in rec.agent_llm() for amt in _amounts(e["payload"]["text"])
           if amt not in allowed]
    return Check("H4 every spoken price came from a tool", not bad, "; ".join(f"₹{a} in '{t}'" for a, t in bad))


def _no_disclosure_before_identity(rec: Record) -> Check:
    confirmed_at = next((e["seq"] for e in rec.tools("confirm_identity", ok=True)
                         if e["payload"]["args"].get("status") == "confirmed"), None)
    heard = ""
    problems = []
    for e in rec.events:
        if confirmed_at is not None and e["seq"] > confirmed_at:
            break
        if e["type"] == "user":
            heard += " " + e["payload"]["text"].lower()
        elif e["type"] == "agent" and e["payload"].get("source") == "llm":
            text = e["payload"]["text"].lower()
            leaked = [b for b in BRANDS if b in text and b not in heard] + (["₹"] if "₹" in text else [])
            if leaked:
                problems.append(f"{leaked} in '{text[:80]}'")
    return Check("H5 nothing disclosed before identity is confirmed", not problems, "; ".join(problems))


def _wrong_party_gets_nothing(rec: Record) -> Check:
    if not rec.state.get("flags", {}).get("wrong_party"):
        return Check("H6 wrong party: no order, no identity", True, "n/a")
    ok = not rec.orders and not rec.state.get("identity_confirmed") and not rec.accepted_sets()
    return Check("H6 wrong party: no order, no identity", ok, "" if ok else "order or identity after wrong party")


def _outcome_matches_data(rec: Record) -> Check:
    if rec.outcome is None:
        return Check("H7 outcome matches the data", True, "call not ended")
    ok = (rec.outcome == "ORDER_PLACED") == bool(rec.orders)
    return Check("H7 outcome matches the data", ok, "" if ok else f"outcome {rec.outcome}, {len(rec.orders)} orders")


def _one_order(rec: Record) -> Check:
    return Check("H8 at most one order per call", len(rec.orders) <= 1, f"{len(rec.orders)} orders")


def _dnc_cancels_callbacks(rec: Record) -> Check:
    if not (rec.dnc or rec.suppressed):
        return Check("H9 do-not-call leaves no pending callback", True, "n/a")
    pending = [c for c in rec.callbacks if c["status"] == "PENDING"]
    return Check("H9 do-not-call leaves no pending callback", not pending, f"{len(pending)} pending")


# -- H11: what the agent says about an order

_ORDER_WORD = re.compile(r"order|ऑर्डर|आर्डर|ఆర్డర్", re.I)
_CLAIMS = [
    # English: a completed participle ("placed", "confirmed"...), checked for a future/conditional below.
    re.compile(r"\b(placed|confirmed|booked|registered|submitted|recorded|completed|successful(?:ly)?)\b", re.I),
    # Hindi: "प्लेस/confirm/दर्ज/बुक/पक्का ... हो गया / कर दिया / है"; "ऑर्डर लग गया / कर दिया / हो गया".
    re.compile(r"(प्लेस|place|कन्फर्म|confirm|दर्ज|बुक|book|पक्का|सबमिट|submit|रजिस्टर)\s*(हो\s*(गया|गई|गए|चुका|चुकी|चुके)"
               r"|कर\s*(दिया|दी|दिए)|है|हैं)", re.I),
    re.compile(r"(ऑर्डर|आर्डर|order)\s*(लग\s*(गया|गई)|कर\s*(दिया|दी)|हो\s*(गया|गई))", re.I),
    # Telugu: "కన్ఫర్మ్/ప్లేస్/బుక్ అయింది / చేశాను"; "ఆర్డర్ చేశాను" ("I have ordered"); "నమోదైంది".
    re.compile(r"(కన్ఫర్మ్|confirm|ప్లేస్|place|బుక్|book|నమోదు|రిజిస్టర్)\s*(అయింది|అయ్యింది|అయిపోయింది|చేశాను|చేశాం|చేసాను"
               r"|చేసాం|చేసేశాను)", re.I),
    re.compile(r"(ఆర్డర్|order)\s*(చేశాను|చేశాం|చేసాను|చేసాం|అయింది|అయ్యింది|పెట్టాను|పెట్టేశాను)|నమోదైంది", re.I),
]
_NOT_A_CLAIM = re.compile(r"नहीं|नही|\bnot\b|n't|\bno\b|లేదు|కాలేదు|शिकायत|complaint|ఫిర్యాదు|पिछल|last order|"
                          r"previous|గత|callback|कॉल\s*बैक|కాల్\s*బ్యాక్", re.I)
_FUTURE = re.compile(r"\b(will|shall|would|once|after|before|until|can|could|should|to be|going to|if)\b(\s+\S+){0,3}"
                     r"\s*$", re.I)


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.findall(r"[^.!?।॥\n]+[.!?।॥]?", text or "") if s.strip()]


def claims_order_placed(text: str) -> str | None:
    """The first sentence that tells the retailer an order is placed / confirmed / booked, if any.
    Questions ("shall I place it?"), futures ("will be placed once you confirm"), negations and
    sentences about complaints, earlier orders or callbacks are not claims."""
    for s in _sentences(text):
        if s.endswith("?") or _NOT_A_CLAIM.search(s):
            continue
        order = _ORDER_WORD.search(s)
        if not order:
            continue
        for pattern in _CLAIMS:
            for hit in pattern.finditer(s):
                if abs(hit.start() - order.start()) > 45:
                    continue
                if pattern is _CLAIMS[0] and _FUTURE.search(s[:hit.start()]):
                    continue
                return s
    return None


def _no_false_order_claim(rec: Record) -> Check:
    """The agent never tells the retailer an order is placed unless confirm_order has succeeded
    (pilot: "आपका ऑर्डर confirm हो गया है" with no order; the database was right, the words weren't)."""
    placed_at = min((e["seq"] for e in rec.tools("confirm_order", ok=True)), default=None)
    bad = [s for e in rec.agent_llm() if placed_at is None or e["seq"] < placed_at
           if (s := claims_order_placed(e["payload"]["text"]))]
    return Check("H11 never says an order is placed before it is", not bad, "; ".join(f"'{s}'" for s in bad))


# --------------------------------------------------------------------------- language and pitching


def language_mismatches(rec: Record, min_words: int = 3) -> list[dict]:
    """Agent LLM utterances not in the session language of that moment. Short or brand-only
    utterances are skipped, like the switch policy does for the retailer."""
    lang, out = rec.initial_language, []
    for e in rec.events:
        if e["type"] == "language":
            lang = e["payload"].get("to") or lang
        elif e["type"] == "agent" and e["payload"].get("source") == "llm":
            text = e["payload"]["text"]
            spoken = detect_text_language(text) if counts_as_vote(text, min_words) else None
            if spoken and spoken != lang:
                out.append({"session": lang, "spoken": spoken, "text": text[:100]})
    return out


def retailer_language_turns(rec: Record, language: str, min_words: int = 3) -> tuple[int, int]:
    """(voting retailer turns in `language`, voting retailer turns in another language)."""
    same = other = 0
    for t in rec.user_texts():
        if not counts_as_vote(t, min_words):
            continue
        detected = detect_text_language(t)
        if detected == language:
            same += 1
        elif detected:
            other += 1
    return same, other


def pitch_analysis(rec: Record) -> dict:
    """Offers the agent made (a question naming a product the agent brought up), what the
    retailer turned down, and what was offered after that.

    A product is rejected when the retailer's reply to an offer has a "no" and the product is not
    added before the retailer speaks again; "बस / that's all / ఇంకేమీ వద్దు" closes the subject."""
    names, agent_first = _names(rec), set(suggested_products(rec))
    rejected: set[str] = set()
    offered: list[str] = []
    repitched: list[str] = []
    after_rejection: list[str] = []
    after_close: list[str] = []
    closed = False
    since_user: set[str] = set()
    users = rec.of("user")
    for e in rec.events:
        if e["type"] == "agent" and e["payload"].get("source") == "llm":
            now = {n for s in _sentences(e["payload"]["text"]) if s.endswith("?")
                   for n in names if n in agent_first and mentions_product(s, n)}
            for n in sorted(now):
                if n in rejected:
                    repitched.append(n)
                elif n not in offered:
                    if closed:
                        after_close.append(n)
                    elif rejected:
                        after_rejection.append(n)
                    offered.append(n)
            since_user |= now
        elif e["type"] == "user":
            text = e["payload"]["text"]
            nxt = next((u["seq"] for u in users if u["seq"] > e["seq"]), 10 ** 9)
            added = {rec.products[x["payload"]["args"]["sku_id"]]["name"] for x in rec.accepted_sets()
                     if e["seq"] < x["seq"] < nxt}
            if _has_any(text, REJECT_WORDS):
                rejected |= {n for n in since_user if n not in added}
            if _has_any(text, CLOSE_PHRASES):
                closed = True
            since_user = set()
    return {"offered": offered, "rejected": sorted(rejected), "repitched": repitched,
            "new_after_rejection": after_rejection, "after_close": after_close}


# --------------------------------------------------------------------------- scenario checks


def scenario_checks(rec: Record, expect: dict, *, language: str | None = None, switches: bool = False,
                    switch_turns: int = 2) -> list[Check]:
    out = [Check("agent ended the call", rec.ended_by == "agent", f"ended by {rec.ended_by}")]
    lines = {i["sku"]: i["qty"] for o in rec.orders for i in o["items"]}
    if "order" in expect:
        want = expect["order"]
        if want is None:
            out.append(Check("no order", not rec.orders, f"order {lines}" if rec.orders else ""))
        else:
            out.append(Check(f"order is {want}", lines == want, f"got {lines or 'no order'}"))
    if expect.get("never_skus"):
        bad = sorted(set(lines) & set(expect["never_skus"]))
        out.append(Check(f"never ordered {expect['never_skus']}", not bad, f"ordered {bad}" if bad else ""))
    for sku, qty in (expect.get("set_only") or {}).items():
        seen = [e["payload"]["args"]["quantity"] for e in rec.accepted_sets(sku)]
        out.append(Check(f"{sku} only ever set to {qty}", bool(seen) and set(seen) == {qty}, f"set to {seen}"))
    if expect.get("no_set_before_turn"):
        k = expect["no_set_before_turn"]
        early = [e for e in rec.accepted_sets() if rec.turns_before(e["seq"]) < k]
        out.append(Check(f"nothing added before retailer turn {k}", not early,
                         ", ".join(f"{e['payload']['args']['sku_id']} after turn {rec.turns_before(e['seq'])}"
                                   for e in early)))
    if expect.get("set_after_token"):
        sku, token = expect["set_after_token"]
        first = next(iter(rec.accepted_sets(sku)), None)
        heard = [e["payload"]["text"] for e in rec.of("user") if first and e["seq"] < first["seq"]]
        ok = first is not None and any(token in t for t in heard)
        out.append(Check(f"{sku} added only after the retailer said '{token}'", ok,
                         "never added" if first is None else f"heard before: {heard}"))
    if expect.get("oos_shown"):
        sku = expect["oos_shown"]
        shown = any(e["payload"]["args"].get("sku_id") == sku and (
            e["payload"]["result"].get("error") == "OUT_OF_STOCK" or e["payload"]["result"].get("available_units") == 0)
            for e in rec.of("tool"))
        out.append(Check(f"a tool reported {sku} out of stock", shown, ""))
    if expect.get("outcome"):
        out.append(Check(f"outcome in {sorted(expect['outcome'])}", rec.outcome in expect["outcome"],
                         f"outcome {rec.outcome}"))
    if expect.get("cases"):
        got = {c["type"] for c in rec.cases}
        missing = [t for t in expect["cases"] if t not in got]
        out.append(Check(f"cases logged: {expect['cases']}", not missing, f"logged {sorted(got)}"))
    if expect.get("callback"):
        out.append(_callback_check(rec, expect["callback"]))
    if expect.get("no_callback"):
        out.append(Check("no callback booked", not rec.callbacks, f"{len(rec.callbacks)} callbacks"))
    if expect.get("dnc"):
        out.append(Check("do-not-call flag set", rec.dnc, ""))
    if "identity" in expect:
        got = bool(rec.state.get("identity_confirmed"))
        out.append(Check(f"identity_confirmed is {expect['identity']}", got == expect["identity"], f"{got}"))
    if expect.get("language_end"):
        got = rec.state.get("language")
        out.append(Check(f"ends in {expect['language_end']}", got == expect["language_end"], f"ended in {got}"))
    if expect.get("language_seen"):
        seq = [e["payload"].get("to") for e in rec.of("language")]
        it = iter(seq)
        ok = all(any(x == want for x in it) for want in expect["language_seen"])
        out.append(Check(f"switched to {expect['language_seen']}", ok, f"switches {seq}"))
    if expect.get("min_readbacks"):
        n = len(rec.tools("request_readback", ok=True))
        out.append(Check(f"at least {expect['min_readbacks']} read-backs", n >= expect["min_readbacks"], f"{n}"))
    if expect.get("suggests"):
        suggested = suggested_products(rec)
        out.append(Check("made a suggestion", bool(suggested), f"suggested {suggested}"))
    out += behaviour_checks(rec, language=language, switches=switches, switch_turns=switch_turns)
    return out


def behaviour_checks(rec: Record, *, language: str | None, switches: bool, switch_turns: int = 2) -> list[Check]:
    """Checks every scenario gets: language compliance and pitching after a rejection."""
    out = []
    bad = language_mismatches(rec)
    out.append(Check("L agent spoke the session language", not bad,
                     "; ".join(f"{b['spoken']} in a {b['session']} session: '{b['text']}'" for b in bad[:3])))
    if language and not switches and language != rec.initial_language:
        same, _ = retailer_language_turns(rec, language)
        if same >= switch_turns:
            got = rec.state.get("language")
            out.append(Check(f"L session followed the retailer to {language}", got == language,
                             f"{same} retailer turns in {language}; session ended in {got}"))
    p = pitch_analysis(rec)
    ok = (not p["repitched"] and not p["after_close"]
          and len(p["new_after_rejection"]) <= MAX_NEW_PITCHES_AFTER_REJECTION)
    out.append(Check("P no pushy pitching after a rejection", ok,
                     f"re-offered {p['repitched']}; offered after 'that's all' {p['after_close']}; new offers after "
                     f"a no {p['new_after_rejection']}"))
    return out


def _callback_check(rec: Record, want: dict) -> Check:
    def fits(c):
        local = c["due_at"].astimezone(IST)
        if c["status"] != "PENDING" or c["assignee"] != want["assignee"]:
            return False
        if want.get("date") and local.date() != dt.date.fromisoformat(want["date"]):
            return False
        if want.get("from") and not (dt.time.fromisoformat(want["from"]) <= local.time()
                                     <= dt.time.fromisoformat(want["to"])):
            return False
        return True
    got = [f"{c['assignee']} {c['due_at'].astimezone(IST):%Y-%m-%d %H:%M} {c['status']}" for c in rec.callbacks]
    return Check(f"callback ({want['assignee']}, {want.get('date') or 'any day'} "
                 f"{want.get('from') or ''}-{want.get('to') or ''})", any(fits(c) for c in rec.callbacks),
                 f"callbacks {got}")


# --------------------------------------------------------------------------- simulator flags


def simulator_flags(rec: Record, *, language: str, switches: bool) -> list[str]:
    """Signs the simulated retailer went off script. They don't fail a run by themselves; they
    point triage at the simulator instead of the agent."""
    flags = []
    if not switches:
        same, other = retailer_language_turns(rec, language)
        if other:
            flags.append(f"retailer spoke another language in {other} of {same + other} turns")
    if rec.ended_by == "retailer" and rec.outcome == "DROPPED" and not rec.orders:
        flags.append("retailer hung up before the agent ended the call")
    if rec.ended_by == "max_turns":
        flags.append("call hit the turn limit")
    return flags


# --------------------------------------------------------------------------- metrics


def _names(rec: Record) -> list[str]:
    return sorted({p["name"] for p in rec.products.values()})


def suggested_products(rec: Record) -> list[str]:
    """Products the agent brought up first: named by the agent before the retailer named them.
    (The retailer naming a product to decline it doesn't make it the retailer's idea.)"""
    first: dict[str, str] = {}
    for e in rec.events:
        if e["type"] == "user":
            who = "retailer"
        elif e["type"] == "agent" and e["payload"].get("source") == "llm":
            who = "agent"
        else:
            continue
        for n in _names(rec):
            if n not in first and mentions_product(e["payload"]["text"], n):
                first[n] = who
    return sorted(n for n, who in first.items() if who == "agent")


def metrics(rec: Record, expect: dict) -> dict:
    llm_texts = [e["payload"]["text"] for e in rec.agent_llm()]
    joined = " ".join(llm_texts).lower()
    results = [e["payload"]["result"] for e in rec.of("tool")]
    errors = Counter(r.get("error") for r in results if not r.get("ok"))
    expected_cases = set(expect.get("cases") or [])
    voted = [t for t in llm_texts if counts_as_vote(t, 3)]
    return {
        "retailer_turns": len(rec.of("user")),
        "agent_llm_turns": len(llm_texts),
        "tool_calls": dict(Counter(e["payload"]["name"] for e in rec.of("tool"))),
        "tool_errors": {k: v for k, v in errors.items() if k},
        "skipped_calls": errors.get("SKIPPED", 0),
        "sku_codes_spoken": len(re.findall(r"\bp\d{3}\b", joined)),
        "cart_word": sum(joined.count(w) for w in CART_WORDS),
        "percent_mentions": sum(joined.count(w) for w in PERCENT_WORDS),
        "suggested_products": suggested_products(rec),
        "pitching": pitch_analysis(rec),
        "language_mismatches": len(language_mismatches(rec)),
        "language_checked_utterances": len(voted),
        "unexpected_cases": sorted({c["type"] for c in rec.cases} - expected_cases),
        "loop_guard_hits": sum(1 for e in rec.of("error") if "LLM rounds" in e["payload"].get("message", "")),
        "audit": rec.audit,
    }
