"""The 10 tools (build-plan §6): schemas for the LLM and an executor over the domain services.

Every tool call is one database transaction. A refused call returns
{"ok": false, "error": CODE, "message": ..., hints} so the LLM can recover, never an
exception. Rules that protect money read the system's own transcript of the retailer
(state.user_turns), never an argument the LLM supplies (ADR-006).

Consequential outcomes are said by the backend, not the LLM (ADR-016): a placed order, a booked
callback, a registered complaint and a do-not-call request are confirmed to the retailer from
templates (effects "speak" ends the turn, "say" continues it), and the call ends where the
outcome is final.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
import uuid
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from salesagent.agent import requests, templates
from salesagent.agent.confirmation import MeaningJudge, _has_any, judge_reply, words_check
from salesagent.agent.numbers import numbers_in
from salesagent.agent.stages import allowed_tools
from salesagent.agent.state import CallState, PendingReconfirm, Readback
from salesagent.config import BusinessRules
from salesagent.db import models as m
from salesagent.domain import cart as carts
from salesagent.domain import cases, inventory, orders, sessions
from salesagent.domain.catalog import (
    alternatives,
    check_unit,
    get_product,
    mentioned_products,
    mentions_product,
    pack_key,
    pack_mentions,
)
from salesagent.domain.clock import IST
from salesagent.domain.errors import DomainError
from salesagent.languages import CODES
from salesagent.recommend.rules import History, suggest_quantity

log = logging.getLogger(__name__)
_SKUS = [f"P{n:03d}" for n in range(1, 21)]
OUTCOMES = ["ORDER_PLACED", "DECLINED", "CALLBACK_SCHEDULED", "ESCALATED", "WRONG_PARTY", "DO_NOT_CALL", "DROPPED"]
DOZEN_WORDS = {"dozen", "darjan", "दर्जन", "डज़न", "డజను", "డజన్"}
HALF_WORDS = {"half", "aadha", "आधा", "आधी", "అర"}

SCHEMAS: dict[str, dict] = {
    "confirm_identity": {
        "description": "Record whether the person on the call is from the retailer's shop.",
        "parameters": {"type": "object", "required": ["status"],
                       "properties": {"status": {"type": "string", "enum": ["confirmed", "wrong_party", "unsure"]}}},
    },
    "set_cart_item": {
        "description": "Set ONE product's quantity to an absolute number (0 removes it). Call it once per product; "
                       "if the retailer names several products, call it once for each. The retailer must have said "
                       "the pack and the quantity (or said yes to yours); otherwise ask.",
        "parameters": {"type": "object", "required": ["sku_id", "quantity", "unit", "raw_phrase"], "properties": {
            "sku_id": {"type": "string", "enum": _SKUS},
            "quantity": {"type": "integer", "minimum": 0, "description": "Final quantity, not a difference."},
            "unit": {"type": "string", "description": "Unit exactly as the retailer said it (piece, packet, box...)."},
            "raw_phrase": {"type": "string", "description": "The retailer's own words for this product."}}},
    },
    "check_item": {
        "description": "Live price, pack, stock and alternatives for one product. Use before quoting any price "
                       "or stock.",
        "parameters": {"type": "object", "required": ["sku_id"], "properties": {
            "sku_id": {"type": "string", "enum": _SKUS},
            "reported_shelf_stock": {"type": "integer", "minimum": 0,
                                     "description": "Units the retailer says are still on the shelf, if they said."}}},
    },
    "request_readback": {
        "description": "When the retailer has finished ordering (or asks to hear the order again), read the full "
                       "order back. It is spoken automatically, word for word. Never read the order back yourself.",
        "parameters": {"type": "object", "properties": {}},
    },
    "confirm_order": {
        "description": "Place the order after the retailer clearly agreed to the read-back. On success the system "
                       "confirms the order to the retailer and ends the call.",
        "parameters": {"type": "object", "required": ["cart_version"],
                       "properties": {"cart_version": {"type": "integer"}}},
    },
    "schedule_callback": {
        "description": "Book a call back from you at a time the retailer chose. Ask for the time first; never "
                       "invent one. The system confirms the time to the retailer. For a call from a person, use "
                       "log_case human_request instead.",
        "parameters": {"type": "object", "required": ["due_at", "reason"], "properties": {
            "due_at": {"type": "string", "description": "ISO 8601 in IST, e.g. 2026-11-20T17:00:00+05:30"},
            "reason": {"type": "string"}}},
    },
    "log_case": {
        "description": "Record a complaint, a request for a person, a discount request, or competitor/market "
                       "information. Not for a simple 'I don't want X'. The system tells the retailer it is noted.",
        "parameters": {"type": "object", "required": ["type", "summary"], "properties": {
            "type": {"type": "string",
                     "enum": ["complaint", "human_request", "discount_request", "market_insight", "other"]},
            "summary": {"type": "string"},
            "sku_ids": {"type": "array", "items": {"type": "string", "enum": _SKUS}}}},
    },
    "set_do_not_call": {
        "description": "The person asked not to be called again.",
        "parameters": {"type": "object", "required": ["reason"], "properties": {"reason": {"type": "string"}}},
    },
    "set_language": {
        "description": "Switch language when the retailer asks for another language.",
        "parameters": {"type": "object", "required": ["language_code"],
                       "properties": {"language_code": {"type": "string", "enum": ["hi-IN", "en-IN", "te-IN"]}}},
    },
    "end_call": {
        "description": "End the call. The goodbye is spoken automatically.",
        "parameters": {"type": "object", "required": ["outcome"],
                       "properties": {"outcome": {"type": "string", "enum": OUTCOMES}}},
    },
}


def openai_tools(names: list[str]) -> list[dict]:
    return [{"type": "function", "function": {"name": n, **SCHEMAS[n]}} for n in names]


_CALL = re.compile(r"call|कॉल|फ़ोन|फोन|కాల్|ఫోన్", re.I)


def _starts_with_no(text: str) -> bool:
    first = re.split(r"[\s,.!?।]+", (text or "").strip().lower(), maxsplit=1)[0]
    return first in {w.lower() for w in templates.words("decline")}


class ToolExecutor:
    def __init__(self, *, factory: sessionmaker[Session], rules: BusinessRules, state: CallState,
                 session_id: uuid.UUID, retailer_id: str, distributor_id: str, mode: str, judge: MeaningJudge,
                 clock: Callable[[], dt.datetime]):
        self.factory, self.rules, self.state = factory, rules, state
        self.session_id, self.retailer_id, self.distributor_id = session_id, retailer_id, distributor_id
        self.mode, self.judge, self.clock = mode, judge, clock

    def run(self, name: str, args: dict[str, Any]) -> tuple[dict, dict]:
        """Returns (result for the LLM, effects for the conversation: speak / say / language / end)."""
        effects: dict[str, Any] = {}
        if self.state.stage == "ENDED":
            return DomainError("CALL_ENDED", "The call has ended.").to_result(), effects
        if name not in SCHEMAS:
            return DomainError("UNKNOWN_TOOL", f"No tool {name}.").to_result(), effects
        if name not in allowed_tools(self.state.stage):
            return DomainError("NOT_ALLOWED_IN_STAGE", f"{name} is not available in stage {self.state.stage}.",
                               allowed=allowed_tools(self.state.stage)).to_result(), effects
        if "_invalid_json" in args:
            return DomainError("BAD_ARGUMENTS", "Arguments were not valid JSON.").to_result(), effects
        try:
            with self.factory.begin() as s:
                return getattr(self, f"_{name}")(s, effects, **args), effects
        except DomainError as e:
            return e.to_result(), effects
        except TypeError as e:
            return DomainError("BAD_ARGUMENTS", str(e)).to_result(), effects
        except Exception as e:  # noqa: BLE001
            # Contained, logged and reported to the LLM; never a crashed turn (dead air on a call,
            # review P3). The transaction above has rolled back, so nothing half-done is kept.
            log.exception("tool %s failed with %r", name, args)
            return DomainError("INTERNAL_ERROR", f"{name} failed ({type(e).__name__}). Apologise briefly and "
                                                 "continue; do not claim it succeeded.").to_result(), effects

    # ------------------------------------------------------------------ backend-authorised speech

    def _say(self, effects: dict, key: str, **values) -> str:
        """A sentence said now, after which the turn continues (an acknowledgement)."""
        text = templates.say(self.state.language, key, **values)
        effects.setdefault("say", []).append(text)
        return text

    def _finish(self, s, effects: dict, outcome: str, text: str, *, ack: str | None = None) -> str | None:
        """End the call with a final, backend-authorised sentence, unless the retailer raised a request
        that is still open (A14): then only `ack` is said, the call stays open, and the returned note
        tells the LLM what is left. A do-not-call ends regardless; an open complaint is logged first."""
        pending = self._pending()
        if pending and outcome != "DO_NOT_CALL":
            if ack:
                effects.setdefault("say", []).append(ack)
            self.state.stage = "CLOSE"
            return (f"Said to the retailer: '{ack}'. The call is not over: the retailer also asked for "
                    f"{requests.describe(pending)}. Do that now (the system confirms it to them), then call end_call.")
        if outcome == "DO_NOT_CALL":
            self._fulfil_pending(s, [k for k in pending if k == "complaint"])
            self.state.open_requests.clear()  # they want no calls: a person callback would contradict that
        call = sessions.end_session(s, self.session_id, outcome, self.clock())
        self.state.outcome, self.state.stage = call.outcome, "ENDED"
        effects["speak"], effects["end"] = text, True
        return None

    def _pending(self) -> list[str]:
        return [k for k in requests.KINDS if k in self.state.open_requests and not self.state.flags.get(k)]

    def _fulfil_pending(self, s, kinds: list[str]) -> list[str]:
        """The backend handles requests itself rather than let the call end without them (A14)."""
        for kind in kinds:
            words = self.state.open_requests.pop(kind, "")
            cases.log_case(s, session_id=self.session_id, retailer_id=self.retailer_id, case_type=kind,
                           summary=f"Raised by the retailer (logged by the system at the end of the call): {words}",
                           verified_party=self.state.identity_confirmed, now=self.clock(), rules=self.rules)
            self.state.flags[kind] = True
        return kinds

    def _when(self, due: dt.datetime) -> str:
        return templates.when(self.state.language, due, self.clock())

    # ------------------------------------------------------------------ identity

    def _confirm_identity(self, s, effects, status: str):
        if status == "confirmed":
            self.state.identity_confirmed, self.state.stage = True, "ORDER"
        elif status == "wrong_party":
            self.state.flags["wrong_party"], self.state.stage = True, "CLOSE"
        else:
            self.state.unsure_count += 1
            if self.state.unsure_count >= 2:
                self.state.flags["wrong_party"], self.state.stage = True, "CLOSE"
        return {"ok": True, "stage": self.state.stage}

    # ------------------------------------------------------------------ cart

    def _history(self, s, sku_id: str) -> m.PurchaseHistory | None:
        return s.scalar(select(m.PurchaseHistory).where(m.PurchaseHistory.retailer_id == self.retailer_id,
                                                        m.PurchaseHistory.sku_id == sku_id))

    def _set_cart_item(self, s, effects, sku_id: str, quantity: int, unit: str = "", raw_phrase: str = ""):
        product = get_product(s, sku_id)
        # Validate units, stock and MOQ first: asking "50, really?" and then "only 11 in stock" is absurd.
        available = inventory.available(s, self.distributor_id, sku_id)
        try:
            if quantity:
                check_unit(product, unit, self.state.last_user_text)
            carts.validate_quantity(product, quantity, available)
        except DomainError as e:
            if e.code == "OUT_OF_STOCK":
                e.hints["alternatives"] = alternatives(s, self.distributor_id, sku_id, self.rules.substitutes.order)
            raise
        current = self.state.cart.lines.get(sku_id)
        pending = self.state.pending_reconfirm
        answering_reconfirm = pending is not None and pending.sku_id == sku_id
        if quantity and current is None:
            self._require_retailer_asked(product)
        if quantity and not answering_reconfirm:
            if current is None:
                self._require_pack_stated(s, product)
            if current is None or current.quantity != quantity:
                self._require_quantity_stated(product, quantity)
        avg = getattr(self._history(s, sku_id), "avg_monthly_qty", 0)
        if quantity and quantity > carts.reconfirm_threshold(avg, self.rules):
            self._require_reconfirmation(product, quantity)
        cart = self.state.cart
        was_confirming = self.state.stage == "CONFIRM"
        line = carts.set_item(s, cart, distributor_id=self.distributor_id, sku_id=sku_id, quantity=quantity,
                              unit_said=unit, raw_phrase=raw_phrase, retailer_words=self.state.last_user_text,
                              substitutes_order=self.rules.substitutes.order)
        self.state.pending_reconfirm = None
        self.state.readback = None  # any change invalidates a read-back (§5 rule 3)
        if was_confirming:
            self.state.stage = "ORDER"
        quote = carts.quote(s, cart, self.distributor_id) if cart.lines else None
        result = {"ok": True, "cart_version": cart.version,
                  "line": None if line is None else {"sku_id": sku_id, "quantity": line.quantity},
                  "cart_total_inr": str(quote.total_inr) if quote else "0"}
        if was_confirming:
            result["note"] = ("The order changed after the read-back. Call request_readback now; never read it back "
                              "yourself.")
        return result

    def _evidence_turns(self, product: m.Product) -> list[str]:
        """The retailer's turns from the last one that named this product up to now: an answer to a
        clarifying question ("which one?" -> "200 ml") belongs to the request it clarifies."""
        turns = [t.text for t in self.state.user_turns]
        named = [i for i, t in enumerate(turns) if mentions_product(t, product.product_name)]
        return turns[named[-1]:] if named else turns[-1:]

    def _said_yes_to_agent(self) -> bool:
        return words_check(self.state.last_user_text, self.state.language)[0]

    def _answers_offer(self, product: m.Product) -> bool:
        """A quantity, with no "no", in reply to a question that offered exactly this product in at most
        this one pack, is asking for it: "Saffola Gold 5 litre ... क्या उसके 6 पीस चाहिए?" -> "2 piece चाहिए".
        Live A0 (2026-12-09): refused twice because the reply had no yes-word, and the LLM then told the
        retailer it had noted the item. Several products or packs offered, or a no, stay ambiguous."""
        agent, reply = self.state.last_agent_text, self.state.last_user_text
        if "?" not in agent or mentioned_products(agent) != {product.product_name}:
            return False
        offered_packs, key = pack_mentions(agent), pack_key(product.pack_size_label)
        if offered_packs and offered_packs != {key}:
            return False
        if mentioned_products(reply) - {product.product_name}:
            return False  # they named something else: "Parachute 500 ml के 2 पीस भी" is not a yes to Oats (Phase 4)
        return bool(numbers_in(reply)) and not _has_any(reply, templates.words("decline"))

    def _require_retailer_asked(self, product: m.Product) -> None:
        """A new line needs the retailer's own words behind it: they named the product in this call,
        or said yes to the agent's suggestion of it, or are answering a reconfirmation about it.
        (Phase 4 real-LLM run: 'Parachute 500 ml के 2 पीस भी' made the model add Oats too. Phase 5
        baseline: requiring the name in the *last* turn refused answers to the agent's own
        questions 30 times, e.g. "how many pieces?" -> "12 pieces".)"""
        p = self.state.pending_reconfirm
        if any(mentions_product(t.text, product.product_name) for t in self.state.user_turns):
            return
        if p and p.sku_id == product.sku_id:
            return
        if self._said_yes_to_agent() and mentions_product(self.state.last_agent_text, product.product_name):
            return
        if self._answers_offer(product):
            return
        raise DomainError("ITEM_NOT_REQUESTED",
                          f"The retailer has not asked for {product.product_name} {product.pack_size_label} in their "
                          "own words. Ask them before adding it.")

    def _require_pack_stated(self, s, product: m.Product) -> None:
        """For a product sold in several packs, the retailer must have said which one (or said yes
        to a question naming it). Baseline CS12: 'small Parachute bottle' was added as 200 ml."""
        packs = s.scalars(select(m.Product.pack_size_label).where(m.Product.product_name == product.product_name)).all()
        key = pack_key(product.pack_size_label)
        if len(packs) < 2 or key is None:
            return
        heard = set().union(*(pack_mentions(t) for t in self._evidence_turns(product)))
        if key in heard:
            return
        agent_offered = key in pack_mentions(self.state.last_agent_text)
        shown = numbers_in(product.pack_size_label)  # the number as the pack is named: 1 for "1 litre"
        answered = bool(shown) and shown[0] in numbers_in(self.state.last_user_text)
        if agent_offered and (self._said_yes_to_agent() or answered):
            return  # "Saffola Gold 5 litre, 6 packs?" -> "yes"; or "200, 500 or 1 litre?" -> "500 वाला"
        if agent_offered and self._answers_offer(product):
            return  # "Saffola Gold 5 litre, 6 packs?" -> "2 piece चाहिए" (live A0)
        options = ", ".join(sorted(packs))
        raise DomainError("PACK_NOT_STATED", f"{product.product_name} comes in {options}. Ask which pack they "
                                             "want; do not choose for them.", packs=sorted(packs))

    def _require_quantity_stated(self, product: m.Product, quantity: int) -> None:
        """A quantity must come from the retailer: said in their words for this product, or agreed to
        when the agent proposed it. Never inferred (baseline CS11: 'a few more than last time' -> 2)."""
        turns = self._evidence_turns(product)
        said = {n for t in turns for n in numbers_in(t)}
        if quantity in said:
            return
        words = {w for t in turns for w in t.lower().split()}
        if words & DOZEN_WORDS:
            multiples = {12 * int(n) for n in said if float(n).is_integer()} | {12}
            if words & HALF_WORDS:
                multiples.add(6)
            if quantity in multiples:
                return
        if self._said_yes_to_agent() and quantity in numbers_in(self.state.last_agent_text):
            return
        raise DomainError("QUANTITY_NOT_STATED", f"The retailer has not said {quantity} for {product.product_name} "
                                                 f"{product.pack_size_label}. Ask how many {product.selling_unit}s "
                                                 "they want; never work it out yourself.")

    def _require_reconfirmation(self, product: m.Product, quantity: int) -> None:
        """§7b: an unusual quantity is accepted only once the retailer's own next turn restates it."""
        p, turns = self.state.pending_reconfirm, len(self.state.user_turns)
        if p and p.sku_id == product.sku_id and p.quantity == quantity and p.raised_at_turn == turns - 1:
            reply = self.state.last_user_text
            said = numbers_in(reply)
            if quantity in said:
                return
            if not said and words_check(reply, self.state.language)[0] \
                    and self.judge.classify(p.question, reply) == "CONFIRM":
                return
        question = f"{quantity} x {product.product_name} {product.pack_size_label}, correct?"
        self.state.pending_reconfirm = PendingReconfirm(sku_id=product.sku_id, quantity=quantity,
                                                        raised_at_turn=turns, question=question)
        raise DomainError("NEEDS_RECONFIRM",
                          f"{quantity} is much more than this retailer usually orders. Ask them to say the quantity "
                          f"for {product.product_name} {product.pack_size_label} again, then call set_cart_item again.")

    def _check_item(self, s, effects, sku_id: str, reported_shelf_stock: int | None = None):
        if reported_shelf_stock is not None and (not isinstance(reported_shelf_stock, int) or reported_shelf_stock < 0):
            raise DomainError("BAD_ARGUMENTS", "reported_shelf_stock must be a whole number, 0 or more.")
        p = get_product(s, sku_id)
        units = inventory.available(s, self.distributor_id, sku_id)
        out = {"ok": True, "sku_id": sku_id, "name": p.product_name, "pack": p.pack_size_label,
               "selling_unit": p.selling_unit, "billing_price_inr": str(p.billing_price_inr), "mrp_inr": str(p.mrp_inr),
               "available_units": units, "stock_status": inventory.status_for(units, self.rules)}
        if units < p.moq_units:
            out["alternatives"] = alternatives(s, self.distributor_id, sku_id, self.rules.substitutes.order)
        h = self._history(s, sku_id)
        if h is not None:
            freq = s.get(m.RetailerPreference, self.retailer_id).purchase_frequency_days
            sug = suggest_quantity(History(sku_id, h.last_qty, h.prev_qty, h.avg_monthly_qty, h.days_since_last_order),
                                   purchase_frequency_days=freq, moq=p.moq_units, available_units=units,
                                   rules=self.rules, reported_shelf_stock=reported_shelf_stock)
            out["suggested_qty"], out["suggestion_note"] = sug.quantity, sug.note
        return out

    # ------------------------------------------------------------------ read-back and confirmation

    def _request_readback(self, s, effects):
        quote = carts.quote(s, self.state.cart, self.distributor_id)
        if quote.issues:
            raise DomainError("LINE_ISSUES", "Some lines are no longer valid; fix them before reading back.",
                              lines=quote.issues)
        lines = [{"name": x.name, "pack": x.pack, "quantity": x.quantity, "selling_unit": x.selling_unit}
                 for x in quote.lines]
        text = templates.readback(self.state.language, lines, quote.total_inr)
        allowed = {x.quantity for x in quote.lines} | {int(x.unit_price_inr) for x in quote.lines}
        allowed |= {int(x.line_value_inr) for x in quote.lines} | {int(quote.total_inr)}
        allowed |= {n for x in quote.lines for n in numbers_in(x.pack)}
        self.state.readback = Readback(version=quote.cart_version, text=text,
                                       prices={x.sku_id: str(x.unit_price_inr) for x in quote.lines},
                                       numbers=sorted(allowed),
                                       status="completed" if self.mode != "voice" else "pending",
                                       turn_index=len(self.state.user_turns))
        self.state.stage = "CONFIRM"
        self.state.confirm_refusals = 0
        effects["speak"] = text
        return {"ok": True, "cart_version": quote.cart_version,
                "note": "The read-back was spoken word for word. Do not repeat it; wait for the retailer's answer."}

    def _read_back_instead(self, s, effects, why: str) -> dict:
        """Attempting to commit or close an order without a valid read-back: the backend reads the
        current order back rather than just refusing (baseline S5/CS17: the LLM imitated the
        read-back, skipped confirm_order and told the retailer the order was placed)."""
        done = self._request_readback(s, effects)
        return {"ok": False, "error": "READBACK_REQUIRED", "readback": True, "cart_version": done["cart_version"],
                "message": f"{why} The current order was just read back to the retailer, word for word. Wait for "
                           "their clear yes, then call confirm_order. Never say the order is placed."}

    def _order_products(self, s) -> set[str]:
        return {get_product(s, sku).product_name for sku in self.state.cart.lines}

    def _confirm_order(self, s, effects, cart_version: int):
        st, rb = self.state, self.state.readback
        if rb is None or cart_version != st.cart.version or rb.version != st.cart.version or rb.status != "completed":
            if not st.cart.lines:
                raise DomainError("EMPTY_CART", "There is nothing in the order.")
            return self._read_back_instead(s, effects, "The retailer has not heard the current order read back.")
        if len(st.user_turns) <= rb.turn_index:
            raise DomainError("NO_EXPLICIT_YES", "The retailer has not answered the read-back yet.")
        verdict = judge_reply(question=rb.text, reply=st.last_user_text, language=st.language,
                              allowed_numbers=set(rb.numbers), judge=self.judge,
                              order_products=self._order_products(s))
        if not verdict.ok:
            st.confirm_refusals += 1
            limit = self.rules.conversation.max_confirm_refusals
            if st.confirm_refusals >= limit:
                return self._hand_over_unconfirmed(s, effects)
            if st.confirm_refusals == limit - 1:
                quote = carts.quote(s, st.cart, self.distributor_id)
                effects["speak"] = templates.say(st.language, "confirm_prompt", total=templates.inr(quote.total_inr))
                return {"ok": False, "error": "NO_EXPLICIT_YES", "checks": verdict.checks,
                        "message": "A direct yes-or-no question about the order was just asked. Wait for the answer."}
            raise DomainError("NO_EXPLICIT_YES", "That was not a clear yes. Ask directly: shall I place the order, "
                                                 "yes or no?", checks=verdict.checks)
        try:
            order = orders.commit_order(s, session_id=self.session_id, cart=st.cart,
                                        agreed_prices={k: Decimal(v) for k, v in rb.prices.items()},
                                        confirmation_text=st.last_user_text, language=st.language, rules=self.rules,
                                        now=self.clock())
        except DomainError as e:
            if e.code in ("STOCK_CHANGED", "PRICE_CHANGED"):
                st.readback, st.stage = None, "ORDER"
            raise
        st.order_id, st.order_value_inr = str(order.order_id), str(order.order_value_inr)
        note = self._finish(s, effects, "ORDER_PLACED",
                            templates.closing(st.language, "ORDER_PLACED", order.order_value_inr),
                            ack=templates.say(st.language, "ack_order", value=templates.inr(order.order_value_inr)))
        return {"ok": True, "order_id": st.order_id, "order_value_inr": st.order_value_inr,
                "note": note or "Order placed; the confirmation was spoken and the call has ended."}

    def _hand_over_unconfirmed(self, s, effects) -> dict:
        """F8: after repeated unclear answers to the same read-back, stop asking. A person calls to
        confirm; nothing is ordered (baseline CS17/te: ten identical questions, then a dropped call)."""
        st = self.state
        quote = carts.quote(s, st.cart, self.distributor_id)
        cases.log_case(s, session_id=self.session_id, retailer_id=self.retailer_id, case_type="human_request",
                       summary=f"Order of ₹{templates.inr(quote.total_inr)} could not be confirmed by phone after "
                               f"{st.confirm_refusals} attempts; please call to confirm.",
                       sku_ids=sorted(st.cart.lines), verified_party=st.identity_confirmed, now=self.clock(),
                       rules=self.rules)
        st.flags["human_request"] = True
        self._fulfil_pending(s, self._pending())
        cb = cases.pending_callback(s, self.session_id)
        self._finish(s, effects, "ESCALATED",
                     templates.say(st.language, "closing_unconfirmed", when=self._when(cb.due_at)))
        return {"ok": False, "error": "HANDED_TO_PERSON",
                "message": "The order could not be confirmed; a person will call back. The call has ended."}

    # ------------------------------------------------------------------ cases and call control

    def _schedule_callback(self, s, effects, due_at: str, reason: str):
        try:
            when = dt.datetime.fromisoformat(due_at)
        except ValueError:
            raise DomainError("INVALID_TIME", "due_at must be an ISO 8601 date-time.") from None
        when = when if when.tzinfo else when.replace(tzinfo=IST)
        # Callbacks the LLM books are the AI's own; a person is reached only through log_case
        # human_request (baseline A3: 14 'call me later' callbacks were given to a sales rep).
        cb = cases.schedule_callback(s, session_id=self.session_id, retailer_id=self.retailer_id, due_at=when,
                                     reason=reason, assignee="ai", now=self.clock(), rules=self.rules)
        self.state.flags["callback"] = True
        self.state.callback_at = cb.due_at.astimezone(IST).isoformat()
        result = {"ok": True, "callback_id": cb.id, "due_at": self.state.callback_at}
        if self.state.cart.lines and not self.state.order_id:
            # An order is in progress: finish it (read back, confirm) before closing (review P4).
            said = self._say(effects, "ack_callback", when=self._when(cb.due_at))
            result["note"] = f"Said to the retailer: '{said}'. Finish the current order: read it back and get a yes."
        else:
            lang, when = self.state.language, self._when(cb.due_at)
            note = self._finish(s, effects, "CALLBACK_SCHEDULED", templates.say(lang, "closing_callback", when=when),
                                ack=templates.say(lang, "ack_callback", when=when))
            result["note"] = note or "The time was confirmed to the retailer and the call has ended."
        return result

    def _log_case(self, s, effects, type: str, summary: str, sku_ids: list[str] | None = None):
        first = not self.state.flags.get(type)
        case = cases.log_case(s, session_id=self.session_id, retailer_id=self.retailer_id, case_type=type,
                              summary=summary, sku_ids=sku_ids, verified_party=self.state.identity_confirmed,
                              now=self.clock(), rules=self.rules)
        self.state.flags[type] = True
        self.state.open_requests.pop(type, None)  # A14: this request is handled
        result = {"ok": True, "case_id": case.id, "needs_human": case.needs_human}
        if type == "human_request":
            cb = cases.pending_callback(s, self.session_id)
            if not self.state.cart.lines or self.state.order_id:
                lang, when = self.state.language, self._when(cb.due_at)
                note = self._finish(s, effects, "ESCALATED", templates.say(lang, "closing_human", when=when),
                                    ack=templates.say(lang, "ack_human", when=when))
                result["note"] = note or ("A person will call back; this was told to the retailer and the call has "
                                          "ended.")
                return result
            said = self._say(effects, "ack_human", when=self._when(cb.due_at))
        elif first:
            said = self._say(effects, f"ack_{type}")
        else:
            return result
        result["note"] = f"Said to the retailer: '{said}'. Do not repeat it; continue with anything else they said."
        return result

    def _set_do_not_call(self, s, effects, reason: str):
        """D1, refined: a permanent opt-out ("never call me", "कभी कॉल मत करना") is honoured at once.
        Turning down a call back ("no thanks, no need to call again", "ज़रूरत नहीं") is not an opt-out:
        only that callback is declined. A bare "again" is explicit unless it answers our offer.
        Anything else is clarified once, and a "no" to the clarification is respected."""
        st = self.state
        said = st.last_user_text
        permanent = _has_any(said, templates.words("dnc_permanent"))
        offered = "?" in st.last_agent_text and bool(_CALL.search(st.last_agent_text))
        soft = templates.words("callback_decline")
        about_calling = any(_has_any(c, soft) and _CALL.search(c) for c in re.split(r"[,.;!?।॥]+", said))
        if not permanent and (about_calling or (offered and _has_any(said, soft))):
            # "No need to call again (for this)" declines a call back, offered or not; only a permanent marker
            # opts out (fresh holdout HX5/te: "no need to call again, I'm happy with your normal calls" was
            # recorded as do-not-call because no offer had been made yet).
            st.flags["callback_offered"] = True
            raise DomainError("CALLBACK_DECLINED", "They turned down a call back, not all future calls. Do not set "
                                                   "do-not-call; end the call with DECLINED.")
        explicit = permanent or (bool(_has_any(said, templates.words("dnc_again"))) and not offered)
        if not explicit and not self.state.flags.get("dnc_clarify_asked"):
            self.state.flags["dnc_clarify_asked"] = True
            raise DomainError("DNC_UNCLEAR", "It is not clear they never want to be called. Ask once, briefly: "
                                             "should we stop calling them altogether? If yes, call set_do_not_call "
                                             "again; if they only meant this topic, carry on.")
        if not explicit and not words_check(said, self.state.language)[0] and _starts_with_no(said):
            # The answer to our question was "no" (regression R2: "No, just don't call back" became a
            # permanent do-not-call). Respect what they asked, not more.
            raise DomainError("DNC_NOT_WANTED", "They said they do not want calls stopped altogether. Do not set "
                                                "do-not-call. Do not offer a call back again; close politely with "
                                                "end_call.")
        kind = cases.request_do_not_call(s, session_id=self.session_id, retailer_id=self.retailer_id, reason=reason,
                                         identity_confirmed=self.state.identity_confirmed, now=self.clock())
        self.state.flags["do_not_call"] = True
        self._finish(s, effects, "DO_NOT_CALL", templates.closing(self.state.language, "DO_NOT_CALL"))
        return {"ok": True, "recorded_as": kind, "note": "Confirmed to the retailer; the call has ended."}

    def _set_language(self, s, effects, language_code: str):
        enabled = {CODES[name] for name in self.rules.calling.enabled_languages}
        if language_code not in enabled:
            raise DomainError("UNSUPPORTED_LANGUAGE", f"{language_code} is not enabled.", enabled=sorted(enabled))
        self.state.language, self.state.lang_streak = language_code, (None, 0)
        effects["language"] = language_code
        return {"ok": True, "language": language_code}

    def _end_call(self, s, effects, outcome: str):
        st = self.state
        if outcome == "ORDER_PLACED" and not st.order_id and st.cart.lines:
            return self._read_back_instead(s, effects, "No order has been placed yet.")
        if outcome == "DO_NOT_CALL" and not st.flags.get("do_not_call"):
            if st.flags.get("dnc_clarify_asked"):
                outcome = "DECLINED"  # they turned down a full stop (D1): end the call, record no do-not-call
                st.flags["callback_offered"] = True
            else:
                raise DomainError("OUTCOME_MISMATCH", "No do-not-call is recorded. If they asked not to be called "
                                                      "again, call set_do_not_call; otherwise end with DECLINED.")
        if outcome == "CALLBACK_SCHEDULED" and not st.callback_at:
            raise DomainError("OUTCOME_MISMATCH", "No callback is booked. Ask which day and time suits them, then "
                                                  "call schedule_callback; the system confirms the time.")
        pending = self._pending()
        if pending and outcome != "WRONG_PARTY":
            # A14: the call does not end with a request unhandled. First the LLM is told; if it tries to
            # end again, the backend records the request itself so nothing is lost.
            if not st.flags.get("requests_reminded"):
                st.flags["requests_reminded"] = True
                raise DomainError("OPEN_REQUESTS", f"Not yet: the retailer also asked for {requests.describe(pending)}."
                                                   " Do that first; the system confirms it to them.", open=pending)
            self._fulfil_pending(s, pending)
            if "human_request" in pending and outcome in ("DECLINED", "CALLBACK_SCHEDULED"):
                outcome = "ESCALATED"
        if outcome == "ESCALATED" and not st.flags.get("human_request"):
            raise DomainError("OUTCOME_MISMATCH", "Nobody has been asked to call them. If they want a person, call "
                                                  "log_case human_request; otherwise end with the outcome that "
                                                  "happened.")
        if outcome == "DECLINED" and not any(st.flags.get(f) for f in ("callback_offered", "callback", "do_not_call",
                                                                        "wrong_party")):
            # F4: offer a call another day once before giving up ("not today" is not "never").
            st.flags["callback_offered"] = True
            raise DomainError("CALLBACK_NOT_OFFERED",
                              "Before ending, offer once to call back another day and ask when. If they agree, call "
                              "schedule_callback with their time. If they refuse, or you already offered and they "
                              "refused, call end_call DECLINED again.")
        # Refuses outcomes the data contradicts (L1); records what the data shows for a drop (S6).
        call = sessions.end_session(s, self.session_id, outcome, self.clock())
        st.outcome, st.stage = call.outcome, "ENDED"
        value = Decimal(st.order_value_inr) if st.order_value_inr else None
        text = templates.closing(st.language, call.outcome, value)
        cb = cases.pending_callback(s, self.session_id)
        if cb is not None and call.outcome in ("CALLBACK_SCHEDULED", "ESCALATED"):
            key = "closing_human" if cb.assignee == "human" else "closing_callback"
            text = templates.say(st.language, key, when=self._when(cb.due_at))
        effects["speak"], effects["end"] = text, True
        return {"ok": True}
