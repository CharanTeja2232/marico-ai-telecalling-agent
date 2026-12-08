"""The 10 tools (build-plan §6): schemas for the LLM and an executor over the domain services.

Every tool call is one database transaction. A refused call returns
{"ok": false, "error": CODE, "message": ..., hints} so the LLM can recover, never an
exception. Rules that protect money read the system's own transcript of the retailer
(state.user_turns), never an argument the LLM supplies (ADR-006).
"""

from __future__ import annotations

import datetime as dt
import logging
import uuid
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from salesagent.agent import templates
from salesagent.agent.confirmation import MeaningJudge, judge_reply, words_check
from salesagent.agent.numbers import numbers_in
from salesagent.agent.stages import allowed_tools
from salesagent.agent.state import CallState, PendingReconfirm, Readback
from salesagent.config import BusinessRules
from salesagent.db import models as m
from salesagent.domain import cart as carts
from salesagent.domain import cases, inventory, orders, sessions
from salesagent.domain.catalog import alternatives, check_unit, get_product, mentions_product
from salesagent.domain.clock import IST
from salesagent.domain.errors import DomainError
from salesagent.languages import CODES
from salesagent.recommend.rules import History, suggest_quantity

log = logging.getLogger(__name__)
_SKUS = [f"P{n:03d}" for n in range(1, 21)]
OUTCOMES = ["ORDER_PLACED", "DECLINED", "CALLBACK_SCHEDULED", "ESCALATED", "WRONG_PARTY", "DO_NOT_CALL", "DROPPED"]

SCHEMAS: dict[str, dict] = {
    "confirm_identity": {
        "description": "Record whether the person on the call is from the retailer's shop.",
        "parameters": {"type": "object", "required": ["status"],
                       "properties": {"status": {"type": "string", "enum": ["confirmed", "wrong_party", "unsure"]}}},
    },
    "set_cart_item": {
        "description": "Set ONE product's quantity to an absolute number (0 removes it). Call it once per product; "
                       "if the retailer names several products, call it once for each.",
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
                       "order back. It is spoken automatically, word for word.",
        "parameters": {"type": "object", "properties": {}},
    },
    "confirm_order": {
        "description": "Place the order after the retailer clearly agreed to the read-back.",
        "parameters": {"type": "object", "required": ["cart_version"],
                       "properties": {"cart_version": {"type": "integer"}}},
    },
    "schedule_callback": {
        "description": "Book a call back at a time the retailer chose. Ask for the time first; never invent one.",
        "parameters": {"type": "object", "required": ["due_at", "reason", "assignee"], "properties": {
            "due_at": {"type": "string", "description": "ISO 8601 in IST, e.g. 2026-11-20T17:00:00+05:30"},
            "reason": {"type": "string"},
            "assignee": {"type": "string", "enum": ["ai", "human"]}}},
    },
    "log_case": {
        "description": "Record a complaint, a request for a person, a discount request, or competitor/market "
                       "information. Not for a simple 'I don't want X'.",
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


class ToolExecutor:
    def __init__(self, *, factory: sessionmaker[Session], rules: BusinessRules, state: CallState,
                 session_id: uuid.UUID, retailer_id: str, distributor_id: str, mode: str, judge: MeaningJudge,
                 clock: Callable[[], dt.datetime]):
        self.factory, self.rules, self.state = factory, rules, state
        self.session_id, self.retailer_id, self.distributor_id = session_id, retailer_id, distributor_id
        self.mode, self.judge, self.clock = mode, judge, clock

    def run(self, name: str, args: dict[str, Any]) -> tuple[dict, dict]:
        """Returns (result for the LLM, effects for the conversation: speak / language / end)."""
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
        if quantity and sku_id not in self.state.cart.lines:
            self._require_retailer_asked(product)
        avg = getattr(self._history(s, sku_id), "avg_monthly_qty", 0)
        if quantity and quantity > carts.reconfirm_threshold(avg, self.rules):
            self._require_reconfirmation(product, quantity)
        cart = self.state.cart
        line = carts.set_item(s, cart, distributor_id=self.distributor_id, sku_id=sku_id, quantity=quantity,
                              unit_said=unit, raw_phrase=raw_phrase, retailer_words=self.state.last_user_text,
                              substitutes_order=self.rules.substitutes.order)
        self.state.pending_reconfirm = None
        self.state.readback = None  # any change invalidates a read-back (§5 rule 3)
        if self.state.stage == "CONFIRM":
            self.state.stage = "ORDER"
        quote = carts.quote(s, cart, self.distributor_id) if cart.lines else None
        return {"ok": True, "cart_version": cart.version,
                "line": None if line is None else {"sku_id": sku_id, "quantity": line.quantity},
                "cart_total_inr": str(quote.total_inr) if quote else "0"}

    def _require_retailer_asked(self, product: m.Product) -> None:
        """A new line needs the retailer's own words behind it: they named the product, or said
        yes to the agent's suggestion of it, or are answering a reconfirmation about it.
        (Phase 4 real-LLM run: 'Parachute 500 ml के 2 पीस भी' made the model add Oats too.)"""
        said, p = self.state.last_user_text, self.state.pending_reconfirm
        if mentions_product(said, product.product_name):
            return
        if p and p.sku_id == product.sku_id:
            return
        if words_check(said, self.state.language)[0] and mentions_product(self.state.last_agent_text,
                                                                           product.product_name):
            return
        raise DomainError("ITEM_NOT_REQUESTED",
                          f"The retailer has not asked for {product.product_name} {product.pack_size_label} in their "
                          "own words. Ask them before adding it.")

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
        effects["speak"] = text
        return {"ok": True, "cart_version": quote.cart_version,
                "note": "The read-back was spoken word for word. Do not repeat it; wait for the retailer's answer."}

    def _confirm_order(self, s, effects, cart_version: int):
        st, rb = self.state, self.state.readback
        if cart_version != st.cart.version:
            raise DomainError("STALE_CART_VERSION", f"The order is now at version {st.cart.version}; read it back.")
        if rb is None or rb.version != cart_version or rb.status != "completed":
            raise DomainError("READBACK_INCOMPLETE", "The full read-back has not been heard; call request_readback.")
        if len(st.user_turns) <= rb.turn_index:
            raise DomainError("NO_EXPLICIT_YES", "The retailer has not answered the read-back yet.")
        verdict = judge_reply(question=rb.text, reply=st.last_user_text, language=st.language,
                              allowed_numbers=set(rb.numbers), judge=self.judge)
        if not verdict.ok:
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
        st.order_id, st.order_value_inr, st.stage = str(order.order_id), str(order.order_value_inr), "CLOSE"
        return {"ok": True, "order_id": st.order_id, "order_value_inr": st.order_value_inr}

    # ------------------------------------------------------------------ cases and call control

    def _schedule_callback(self, s, effects, due_at: str, reason: str, assignee: str):
        try:
            when = dt.datetime.fromisoformat(due_at)
        except ValueError:
            raise DomainError("INVALID_TIME", "due_at must be an ISO 8601 date-time.") from None
        when = when if when.tzinfo else when.replace(tzinfo=IST)
        cb = cases.schedule_callback(s, session_id=self.session_id, retailer_id=self.retailer_id, due_at=when,
                                     reason=reason, assignee=assignee, now=self.clock(), rules=self.rules)
        self.state.flags["callback"] = True
        result = {"ok": True, "callback_id": cb.id, "due_at": cb.due_at.astimezone(IST).isoformat()}
        if self.state.cart.lines:
            # An order is in progress: finish it (read back, confirm) before closing. Moving to
            # CLOSE here stranded the items with no way to read them back (review P4).
            result["note"] = "Callback booked. Finish the current order first: read it back and get a yes."
        elif self.state.stage != "CONFIRM":
            self.state.stage = "CLOSE"
        return result

    def _log_case(self, s, effects, type: str, summary: str, sku_ids: list[str] | None = None):
        case = cases.log_case(s, session_id=self.session_id, retailer_id=self.retailer_id, case_type=type,
                              summary=summary, sku_ids=sku_ids, verified_party=self.state.identity_confirmed,
                              now=self.clock(), rules=self.rules)
        self.state.flags[type] = True
        return {"ok": True, "case_id": case.id, "needs_human": case.needs_human}

    def _set_do_not_call(self, s, effects, reason: str):
        kind = cases.request_do_not_call(s, session_id=self.session_id, retailer_id=self.retailer_id, reason=reason,
                                         identity_confirmed=self.state.identity_confirmed, now=self.clock())
        self.state.flags["do_not_call"], self.state.stage = True, "CLOSE"
        return {"ok": True, "recorded_as": kind}

    def _set_language(self, s, effects, language_code: str):
        enabled = {CODES[name] for name in self.rules.calling.enabled_languages}
        if language_code not in enabled:
            raise DomainError("UNSUPPORTED_LANGUAGE", f"{language_code} is not enabled.", enabled=sorted(enabled))
        self.state.language, self.state.lang_streak = language_code, (None, 0)
        effects["language"] = language_code
        return {"ok": True, "language": language_code}

    def _end_call(self, s, effects, outcome: str):
        # Refuses outcomes the data contradicts (L1); records what the data shows for a drop (S6).
        call = sessions.end_session(s, self.session_id, outcome, self.clock())
        self.state.outcome, self.state.stage = call.outcome, "ENDED"
        value = Decimal(self.state.order_value_inr) if self.state.order_value_inr else None
        effects["speak"] = templates.closing(self.state.language, call.outcome, value)
        effects["end"] = True
        return {"ok": True}
