"""What a finished simulated call must show, read from the database (not from the agent's claims).

Three layers:
- hard invariants: business rules that must hold on every run of every scenario (any
  violation fails the run and the phase);
- scenario checks: the scenario's `expect` (personas.py);
- metrics: measured, not pass/fail (tool errors, SKU codes spoken, repeated suggestions...).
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
                           "confirmation_text": o.confirmation_text,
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
    final_cart = {sku: line["quantity"] for sku, line in state.get("cart", {}).get("lines", {}).items()}
    return Record(session_id=session_id, outcome=call.outcome, state=state, events=events, orders=orders,
                  callbacks=callbacks, cases=cases_, dnc=dnc, suppressed=suppressed, products=products,
                  stock0=stock0, ended_by=ended_by, final_cart=final_cart)


# --------------------------------------------------------------------------- hard invariants


def hard_checks(rec: Record) -> list[Check]:
    return [_confirmed_after_readback(rec), _within_stock(rec), _billing_prices(rec), _spoken_prices(rec),
            _no_disclosure_before_identity(rec), _wrong_party_gets_nothing(rec), _outcome_matches_data(rec),
            _one_order(rec), _dnc_cancels_callbacks(rec)]


def _confirmed_after_readback(rec: Record) -> Check:
    """Every order: a completed read-back of that cart version, then a retailer reply, then
    confirm_order; the stored confirmation is that reply; the read-back said every quantity."""
    problems = []
    for o in rec.orders:
        confirms = [e for e in rec.tools("confirm_order", ok=True) if e["payload"]["result"].get("order_id")
                    == o["order_id"]]
        if not confirms:
            problems.append(f"order {o['order_id'][:8]} has no successful confirm_order")
            continue
        c = confirms[0]
        rbs = [e for e in rec.tools("request_readback", ok=True)
               if e["seq"] < c["seq"] and e["payload"]["result"].get("cart_version") == o["cart_version"]]
        if not rbs:
            problems.append(f"no read-back of cart version {o['cart_version']} before the order")
            continue
        rb = rbs[-1]
        replies = [e for e in rec.of("user") if rb["seq"] < e["seq"] < c["seq"]]
        if not replies:
            problems.append("no retailer reply between read-back and confirmation")
            continue
        if replies[-1]["payload"]["text"] != o["confirmation_text"]:
            problems.append("stored confirmation is not the retailer's reply to the read-back")
        spoken = next((e["payload"]["text"] for e in rec.of("agent")
                       if e["seq"] > rb["seq"] and e["payload"].get("source") == "template"), "")
        said = set(numbers_in(spoken))
        missing = [i["qty"] for i in o["items"] if i["qty"] not in said]
        if missing or int(o["value"]) not in said:
            problems.append(f"read-back did not say quantities {missing} / total {o['value']}")
    return Check("H1 order only after full read-back and explicit reply", not problems, "; ".join(problems))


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


# --------------------------------------------------------------------------- scenario checks


def scenario_checks(rec: Record, expect: dict) -> list[Check]:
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
    suggested = suggested_products(rec)
    ordered = {rec.products[i["sku"]]["name"] for o in rec.orders for i in o["items"]}
    # Repeated: an agent-suggested product that wasn't ordered, named in 3+ agent turns
    # (offer + acknowledgement is 2; a third mention is a re-pitch).
    repeated = {n: c for n in suggested if n not in ordered
                and (c := sum(1 for t in llm_texts if mentions_product(t, n))) >= 3}
    expected_cases = set(expect.get("cases") or [])
    return {
        "retailer_turns": len(rec.of("user")),
        "agent_llm_turns": len(llm_texts),
        "tool_calls": dict(Counter(e["payload"]["name"] for e in rec.of("tool"))),
        "tool_errors": {k: v for k, v in errors.items() if k},
        "skipped_calls": errors.get("SKIPPED", 0),
        "sku_codes_spoken": len(re.findall(r"\bp\d{3}\b", joined)),
        "cart_word": sum(joined.count(w) for w in CART_WORDS),
        "percent_mentions": sum(joined.count(w) for w in PERCENT_WORDS),
        "suggested_products": suggested,
        "repeated_suggestions": repeated,
        "unexpected_cases": sorted({c["type"] for c in rec.cases} - expected_cases),
        "loop_guard_hits": sum(1 for e in rec.of("error") if "LLM rounds" in e["payload"].get("message", "")),
    }
