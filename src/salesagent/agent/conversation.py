"""One call, turn by turn. Text mode, the scenario simulator and the voice bridge all use this.

    conv = Conversation.start(factory, llm, judge, rules, retailer_id="R022")
    conv.opening()                     # the AI-disclosure template
    conv.handle("हाँ जी, बोलिए")         # -> what the agent says back

Per retailer turn: record the turn and apply the language policy; then loop: call the
LLM with a freshly built prompt and the stage's tools, run its tool calls one at a time,
feed results back. A tool that speaks a template (read-back, goodbye) ends the loop
without another LLM call, so the LLM can never rephrase it. State and events are saved
at the end of every turn.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import insert, select
from sqlalchemy.orm import Session, sessionmaker

from salesagent.agent import guards, prompts, requests, templates
from salesagent.agent.confirmation import MeaningJudge, _has_any
from salesagent.agent.language import counts_as_vote, detect_text_language, next_language
from salesagent.agent.llm import LLMClient
from salesagent.agent.numbers import numbers_in
from salesagent.agent.stages import allowed_tools
from salesagent.agent.state import CallState, Turn
from salesagent.agent.tools import ToolExecutor, openai_tools
from salesagent.config import BusinessRules
from salesagent.db import models as m
from salesagent.domain import cart as carts
from salesagent.domain import sessions
from salesagent.domain.cases import CASE_TYPES
from salesagent.domain.catalog import mentioned_products
from salesagent.domain.clock import IST, business_now
from salesagent.domain.errors import DomainError
from salesagent.languages import CODES
from salesagent.recommend.brief import build_brief, store_brief

CALL_WORDS = re.compile(r"call|कॉल|फ़ोन|फोन|కాల్|ఫోన్", re.I)


@dataclass
class Say:
    text: str
    source: str  # "llm" or "template"
    # Set on the read-back only: (cart version, turn index) identifies this read-back, so the voice
    # bridge can report whether *its* audio was heard in full (readback_played).
    readback: tuple[int, int] | None = None


class Conversation:
    MAX_STEPS = 6  # LLM rounds per retailer turn; a guard against tool-call loops

    def __init__(self, *, factory: sessionmaker[Session], llm: LLMClient, judge: MeaningJudge, rules: BusinessRules,
                 session_id: uuid.UUID, retailer_id: str, distributor_id: str, brief: dict, products: list[dict],
                 state: CallState, mode: str, clock: Callable[[], dt.datetime]):
        self.factory, self.llm, self.rules, self.clock = factory, llm, rules, clock
        self.session_id, self.retailer_id, self.distributor_id = session_id, retailer_id, distributor_id
        self.brief, self.products, self.state, self.mode = brief, products, state, mode
        self.messages: list[dict] = []
        self._events: list[dict] = []
        self._seq = 0
        self._version = 0
        self._lock = threading.Lock()  # one turn at a time per call (§9a)
        self.timing: dict = {}  # where the last turn's time went (voice latency breakdown)
        self.tools = ToolExecutor(factory=factory, rules=rules, state=state, session_id=session_id,
                                  retailer_id=retailer_id, distributor_id=distributor_id, mode=mode, judge=judge,
                                  clock=clock)

    @classmethod
    def start(cls, factory: sessionmaker[Session], llm: LLMClient, judge: MeaningJudge, rules: BusinessRules, *,
              retailer_id: str, mode: str = "text", clock: Callable[[], dt.datetime] | None = None) -> Conversation:
        clock = clock or (lambda: business_now(rules))
        with factory.begin() as s:
            brief = build_brief(s, retailer_id, rules)
            if not brief["eligibility"]["callable"]:
                raise DomainError("NOT_CALLABLE", f"{retailer_id} is not callable by the AI.",
                                  reasons=brief["eligibility"]["reasons"])
            call = sessions.start_session(s, retailer_id, mode=mode, language=brief["language"], now=clock())
            call.brief_id = store_brief(s, brief).brief_id
            distributor_id = s.get(m.Retailer, retailer_id).distributor_id
            products = [{"sku_id": p.sku_id, "name": p.product_name, "pack": p.pack_size_label, "unit": p.selling_unit}
                        for p in s.scalars(select(m.Product).order_by(m.Product.sku_id))]
            session_id = call.session_id
        state = CallState(language=brief["language"])
        return cls(factory=factory, llm=llm, judge=judge, rules=rules, session_id=session_id, retailer_id=retailer_id,
                   distributor_id=distributor_id, brief=brief, products=products, state=state, mode=mode, clock=clock)

    # ------------------------------------------------------------------ turns

    def opening(self) -> list[Say]:
        text = templates.opening(self.state.language, self.brief["greeting_context"]["retailer_name"])
        self.state.last_agent_text = text
        self.messages.append({"role": "assistant", "content": text})
        self._event("agent", {"text": text, "source": "template"})
        self._save()
        return [Say(text, "template")]

    def handle(self, text: str, language: str | None = None) -> list[Say]:
        """One retailer turn. `language` comes from speech-to-text in voice mode; in text mode
        it is guessed from the script."""
        with self._lock:
            if self.state.stage == "ENDED" or not text.strip():  # blank turns are not turns (review P7)
                return []
            started = time.monotonic()
            self.timing = {"llm_ms": 0, "llm_rounds": 0, "tools_ms": 0, "rewrite_ms": 0}
            detected = language or detect_text_language(text)
            self.state.user_turns.append(Turn(text=text, language=detected))
            self._event("user", {"text": text, "language": detected})
            self._apply_language_policy(text, detected)
            self._track_retailer(text)
            self.messages.append({"role": "user", "content": text})
            out = self._run_llm()
            if out:  # what the retailer's next "yes" will refer to
                self.state.last_agent_text = " ".join(say.text for say in out)
            self._track_agent(out)
            self._save()
            self.timing["total_ms"] = _ms(started)
            return out

    def _apply_language_policy(self, text: str, detected: str | None) -> None:
        conv = self.rules.conversation
        new, self.state.lang_streak = next_language(
            self.state.language, self.state.lang_streak, detected, text,
            enabled={CODES[n] for n in self.rules.calling.enabled_languages},
            switch_turns=conv.language_switch_turns, min_words=conv.language_vote_min_words)
        if new:
            self._event("language", {"from": self.state.language, "to": new, "by": "policy"})
            self.state.language = new

    def _run_llm(self) -> list[Say]:
        out: list[Say] = []
        corrected = False
        for _ in range(self.MAX_STEPS):
            stage_before = self.state.stage
            names = allowed_tools(self.state.stage)
            started = time.monotonic()
            resp = self.llm.complete([{"role": "system", "content": self._prompt()}] + self.messages,
                                     tools=openai_tools(names) if names else None)
            self.timing["llm_ms"] = self.timing.get("llm_ms", 0) + _ms(started)
            self.timing["llm_rounds"] = self.timing.get("llm_rounds", 0) + 1
            if not resp.tool_calls:
                text, removed = self._vet(resp.text, [x.text for x in out if x.source == "template"])
                self.messages.append({"role": "assistant", "content": text})
                if text:
                    out.append(Say(text, "llm"))
                    self._event("agent", {"text": text, "source": "llm"})
                nudge = None if corrected else self._correction(removed)
                if nudge:
                    corrected = True
                    self.messages.append({"role": "system", "content": nudge})
                    continue
                return out
            assistant = {"role": "assistant", "content": None, "tool_calls": [
                {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": json.dumps(c.args)}}
                for c in resp.tool_calls]}
            self.messages.append(assistant)
            spoken, said, failed = None, [], False
            for call in resp.tool_calls:
                if spoken is not None:  # a template was spoken: later calls in the same response are void
                    result = {"ok": False, "error": "SKIPPED", "message": "Wait for the retailer's answer."}
                else:
                    started = time.monotonic()
                    result, effects = self.tools.run(call.name, call.args)
                    self.timing["tools_ms"] = self.timing.get("tools_ms", 0) + _ms(started)
                    spoken = effects.get("speak")
                    said += effects.get("say", [])
                    if "language" in effects:
                        self._event("language", {"to": effects["language"], "by": "request"})
                failed |= not result.get("ok")
                self._event("tool", {"name": call.name, "args": call.args, "result": result})
                self.messages.append({"role": "tool", "tool_call_id": call.id,
                                      "content": json.dumps(result, ensure_ascii=False)})
            if self.state.stage != stage_before:
                self._event("stage", {"from": stage_before, "to": self.state.stage})
            if resp.text:
                # Text written alongside tool calls assumed they would succeed. It is spoken only if they
                # did and no backend template said the outcome (ADR-016; baseline A1: "order confirmed"
                # spoken in the same response as confirm_order).
                if spoken or said or failed:
                    self._event("suppressed", {"text": resp.text, "reason": "template" if spoken or said
                                               else "tool_failed"})
                else:
                    text, removed = self._vet(resp.text)
                    if text:
                        assistant["content"] = text
                        out.append(Say(text, "llm"))
                        self._event("agent", {"text": text, "source": "llm"})
                    nudge = None if corrected else self._correction(removed)
                    if nudge:
                        corrected = True
                        self.messages.append({"role": "system", "content": nudge})
            for text in said:
                out.append(Say(text, "template"))
                self._event("agent", {"text": text, "source": "template"})
            if spoken is not None:
                rb = self.state.readback
                key = (rb.version, rb.turn_index) if rb and rb.text == spoken and rb.status == "pending" else None
                out.append(Say(spoken, "template", readback=key))
                self.messages.append({"role": "assistant", "content": spoken})
                self._event("agent", {"text": spoken, "source": "template"})
                return out
            if self.state.stage == "ENDED":
                return out
        self._event("error", {"message": f"stopped after {self.MAX_STEPS} LLM rounds in one turn"})
        if not out:
            # Never dead air (review P5): ask the retailer to repeat rather than say nothing.
            text = templates.lang(self.state.language)["fallback"]
            out.append(Say(text, "template"))
            self.messages.append({"role": "assistant", "content": text})
            self._event("agent", {"text": text, "source": "template"})
        return out

    # ------------------------------------------------------------------ voice: what was actually heard

    def readback_played(self, key: tuple[int, int], completed: bool) -> bool:
        """The voice bridge reports whether a read-back's audio played to the end without being
        interrupted (build-plan §5: a read-back counts only once heard in full). Only the read-back
        that `key` names is changed, so a late report about an earlier read-back can never complete a
        newer one. An interrupted read-back can still complete: the bridge replays it in full when
        what cut it off turns out not to be the retailer (echo, noise)."""
        with self._lock:
            rb = self.state.readback
            if rb is None or (rb.version, rb.turn_index) != tuple(key):
                return False
            if completed and rb.status in ("pending", "interrupted"):
                rb.status = "completed"
            elif not completed and rb.status == "pending":
                rb.status = "interrupted"
            else:
                return False
            self._event("readback", {"status": rb.status, "version": rb.version})
            self._save()
            return True

    def record(self, kind: str, payload: dict, latency_ms: int | None = None) -> None:
        """An event from outside the turn loop (voice: latency, dropped transcripts, interruptions)."""
        with self._lock:
            self._event(kind, payload, latency_ms=latency_ms)
            self._save()

    def hang_up(self) -> None:
        """The line dropped before the call ended. Requests the retailer raised are still logged
        (ADR-017), and the call ends as DROPPED, or as ORDER_PLACED if an order was committed."""
        with self._lock:
            if self.state.stage == "ENDED":
                return
            with self.factory.begin() as s:
                logged = self.tools._fulfil_pending(s, self.tools._pending())
                call = sessions.end_session(s, self.session_id, "DROPPED", self.clock())
                outcome = call.outcome
            self._event("stage", {"from": self.state.stage, "to": "ENDED"})
            self.state.stage, self.state.outcome = "ENDED", outcome
            self._event("hang_up", {"outcome": outcome, "logged_requests": logged})
            self._save()

    # ------------------------------------------------------------------ what gets spoken

    # Measured 2026-12-09: "rewrite in {language}" left Hinglish about half the time; this prompt, as a
    # single user message, gave the target language 20/20 across English, Hindi and Telugu.
    REWRITE = ("Translate this reply from a phone call into {language}. {note} Every word of your answer must be in "
               "{language}: no words or letters from any other language. Keep product names (such as Saffola Gold 1 "
               "litre), numbers and prices exactly, and keep it a question if it is one. Answer with the translation "
               "only.\n\nReply: {text}")

    def _vet(self, text: str, said: list[str] | None = None) -> tuple[str, list[tuple[str, str]]]:
        """Remove what the backend already said this turn, claims the system hasn't recorded and pitches
        past the cap; then make sure the rest is in the session language."""
        st = self.state
        for template in said or []:  # full run CS06: the LLM repeated the complaint acknowledgement word for word
            text = (text or "").replace(template, " ").strip()
        text = self._guard_offers(text)
        recorded = {"order"} if st.order_id else set()
        if st.callback_at or st.flags.get("human_request"):
            recorded.add("callback")
        if any(st.flags.get(c) for c in CASE_TYPES):
            recorded.add("case")
        text, removed = guards.strip_unbacked(text or "", recorded)
        if removed:
            self._event("guard", {"removed": [{"kind": k, "text": s} for k, s in removed]})
        return self._in_session_language(text), removed

    _SENTENCE = re.compile(r"[^.!?।॥\n]+[.!?।॥]?")
    _EITHER_OR = re.compile(r"(?<!\S)(या|or|ya|లేదా)(?!\S)", re.I)
    # A question offers the product named just before it ("Parachute 200 ml खत्म है। क्या आप इसके 12 पीस
    # लेंगे?", "... क्या भेज दूँ?"; final suite CS11/hi#2, CS14/hi#3) unless it is a generic "anything else?".
    _NEGATED = re.compile(r"नहीं|नही|\bnot\b|\bno\b|n't|వద్దు|లేదు|కాదు", re.I)
    _GENERIC = re.compile(r"और कुछ|कुछ और|aur kuch|kuch aur|anything else|something else|ఇంకా ఏమైనా|ఇంకేమైనా|ఇంకేమి",
                          re.I)

    def _guard_offers(self, text: str) -> str:
        """D3 enforced on what is spoken, tracked across sentences. An offer is a question about a product
        the agent brought up, named in the question itself or in the sentences just before it (unless
        the question is a generic "anything else?"). It is removed (from the sentence that introduced the product to the
        question) when it re-offers a product the retailer turned down, when the retailer has turned
        everything down, or when it would be a new product past the cap. Acknowledgements, generic
        questions ("anything else?") and either/or clarifications are kept."""
        st = self.state
        if not text:
            return text
        theirs = set(st.retailer_named) | self._names_in_cart()
        declined, closed = set(st.declined), bool(st.flags.get("pitch_closed"))
        cap, pitched = self.rules.conversation.max_proactive_pitches, list(st.pitched)
        sentences = [m.group() for m in self._SENTENCE.finditer(text)]
        drop: set[int] = set()
        introduced: dict[str, int] = {}  # product -> sentence index where this utterance first named it
        for i, sentence in enumerate(sentences):
            named = mentioned_products(sentence) - theirs
            if "?" not in sentence and self._NEGATED.search(sentence):
                continue  # "ठीक है, Saffola Gold नहीं लेते" acknowledges a no; it offers nothing
            for name in named:
                introduced.setdefault(name, i)
            if "?" not in sentence:
                continue
            if len(mentioned_products(sentence)) >= 2 and self._EITHER_OR.search(sentence):
                introduced.clear()  # "Jasmine or Aloe Vera?" clarifies the retailer's own request
                continue
            offered = named or (set() if self._GENERIC.search(sentence) else set(introduced))
            blocked = {p for p in offered if p in declined or closed or (p not in pitched and len(pitched) >= cap)}
            if blocked:
                first = min(introduced.get(p, i) for p in blocked)
                drop.update(range(first, i + 1))
                self._event("guard", {"removed": [{"kind": "pitch", "text": " ".join(
                    s.strip() for s in sentences[first:i + 1])}]})
            else:
                pitched += [p for p in offered if p not in pitched]
            introduced.clear()
        kept = [s for i, s in enumerate(sentences) if i not in drop]
        return re.sub(r"\s+", " ", "".join(kept)).strip()

    def _in_session_language(self, text: str) -> str:
        """D4: a reply in the wrong language is rewritten once. If the rewrite fails, the original is
        kept: wrong language is better than lost meaning or a dead line. Latency is recorded."""
        target = self.state.language
        if not text or not counts_as_vote(text, self.rules.conversation.language_vote_min_words):
            return text
        spoken = detect_text_language(text)
        if spoken is None or spoken == target:
            return text
        cfg = templates.lang(target)
        started = time.monotonic()
        try:
            new = (self.llm.complete([{"role": "user", "content": self.REWRITE.format(
                language=cfg["name"], note=cfg["script_note"], text=text)}], tools=None).text or "").strip()
            ok = bool(new) and detect_text_language(new) in (target, None)
        except Exception:  # noqa: BLE001 - fall back to the original text
            new, ok = "", False
        self._event("language_retry", {"from": spoken, "to": target, "ok": ok, "latency_ms": _ms(started)})
        self.timing["rewrite_ms"] = self.timing.get("rewrite_ms", 0) + _ms(started)
        return new if ok else text

    def _correction(self, removed: list[tuple[str, str]]) -> str | None:
        kinds = {k for k, _ in removed}
        notes = []
        if "case" in kinds:
            notes.append("You said something was noted, but nothing was recorded. If the retailer raised a complaint "
                         "or request, call log_case now; the system tells them it is noted.")
        if "callback" in kinds:
            notes.append("You promised a call back, but none is booked. Ask when and call schedule_callback, or do "
                         "not promise one.")
        if "order" in kinds:
            notes.append("No order has been placed. If they have finished ordering, call request_readback; never say "
                         "the order is placed.")
        return " ".join(notes) or None

    # ------------------------------------------------------------------ pitch tracking (D3)

    def _names_in_cart(self) -> set[str]:
        by_sku = {p["sku_id"]: p["name"] for p in self.products}
        return {by_sku[s] for s in self.state.cart.lines if s in by_sku}

    def _track_retailer(self, text: str) -> None:
        """What the retailer turned down: one product ("Gold नहीं चाहिए") or everything ("आज कुछ नहीं
        चाहिए", "that's all"). Only shapes what the LLM is shown to suggest."""
        st = self.state
        named_all = mentioned_products(text)
        if _has_any(text, templates.words("decline_all")) or _has_any(text, templates.words("nothing_else")):
            st.flags["pitch_closed"] = True
        clauses = [c for c in re.split(r"[,.;!?।॥\n]+", text) if c.strip()]
        wanted = {n for c in clauses if numbers_in(c) for n in mentioned_products(c)}
        declined = set(st.declined)
        for clause in clauses:
            if not _has_any(clause, templates.words("decline")) or numbers_in(clause):
                continue
            named = mentioned_products(clause)
            declined |= (named or set(st.last_offered)) - wanted - self._names_in_cart()
        st.declined = sorted(declined)
        st.retailer_named = sorted(set(st.retailer_named) | named_all)
        for kind, words in requests.detect(text).items():
            if not st.flags.get(kind):  # not already handled in this call
                st.open_requests.setdefault(kind, words)
                self._event("request", {"kind": kind, "text": words})

    def _track_agent(self, out: list[Say]) -> None:
        st = self.state
        offered: set[str] = set()
        for say in out:
            if say.source != "llm":
                continue
            for name in sorted(mentioned_products(say.text)):
                if name not in st.retailer_named and name not in self._names_in_cart() and name not in st.pitched:
                    st.pitched.append(name)
            if "?" in say.text:
                offered |= mentioned_products(say.text) - set(st.retailer_named) - self._names_in_cart()
                if CALL_WORDS.search(say.text):
                    # The agent asked about calling back: the decline gate must not make it ask again
                    # (regression R1: a second offer pushed CS09's retailer into "no more calls").
                    st.flags["callback_offered"] = True
        st.last_offered = sorted(offered)

    def _prompt(self) -> str:
        quote = None
        if self.state.cart.lines and self.state.stage in ("ORDER", "CONFIRM"):
            with self.factory() as s:
                quote = carts.quote(s, self.state.cart, self.distributor_id)
        now = self.clock().astimezone(IST)
        return prompts.system_prompt(self.state, brief=self.brief, products=self.products, quote=quote,
                                     now_text=f"{now:%A %d %B %Y, %H:%M} IST",
                                     max_pitches=self.rules.conversation.max_proactive_pitches)

    # ------------------------------------------------------------------ persistence

    def _event(self, kind: str, payload: dict, latency_ms: int | None = None) -> None:
        self._seq += 1
        self._events.append({"session_id": self.session_id, "seq": self._seq, "type": kind, "latency_ms": latency_ms,
                             "payload": json.loads(json.dumps(payload, default=str, ensure_ascii=False))})

    def _save(self) -> None:
        """Persist state (optimistic version check) and this turn's events in one transaction."""
        with self.factory.begin() as s:
            self._version = sessions.save_state(s, self.session_id, self.state.model_dump(mode="json"),
                                                expected_version=self._version, stage=self.state.stage)
            if self._events:
                s.execute(insert(m.CallEvent), self._events)
        self._events = []


def _ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)
