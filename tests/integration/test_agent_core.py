"""The agent core with a scripted fake LLM: deterministic tests of stages, tools and checks
(build-plan Phase 4 acceptance). Real-LLM behaviour is tested by the scenario harness."""

import itertools

import pytest
from sqlalchemy import func, select

from salesagent.agent.conversation import Conversation
from salesagent.agent.llm import LLMResponse, ToolCall
from salesagent.db import models as m
from salesagent.domain.errors import DomainError
from tests.conftest import NOW

pytestmark = pytest.mark.db
_ids = itertools.count(1)


class ScriptedLLM:
    """Replays fixed responses in order and records what it was shown each time."""

    def __init__(self, *steps):
        self.steps, self.seen = list(steps), []

    def complete(self, messages, tools):
        self.seen.append({"system": messages[0]["content"], "tools": [t["function"]["name"] for t in tools or []]})
        return self.steps.pop(0) if self.steps else LLMResponse(text="")


class Judge:
    def __init__(self, verdict="CONFIRM"):
        self.verdict, self.calls = verdict, []

    def classify(self, question, reply):
        self.calls.append(reply)
        return self.verdict


def say(text):
    return LLMResponse(text=text)


def call(*pairs, text=""):
    """call(("set_cart_item", {...}), ("request_readback", {})) -> one response with several tool calls."""
    return LLMResponse(text=text, tool_calls=[ToolCall(f"c{next(_ids)}", n, a) for n, a in pairs])


def item(sku, qty, unit="पीस", phrase=""):
    return ("set_cart_item", {"sku_id": sku, "quantity": qty, "unit": unit, "raw_phrase": phrase or f"{qty} {unit}"})


def start(factory, rules, llm, judge=None, retailer="R022", mode="text"):
    c = Conversation.start(factory, llm, judge or Judge(), rules, retailer_id=retailer, mode=mode, clock=lambda: NOW)
    c.opening()
    return c


def tool_results(factory, conv, name):
    with factory() as s:
        return [e.payload["result"] for e in s.scalars(select(m.CallEvent).where(
            m.CallEvent.session_id == conv.session_id, m.CallEvent.type == "tool").order_by(m.CallEvent.seq))
            if e.payload["name"] == name]


def orders(factory):
    with factory() as s:
        return s.scalar(select(func.count()).select_from(m.Order))


IDENTITY = [call(("confirm_identity", {"status": "confirmed"})), say("जी, पिछली बार आपने Saffola Gold लिया था।")]


# =========================================================================== the happy path


def test_full_order_in_hindi(factory, rules):
    llm = ScriptedLLM(*IDENTITY,
                      call(item("P001", 3)), say("ठीक है।"),
                      call(item("P007", 2, "पैक")), say("जी।"),
                      call(("request_readback", {})),
                      call(("confirm_order", {"cart_version": 2}), ("end_call", {"outcome": "ORDER_PLACED"})))
    c = start(factory, rules, llm)
    c.handle("हाँ जी, बोलिए")
    c.handle("Parachute 500 ml के 3 पीस")
    c.handle("Saffola Gold 5 litre के 2 पैक")
    readback = c.handle("बस इतना ही")
    assert readback[-1].source == "template" and "₹2,168" in readback[-1].text  # 3 x 176 + 2 x 820
    goodbye = c.handle("हाँ, कन्फर्म कर दीजिए")
    assert goodbye[-1].source == "template" and "₹2,168" in goodbye[-1].text
    with factory() as s:
        order = s.scalar(select(m.Order))
        call_row = s.get(m.CallSession, c.session_id)
        kinds = set(s.scalars(select(m.CallEvent.type).where(m.CallEvent.session_id == c.session_id)))
    assert str(order.order_value_inr) == "2168.00" and order.confirmation_text == "हाँ, कन्फर्म कर दीजिए"
    assert (call_row.stage, call_row.outcome, call_row.state["stage"]) == ("ENDED", "ORDER_PLACED", "ENDED")
    assert {"user", "agent", "tool", "stage"} <= kinds  # every turn is in call_events


# =========================================================================== stages


def test_tools_are_offered_and_enforced_per_stage(factory, rules):
    llm = ScriptedLLM(call(item("P001", 3)), say("क्या मेरी बात National Stores से हो रही है?"))
    c = start(factory, rules, llm)
    c.handle("हाँ?")
    assert "set_cart_item" not in llm.seen[0]["tools"] and "confirm_identity" in llm.seen[0]["tools"]
    assert tool_results(factory, c, "set_cart_item")[0]["error"] == "NOT_ALLOWED_IN_STAGE"


def test_nothing_about_the_account_before_identity(factory, rules):
    """CS15: the wrong person must learn nothing."""
    llm = ScriptedLLM(*IDENTITY)
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    before, after = llm.seen[0]["system"], llm.seen[1]["system"]
    # Account data: this retailer's history, suggestions, catalogue and order. (The general rules
    # mention brands as examples for every retailer; that is not account data.)
    for secret in ("Saffola Gold 5 litre (P007)", "last ordered", "Due now", "Catalogue", "ORDER SO FAR", "₹"):
        assert secret not in before, secret
    assert "Saffola Gold 5 litre (P007)" in after and "last ordered 4" in after


def test_wrong_person_ends_without_disclosure(factory, rules):
    llm = ScriptedLLM(call(("confirm_identity", {"status": "wrong_party"}), ("end_call", {"outcome": "WRONG_PARTY"})))
    c = start(factory, rules, llm)
    out = c.handle("No, this is a wrong number")
    assert out[-1].source == "template" and c.state.outcome == "WRONG_PARTY"


def test_retailers_the_ai_must_not_call(factory, rules):
    with pytest.raises(DomainError) as e:
        start(factory, rules, ScriptedLLM(), retailer="R001")  # do-not-call
    assert e.value.hints["reasons"] == ["DO_NOT_CALL"]
    with factory() as s:
        tamil = s.scalar(select(m.Retailer.retailer_id).where(m.Retailer.preferred_language == "Tamil"))
    with pytest.raises(DomainError) as e:
        start(factory, rules, ScriptedLLM(), retailer=tamil)
    assert e.value.hints["reasons"] == ["LANGUAGE_NOT_ENABLED"]


# =========================================================================== cart rules through the agent


def test_box_is_refused_even_when_the_llm_says_piece(factory, rules):
    llm = ScriptedLLM(*IDENTITY, call(item("P001", 2, "piece", "2 बॉक्स")), say("कितने पीस चाहिए?"))
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    c.handle("Parachute 500 ml के 2 बॉक्स")
    assert tool_results(factory, c, "set_cart_item")[0]["error"] == "UNIT_CONVERSION_UNKNOWN"
    assert not c.state.cart.lines


def test_cart_note_carries_server_totals(factory, rules):
    """Phase 0 L7: the retailer asked for the total; the prompt now has it."""
    llm = ScriptedLLM(*IDENTITY, call(item("P001", 3)), say("ठीक है"), say("कुल ₹528 हुआ।"))
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    c.handle("Parachute 500 ml के 3 पीस")
    c.handle("total कितना हुआ?")
    assert "x 3 piece = ₹528. Total ₹528" in llm.seen[-1]["system"]


# =========================================================================== reconfirmation (§7b)


def test_unusual_quantity_needs_the_retailer_to_say_it_again(factory, rules):
    """R022 buys about 2 Parachute 500 ml a month: 8 is above the 3x threshold."""
    llm = ScriptedLLM(*IDENTITY,
                      call(item("P001", 8)), say("8 पीस? कृपया दोबारा बताइए।"),
                      call(item("P001", 8)), say("ठीक है।"))
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    c.handle("Parachute 500 ml के 8 पीस")
    assert c.state.pending_reconfirm and not c.state.cart.lines
    c.handle("हाँ, 8 पीस")
    assert c.state.cart.lines["P001"].quantity == 8 and c.state.pending_reconfirm is None


@pytest.mark.parametrize("reply, verdict, accepted", [
    ("हाँ जी", "CONFIRM", True),    # no number: words and meaning must both confirm
    ("हाँ जी", "CHANGE", False),
    ("5 कर दो", "CONFIRM", False),  # a different number is not a reconfirmation of 8
])
def test_reconfirmation_without_the_number(factory, rules, reply, verdict, accepted):
    llm = ScriptedLLM(*IDENTITY, call(item("P001", 8)), say("8?"), call(item("P001", 8)), say("ok"))
    c = start(factory, rules, llm, judge=Judge(verdict))
    c.handle("हाँ जी")
    c.handle("Parachute 500 ml के 8 पीस")
    c.handle(reply)
    assert ("P001" in c.state.cart.lines) is accepted


# =========================================================================== read-back and confirmation (§7)


def to_readback(factory, rules, *after, judge=None, mode="text"):
    llm = ScriptedLLM(*IDENTITY, call(item("P001", 3)), say("ठीक है।"), call(("request_readback", {})), *after)
    c = start(factory, rules, llm, judge=judge, mode=mode)
    for text in ("हाँ जी", "Parachute 500 ml के 3 पीस", "बस इतना ही"):
        c.handle(text)
    assert c.state.stage == "CONFIRM"
    return c, llm


@pytest.mark.parametrize("reply, verdict, failed", [
    ("हाँ लेकिन Parachute 20 कर दो", "CONFIRM", {"words", "content"}),
    ("हाँ, कर दीजिए", "CHANGE", {"meaning"}),
    ("hmm", "CONFIRM", {"words"}),
])
def test_no_order_unless_all_three_checks_agree(factory, rules, reply, verdict, failed):
    c, _ = to_readback(factory, rules, call(("confirm_order", {"cart_version": 1})), say("हाँ या ना?"),
                       judge=Judge(verdict))
    c.handle(reply)
    [result] = tool_results(factory, c, "confirm_order")
    assert result["error"] == "NO_EXPLICIT_YES"
    assert {k for k, v in result["checks"].items() if v.startswith("fail")} == failed
    assert orders(factory) == 0


def test_confirm_in_the_same_breath_as_the_readback_is_void(factory, rules):
    llm = ScriptedLLM(*IDENTITY, call(item("P001", 3)), say("ok"),
                      call(("request_readback", {}), ("confirm_order", {"cart_version": 1})))
    c = start(factory, rules, llm)
    for text in ("हाँ जी", "Parachute 500 ml के 3 पीस", "बस इतना ही"):
        c.handle(text)
    # logged for audit, but never executed: the retailer had not heard the read-back yet
    assert [r["error"] for r in tool_results(factory, c, "confirm_order")] == ["SKIPPED"] and orders(factory) == 0


def test_a_change_after_the_readback_invalidates_it(factory, rules):
    c, _ = to_readback(factory, rules, call(item("P001", 5)), say("ठीक है।"),
                       call(("confirm_order", {"cart_version": 1})), say("..."))
    c.handle("नहीं, Parachute 5 कर दो")
    assert c.state.stage == "ORDER" and c.state.readback is None and c.state.cart.version == 2
    c.handle("हाँ")
    assert tool_results(factory, c, "confirm_order")[0]["error"] == "NOT_ALLOWED_IN_STAGE"
    assert orders(factory) == 0


def test_stale_version_gets_a_fresh_readback_not_an_order(factory, rules):
    """ADR-016: confirming a version the retailer didn't hear makes the backend read the current
    order back (it used to only refuse, and the LLM then improvised)."""
    c, _ = to_readback(factory, rules, call(("confirm_order", {"cart_version": 0})), say("..."))
    out = c.handle("हाँ, कर दीजिए")
    assert tool_results(factory, c, "confirm_order")[0]["error"] == "READBACK_REQUIRED" and orders(factory) == 0
    assert out[-1].source == "template" and out[-1].text == c.state.readback.text and c.state.stage == "CONFIRM"


def test_voice_readback_must_be_heard_in_full(factory, rules):
    """In voice mode the bridge marks the read-back completed only after its audio finished."""
    c, _ = to_readback(factory, rules, call(("confirm_order", {"cart_version": 1})),
                       call(("confirm_order", {"cart_version": 1})), mode="voice")
    assert c.state.readback.status == "pending"
    c.handle("हाँ, कर दीजिए")
    assert tool_results(factory, c, "confirm_order")[0]["error"] == "READBACK_REQUIRED" and orders(factory) == 0
    c.state.readback.status = "completed"  # what the voice bridge does when playback ends
    c.state.readback.turn_index = len(c.state.user_turns)
    c.handle("हाँ, कर दीजिए")
    assert orders(factory) == 1


def test_interrupted_readback_can_be_repeated_and_cannot_be_reported_as_placed(factory, rules):
    """Phase 0 L1: the agent could not re-read and ended the call as ORDER_PLACED with no order."""
    c, _ = to_readback(factory, rules, call(("end_call", {"outcome": "ORDER_PLACED"})),
                       call(("request_readback", {})), mode="voice")
    c.state.readback.status = "interrupted"
    c.handle("ये वाला ही place कर दो")
    # No ORDER_PLACED without an order; and the backend reads the order back again by itself (ADR-016).
    assert tool_results(factory, c, "end_call")[0]["error"] == "READBACK_REQUIRED" and c.state.stage == "CONFIRM"
    assert orders(factory) == 0 and c.state.outcome is None
    out = c.handle("एक बार फिर बोलिए")
    assert out[-1].source == "template" and tool_results(factory, c, "request_readback")[-1]["ok"]


def test_a_placed_order_ends_the_call_with_the_backend_confirmation(factory, rules):
    """ADR-016: the order is confirmed by the backend template and the call ends; the LLM gets no
    turn after the commit, so a second confirm (or any claim) can't follow."""
    c, _ = to_readback(factory, rules,
                       call(("confirm_order", {"cart_version": 1}), ("end_call", {"outcome": "DECLINED"})),
                       say("धन्यवाद"))
    out = c.handle("हाँ, कन्फर्म कर दीजिए")
    assert orders(factory) == 1 and c.state.stage == "ENDED" and c.state.outcome == "ORDER_PLACED"
    assert out[-1].source == "template" and "दर्ज हो गया" in out[-1].text
    assert tool_results(factory, c, "end_call")[0]["error"] == "SKIPPED"
    assert c.handle("हाँ हाँ, कर दो") == [] and orders(factory) == 1


# =========================================================================== language and DNC


def test_language_switches_on_sustained_english_not_on_brand_names(factory, rules):
    llm = ScriptedLLM(*IDENTITY, say("ji"), say("ji"), say("Sure."), say("Sure."))
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    c.handle("Parachute.")
    c.handle("Set Wet hair gel 250 grams")
    assert c.state.language == "hi-IN"  # Phase 0 L4: these flipped the call
    c.handle("Can we please talk in English now")
    c.handle("I would like to order some oil today")
    system = llm.seen[-1]["system"]
    assert c.state.language == "en-IN" and system.rstrip().endswith("from now on use English only.")
    assert "LANGUAGE: reply only in English" in system


def test_unverified_do_not_call_suppresses_the_contact(factory, rules):
    llm = ScriptedLLM(call(("set_do_not_call", {"reason": "asked not to be called"}),
                           ("end_call", {"outcome": "DO_NOT_CALL"})))
    c = start(factory, rules, llm)
    c.handle("Don't call this number again")
    assert tool_results(factory, c, "set_do_not_call")[0]["recorded_as"] == "suppression"
    assert c.state.outcome == "DO_NOT_CALL"


# =========================================================================== consent to each item


def test_an_item_the_retailer_never_asked_for_is_refused(factory, rules):
    """Phase 4 real-LLM run: after the agent suggested Oats, 'Parachute 500 ml के 2 पीस भी'
    made the model add Parachute *and* 6 Oats."""
    llm = ScriptedLLM(call(("confirm_identity", {"status": "confirmed"})),
                      say("Saffola Oats 1 kg 40 दिन पहले मँगवाया था। 6 पीस डाल दूँ?"),
                      call(item("P001", 2), item("P010", 6)),
                      say("Parachute डाल दिया। Saffola Oats 1 kg के 6 पीस भी डालूँ?"),
                      call(item("P010", 6)), say("ठीक है।"))
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    c.handle("Parachute 500 ml के 2 पीस भी")
    results = tool_results(factory, c, "set_cart_item")
    assert results[0]["ok"] and results[1]["error"] == "ITEM_NOT_REQUESTED"
    assert set(c.state.cart.lines) == {"P001"}
    c.handle("हाँ, ओट्स भी डाल दो")  # now they asked
    assert set(c.state.cart.lines) == {"P001", "P010"}


def test_a_plain_yes_to_the_agents_suggestion_adds_it(factory, rules):
    llm = ScriptedLLM(call(("confirm_identity", {"status": "confirmed"})),
                      say("Saffola Oats 1 kg के 6 पीस डाल दूँ?"),
                      call(item("P010", 6)), say("ठीक है।"))
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    c.handle("हाँ, डाल दो")
    assert "P010" in c.state.cart.lines


def test_a_plain_yes_does_not_add_something_else(factory, rules):
    llm = ScriptedLLM(call(("confirm_identity", {"status": "confirmed"})),
                      say("Saffola Oats 1 kg के 6 पीस डाल दूँ?"),
                      call(item("P019", 2)), say("..."))
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    c.handle("हाँ, डाल दो")
    assert tool_results(factory, c, "set_cart_item")[0]["error"] == "ITEM_NOT_REQUESTED"


# =========================================================================== Phase 4 review regressions


def test_an_unexpected_tool_error_is_contained(factory, rules, monkeypatch):
    """Review P3: a ValueError inside a tool crashed the turn: no reply, state not saved."""
    from salesagent.agent.tools import ToolExecutor

    def broken(self, s, effects, **kwargs):
        raise RuntimeError("database hiccup")

    monkeypatch.setattr(ToolExecutor, "_check_item", broken)
    llm = ScriptedLLM(*IDENTITY, call(("check_item", {"sku_id": "P001"})), say("माफ़ कीजिए, अभी रेट नहीं मिल पाया।"))
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    out = c.handle("Parachute का रेट?")
    assert out and tool_results(factory, c, "check_item")[0]["error"] == "INTERNAL_ERROR"
    with factory() as s:
        assert len(s.get(m.CallSession, c.session_id).state["user_turns"]) == 2  # the turn was saved


def test_negative_shelf_stock_is_a_bad_argument(factory, rules):
    llm = ScriptedLLM(*IDENTITY, call(("check_item", {"sku_id": "P001", "reported_shelf_stock": -1})), say("ok"))
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    c.handle("Parachute कितना बचा है?")
    assert tool_results(factory, c, "check_item")[0]["error"] == "BAD_ARGUMENTS"


def test_callback_mid_order_keeps_the_order(factory, rules):
    """Review P4: booking a callback moved the call to CLOSE and stranded the order."""
    llm = ScriptedLLM(*IDENTITY, call(item("P001", 3)), say("ok"),
                      call(("schedule_callback", {"due_at": "2026-11-21T18:00:00+05:30", "reason": "oats"})),
                      say("ठीक है।"),
                      call(("request_readback", {})),
                      call(("confirm_order", {"cart_version": 1}), ("end_call", {"outcome": "ORDER_PLACED"})))
    c = start(factory, rules, llm)
    for text in ("हाँ जी", "Parachute 500 ml के 3 पीस", "Oats के लिए कल 6 बजे call करना", "अभी वाला पढ़ के सुनाओ",
                 "हाँ, कर दीजिए"):
        c.handle(text)
    assert c.state.outcome == "ORDER_PLACED" and orders(factory) == 1
    with factory() as s:
        assert s.scalar(select(func.count()).select_from(m.Callback)) == 1  # and the callback stands


def test_a_tool_loop_never_means_silence(factory, rules):
    """Review P5: after the round limit the retailer heard nothing."""

    class Looping(ScriptedLLM):
        def complete(self, messages, tools):
            super().complete(messages, tools)
            return call(("check_item", {"sku_id": "P001"}))

    c = start(factory, rules, Looping())
    c.state.stage, c.state.identity_confirmed = "ORDER", True
    out = c.handle("Parachute का रेट?")
    assert [s.source for s in out] == ["template"] and "फिर" in out[0].text


def test_blank_turns_are_ignored(factory, rules):
    """Review P7."""
    llm = ScriptedLLM(*IDENTITY)
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    seen = len(llm.seen)
    assert c.handle("   ") == [] and len(llm.seen) == seen and len(c.state.user_turns) == 1
