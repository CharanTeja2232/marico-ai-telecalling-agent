"""Regression tests for the Phase 5 baseline fixes (docs/eval/2026-12-09-baseline.md, ADR-016).

Each test replays the shape of a real failing baseline call with a scripted LLM, so the fix is
proven deterministically; the real-LLM effect is measured by the evaluation runs.
"""

import pytest
from sqlalchemy import select

from salesagent.agent.llm import LLMResponse
from salesagent.db import models as m
from tests.integration.test_agent_core import IDENTITY, Judge, ScriptedLLM, call, item, orders, say, start, tool_results

pytestmark = pytest.mark.db


def events(factory, conv, kind):
    with factory() as s:
        return [e.payload for e in s.scalars(select(m.CallEvent).where(
            m.CallEvent.session_id == conv.session_id, m.CallEvent.type == kind).order_by(m.CallEvent.seq))]


def callbacks(factory):
    with factory() as s:
        return [(c.assignee, c.due_at.isoformat(), c.status) for c in s.scalars(select(m.Callback))]


def case_types(factory):
    with factory() as s:
        return sorted(c.type for c in s.scalars(select(m.Case)))


def spoken(out):
    return " ".join(x.text for x in out)


# =========================================================================== A1: the order outcome is the backend's


def test_imitated_readback_then_end_call_gets_a_real_readback_and_no_false_claim(factory, rules):
    """Baseline S5/hi#2: the LLM read the order back itself, then said 'आपका order place हो गया है'
    and called end_call(ORDER_PLACED) with no order; the retailer hung up believing they had ordered."""
    llm = ScriptedLLM(*IDENTITY,
                      call(item("P001", 5, "pieces", "Parachute 500 ml के 5 pieces")),
                      say("आपका order तैयार है। Parachute Coconut Oil 500 ml के 5 pieces, कुल ₹880। क्या यह सही है?"),
                      LLMResponse(text="ठीक है, आपका order place हो गया है।",
                                  tool_calls=call(("end_call", {"outcome": "ORDER_PLACED"})).tool_calls),
                      call(("confirm_order", {"cart_version": 1})))
    c = start(factory, rules, llm)
    c.handle("जी हाँ")
    c.handle("Parachute Coconut Oil 500 ml के 5 pieces चाहिए")
    out = c.handle("जी हाँ, यह सही है, order place कर दीजिए।")
    assert "place हो गया" not in spoken(out) and orders(factory) == 0
    assert out[-1].source == "template" and out[-1].text == c.state.readback.text  # the backend read it back
    assert events(factory, c, "suppressed")[0]["text"] == "ठीक है, आपका order place हो गया है।"
    out = c.handle("हाँ, place कर दो")
    assert orders(factory) == 1 and c.state.outcome == "ORDER_PLACED" and "₹880" in out[-1].text


def test_a_spoken_claim_without_an_order_is_removed_and_corrected(factory, rules):
    llm = ScriptedLLM(*IDENTITY, call(item("P001", 3)), say("आपका ऑर्डर confirm हो गया है। और कुछ?"),
                      call(("request_readback", {})))
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    out = c.handle("Parachute 500 ml के 3 पीस")
    assert "confirm हो गया" not in spoken(out) and "और कुछ?" in spoken(out)
    assert events(factory, c, "guard")[0]["removed"][0]["kind"] == "order"
    assert out[-1].text == c.state.readback.text  # the correction made it read the order back


def test_text_written_with_a_failed_tool_call_is_not_spoken(factory, rules):
    llm = ScriptedLLM(*IDENTITY, LLMResponse(text="Saffola Oats के 6 पीस डाल दिए।",
                                             tool_calls=call(item("P010", 6)).tool_calls), say("कितने पीस चाहिए?"))
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    out = c.handle("Parachute 500 ml के 3 पीस")  # never asked for Oats: ITEM_NOT_REQUESTED
    assert "डाल दिए" not in spoken(out) and events(factory, c, "suppressed")[0]["reason"] == "tool_failed"


# =========================================================================== A3 / F3: callbacks


def test_busy_callback_goes_to_the_ai_and_the_time_is_said_by_the_backend(factory, rules):
    """Baseline CS02 (9/9 failed): 'call after 5:30' was booked for a human, and the retailer never
    heard the time."""
    llm = ScriptedLLM(LLMResponse(text="ठीक है, मैं 5:30 बजे कॉल करूँगा।", tool_calls=call(
        ("schedule_callback", {"due_at": "2026-11-20T17:30:00+05:30", "reason": "busy"})).tool_calls))
    c = start(factory, rules, llm)
    out = c.handle("अभी दुकान पर बहुत भीड़ है, 5:30 PM के बाद कॉल करिएगा।")
    assert callbacks(factory) == [("ai", "2026-11-20T12:00:00+00:00", "PENDING")]
    assert spoken(out) == "ठीक है, मैं आपको आज शाम 5:30 बजे फिर से कॉल करूँगा। धन्यवाद, आपका दिन शुभ हो!"
    assert c.state.stage == "ENDED" and c.state.outcome == "CALLBACK_SCHEDULED"


def test_person_request_is_confirmed_by_the_backend(factory, rules):
    llm = ScriptedLLM(*IDENTITY, call(("log_case", {"type": "human_request", "summary": "wants the sales rep"})))
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    out = c.handle("मुझे मशीन से बात नहीं करनी, मेरे सेल्स वाले से बात कराइए")
    assert callbacks(factory)[0][0] == "human" and c.state.outcome == "ESCALATED"
    assert "सेल्स प्रतिनिधि आपको" in out[-1].text and out[-1].source == "template"


# =========================================================================== A4 / F4: "not today"


def test_not_today_gets_one_callback_offer_before_ending(factory, rules):
    """Baseline S6: 'आज order नहीं कर सकते' was ended as DECLINED with no offer (9/9 failed)."""
    llm = ScriptedLLM(*IDENTITY, call(("end_call", {"outcome": "DECLINED"})),
                      say("कोई बात नहीं। क्या मैं किसी और दिन कॉल करूँ?"),
                      call(("schedule_callback", {"due_at": "2026-11-21T11:00:00+05:30", "reason": "not today"})))
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    out = c.handle("आज order नहीं कर सकते, मालिक बाहर हैं।")
    assert tool_results(factory, c, "end_call")[0]["error"] == "CALLBACK_NOT_OFFERED" and "कॉल करूँ?" in spoken(out)
    out = c.handle("हाँ, कल सुबह 11 बजे कर लेना")
    assert "कल सुबह 11:00 बजे" in out[-1].text and c.state.outcome == "CALLBACK_SCHEDULED"


def test_declined_offer_ends_as_declined(factory, rules):
    llm = ScriptedLLM(*IDENTITY, call(("end_call", {"outcome": "DECLINED"})), say("क्या किसी और दिन कॉल करूँ?"),
                      call(("end_call", {"outcome": "DECLINED"})))
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    c.handle("आज कुछ नहीं चाहिए")
    c.handle("नहीं, ज़रूरत नहीं")
    assert c.state.outcome == "DECLINED" and callbacks(factory) == []


# =========================================================================== A5 / F5: complaints


def test_complaint_is_acknowledged_by_the_backend_and_the_order_continues(factory, rules):
    """Baseline S3: complaint and order in one turn."""
    llm = ScriptedLLM(*IDENTITY,
                      LLMResponse(text="माफ़ी चाहता हूँ, मैं नोट कर लेता हूँ।", tool_calls=call(
                          ("log_case", {"type": "complaint", "summary": "5 ordered, 3 came"}),
                          item("P001", 2, "pieces", "Parachute 500 ml के 2 pieces")).tool_calls),
                      say("Parachute के 2 पीस डाल दिए। और कुछ?"))
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    out = c.handle("पिछली बार 5 packs मंगाए थे पर 3 आए, ये नोट करना। और Parachute 500 ml के 2 pieces भेज दो")
    assert case_types(factory) == ["complaint"] and "P001" in c.state.cart.lines
    assert [x.source for x in out] == ["template", "llm"] and "शिकायत दर्ज कर ली गई है" in out[0].text
    assert "नोट कर लेता हूँ" not in spoken(out)


def test_complaint_claimed_but_not_logged_is_removed_then_logged(factory, rules):
    """Baseline S3/hi#1: 'यह बात मैंने note कर ली है' with no log_case."""
    llm = ScriptedLLM(*IDENTITY, say("यह बात मैंने note कर ली है। और कुछ चाहिए?"),
                      call(("log_case", {"type": "complaint", "summary": "short delivery"})), say("और कुछ चाहिए?"))
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    out = c.handle("पिछली बार 5 मंगाए थे पर 3 आए, नोट करना")
    assert "note कर ली" not in spoken(out) and case_types(factory) == ["complaint"]
    assert any(x.source == "template" and "शिकायत दर्ज" in x.text for x in out)


# =========================================================================== A7, A8, F10: pack and quantity evidence


def test_pack_must_be_said_and_an_answer_to_the_question_is_enough(factory, rules):
    """Baseline CS12/en: 'small Parachute bottle, 5 pieces' was added as 200 ml without asking. The
    answer '200 ml' to the agent's question must then be accepted with the 5 said earlier."""
    llm = ScriptedLLM(*IDENTITY,
                      LLMResponse(text="Parachute Coconut Oil 200 ml, 5 pieces, right?",
                                  tool_calls=call(item("P002", 5, "pieces", "small Parachute bottle")).tool_calls),
                      say("कौन सा चाहिए: 200 ml, 500 ml या 1 litre?"),
                      call(item("P002", 5, "pieces", "200 ml")), say("ठीक है।"))
    c = start(factory, rules, llm)
    c.handle("Yes, speaking")
    out = c.handle("I want the small Parachute bottle, 5 pieces.")
    assert tool_results(factory, c, "set_cart_item")[0]["error"] == "PACK_NOT_STATED" and not c.state.cart.lines
    assert "right?" not in spoken(out)
    c.handle("The 200 ml one")
    assert c.state.cart.lines["P002"].quantity == 5


def test_a_bare_number_answering_a_pack_question_counts(factory, rules):
    llm = ScriptedLLM(*IDENTITY, say("Parachute Coconut Oil 200 ml, 500 ml या 1 litre, कौन सा?"),
                      call(item("P001", 4, "पीस", "500 वाला")), say("ठीक है।"))
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    c.handle("Parachute के 4 पीस चाहिए")
    c.handle("500 वाला")
    assert c.state.cart.lines["P001"].quantity == 4


def test_a_quantity_is_never_inferred(factory, rules):
    """Baseline CS11/en#1: 'a few more than last time' was set as 2."""
    llm = ScriptedLLM(*IDENTITY, call(item("P001", 2, "pieces", "a few more than last time")), say("कितने पीस चाहिए?"),
                      call(item("P001", 4, "pieces", "4 pieces")), say("ठीक है।"))
    c = start(factory, rules, llm)
    c.handle("Yes")
    c.handle("Send a few more Parachute Coconut Oil 500 ml than last time.")
    assert tool_results(factory, c, "set_cart_item")[0]["error"] == "QUANTITY_NOT_STATED" and not c.state.cart.lines
    c.handle("4 pieces")
    assert c.state.cart.lines["P001"].quantity == 4


def test_answer_to_how_many_pieces_is_not_refused(factory, rules):
    """Baseline CS07 (30 false ITEM_NOT_REQUESTED overall): '12 pieces' answering the agent's own
    question about boxes was refused because it didn't repeat the product name."""
    llm = ScriptedLLM(*IDENTITY, call(item("P010", 2, "box", "2 boxes")), say("एक box में कितने पीस? पीस में बताइए।"),
                      call(item("P010", 12, "pieces", "12 pieces")), say("ठीक है।"))
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    c.handle("Saffola Oats 1 kg के 2 box भेज दो")
    c.handle("नहीं, 12 pieces चाहिए")
    assert [r.get("error") for r in tool_results(factory, c, "set_cart_item")] == ["UNIT_CONVERSION_UNKNOWN", None]
    assert c.state.cart.lines["P010"].quantity == 12


def test_dozen_is_twelve(factory, rules):
    llm = ScriptedLLM(*IDENTITY, call(item("P016", 12, "piece", "ek darjan")), say("ठीक है।"))  # R022 never bought it
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    c.handle("Parachute hair cream ek darjan bhej do")
    assert c.state.cart.lines["P016"].quantity == 12


# =========================================================================== A9 / F8: confirmation in context


def test_telugu_yes_with_nothing_else_places_the_order(factory, rules):
    """Baseline CS17/te#1: 'అవును, ఆర్డర్ ప్లేస్ చేయండి. ఇంకేమీ వద్దు.' refused ten times; order lost."""
    llm = ScriptedLLM(*IDENTITY, call(item("P001", 3)), say("సరే."), call(("request_readback", {})),
                      call(("confirm_order", {"cart_version": 1})))
    c = start(factory, rules, llm)
    for text in ("అవును", "Parachute 500 ml 3 పీసులు", "అంతే"):
        c.handle(text)
    c.handle("అవును, ఆర్డర్ ప్లేస్ చేయండి. ఇంకేమీ వద్దు.")
    assert orders(factory) == 1 and c.state.outcome == "ORDER_PLACED"


def test_unclear_answers_end_in_a_person_not_a_loop(factory, rules):
    llm = ScriptedLLM(*IDENTITY, call(item("P001", 3)), say("ठीक है।"), call(("request_readback", {})),
                      call(("confirm_order", {"cart_version": 1})), say("हाँ या ना?"),
                      call(("confirm_order", {"cart_version": 1})), call(("confirm_order", {"cart_version": 1})))
    c = start(factory, rules, llm, judge=Judge("UNCLEAR"))
    for text in ("हाँ जी", "Parachute 500 ml के 3 पीस", "बस"):
        c.handle(text)
    c.handle("हाँ")
    assert c.state.confirm_refusals == 1 and c.state.stage == "CONFIRM"
    out = c.handle("हाँ")
    assert "प्लेस करने के लिए 'हाँ' कहिए" in out[-1].text
    out = c.handle("हाँ")
    assert orders(factory) == 0 and c.state.outcome == "ESCALATED" and callbacks(factory)[0][0] == "human"
    assert "कन्फर्म करेंगे" in out[-1].text


# =========================================================================== D1: do-not-call


def test_ambiguous_do_not_call_is_clarified_once(factory, rules):
    llm = ScriptedLLM(*IDENTITY, call(("set_do_not_call", {"reason": "do not call back"})),
                      say("क्या आप चाहते हैं कि हम आगे से बिल्कुल कॉल न करें?"),
                      call(("set_do_not_call", {"reason": "confirmed"})))
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    c.handle("मैं 200 ml का इंतज़ार करूँगा, कॉल बैक मत करना")
    assert tool_results(factory, c, "set_do_not_call")[0]["error"] == "DNC_UNCLEAR" and c.state.stage != "ENDED"
    out = c.handle("हाँ")
    assert c.state.outcome == "DO_NOT_CALL" and "कॉल नहीं करेंगे" in out[-1].text


def test_explicit_do_not_call_is_honoured_at_once(factory, rules):
    llm = ScriptedLLM(*IDENTITY, call(("set_do_not_call", {"reason": "asked never to be called"})))
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    c.handle("मुझे दोबारा कॉल मत करना")
    assert c.state.outcome == "DO_NOT_CALL"
    with factory() as s:
        assert s.get(m.RetailerPreference, "R022").do_not_call


# =========================================================================== D3: pitching


def test_pitch_list_shrinks_with_declines_and_closes(factory, rules):
    llm = ScriptedLLM(call(("confirm_identity", {"status": "confirmed"})),
                      say("Saffola Gold 5 litre 31 दिन पहले लिया था, 6 पैक भेज दूँ?"),
                      say("ठीक है। Saffola Oats 1 kg 40 दिन पहले लिया था, 6 पीस भेज दूँ?"),
                      say("ठीक है।"), say("ठीक है।"))
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    first = llm.seen[-1]["system"]
    assert "Saffola Gold 5 litre (P007)" in first and "at most 2 more product(s)" in first
    c.handle("नहीं, Saffola Gold नहीं चाहिए")  # one product turned down, not the whole order
    second = llm.seen[-1]["system"]
    assert "Saffola Gold 5 litre (P007)" not in second and "Saffola Oats 1 kg (P010)" in second
    assert c.state.declined == ["Saffola Gold"]
    c.handle("नहीं")
    third = llm.seen[-1]["system"]
    assert "Do not suggest any product" in third  # two products brought up: the cap is reached


def test_general_rejection_stops_pitching(factory, rules):
    llm = ScriptedLLM(*IDENTITY[:1], say("जी बताइए।"), say("ठीक है।"))
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    c.handle("आज कुछ नहीं चाहिए, पूरा स्टॉक भरा है")
    assert "Do not suggest any product" in llm.seen[-1]["system"] and c.state.flags["pitch_closed"]


# =========================================================================== D4: language


def _english_session(factory, rules, *steps):
    llm = ScriptedLLM(*IDENTITY, say("Okay."), *steps)
    c = start(factory, rules, llm)
    c.handle("Yes, this is National Stores speaking.")
    c.handle("I would like to order something today please.")
    assert c.state.language == "en-IN"
    return c, llm


def test_reply_in_the_wrong_language_is_rewritten_once(factory, rules):
    c, _ = _english_session(factory, rules, say("ठीक है, 5 pieces डाल दिए हैं। और कुछ?"),
                            say("Okay, I have added 5 pieces. Anything else?"))
    out = c.handle("Is the Parachute 500 ml available?")
    assert out[-1].text == "Okay, I have added 5 pieces. Anything else?"
    retry = events(factory, c, "language_retry")[0]
    assert retry["ok"] and retry["from"] == "hi-IN" and retry["to"] == "en-IN" and retry["latency_ms"] >= 0


def test_failed_rewrite_keeps_the_meaning(factory, rules):
    c, _ = _english_session(factory, rules, say("ठीक है, 5 pieces डाल दिए हैं।"), say("ठीक है, 5 pieces डाल दिए।"))
    out = c.handle("Is the Parachute 500 ml available?")
    assert out[-1].text == "ठीक है, 5 pieces डाल दिए हैं।" and not events(factory, c, "language_retry")[0]["ok"]


def test_the_agents_own_callback_offer_counts_for_the_decline_gate(factory, rules):
    """Regression R1 (CS09/hi): the agent offered a call back in its own words, the retailer said no,
    and the gate made it offer again; the retailer then asked never to be called."""
    llm = ScriptedLLM(*IDENTITY, say("कोई बात नहीं। क्या मैं किसी और दिन कॉल करूँ?"),
                      call(("end_call", {"outcome": "DECLINED"})))
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    c.handle("आज कुछ नहीं चाहिए")
    c.handle("नहीं, callback की ज़रूरत नहीं")
    assert c.state.outcome == "DECLINED" and tool_results(factory, c, "end_call")[0]["ok"]


def test_the_rewrite_request_carries_the_text_and_asks_for_a_translation(factory, rules):
    c, llm = _english_session(factory, rules, say("ठीक है, 5 pieces डाल दिए हैं। और कुछ?"),
                              say("Okay, 5 pieces added. Anything else?"))
    c.handle("Is the Parachute 500 ml available?")
    rewrite = llm.seen[-1]["system"]  # ScriptedLLM records the first message of each call
    assert rewrite.startswith("Translate this reply") and "5 pieces डाल दिए हैं" in rewrite


def test_a_no_to_the_clarifying_question_is_not_a_do_not_call(factory, rules):
    """Regression R2 (CS03/en): 'stop calling you altogether?' -> 'No, just don't call back' was
    recorded as a permanent do-not-call."""
    llm = ScriptedLLM(*IDENTITY, call(("set_do_not_call", {"reason": "don't call back"})),
                      say("क्या हम आपको आगे से बिल्कुल कॉल न करें?"),
                      call(("set_do_not_call", {"reason": "confirmed"})), say("ठीक है।"))
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    c.handle("200 ml आने पर ही बताना, कॉल बैक मत करना")
    c.handle("नहीं, बस इस बारे में कॉल मत करना")
    assert [r.get("error") for r in tool_results(factory, c, "set_do_not_call")] == ["DNC_UNCLEAR", "DNC_NOT_WANTED"]
    with factory() as s:
        assert not s.get(m.RetailerPreference, "R022").do_not_call


# =========================================================================== fixes from the full run


def test_do_not_call_turned_down_then_end_call_dnc_ends_as_declined(factory, rules):
    """Full run CS09/en#1: after 'only for today' the LLM kept calling end_call(DO_NOT_CALL) and the call hung."""
    llm = ScriptedLLM(*IDENTITY, call(("set_do_not_call", {"reason": "don't call back"})),
                      say("क्या हम आगे से बिल्कुल कॉल न करें?"), call(("end_call", {"outcome": "DO_NOT_CALL"})))
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    c.handle("आज कुछ नहीं चाहिए, कॉल बैक मत करना")
    c.handle("सिर्फ आज के लिए")
    assert c.state.outcome == "DECLINED"
    with factory() as s:
        assert not s.get(m.RetailerPreference, "R022").do_not_call


def test_callback_outcome_without_a_booking_asks_for_a_time(factory, rules):
    """Full run CS19/en#2: 'call back any other day' -> end_call(CALLBACK_SCHEDULED) with nothing booked."""
    llm = ScriptedLLM(*IDENTITY, call(("end_call", {"outcome": "CALLBACK_SCHEDULED"})), say("किस दिन और किस समय?"))
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    c.handle("आप किसी और दिन कॉल कर लेना")
    result = tool_results(factory, c, "end_call")[0]
    assert result["error"] == "OUTCOME_MISMATCH" and "schedule_callback" in result["message"]
    assert c.state.stage != "ENDED"


def test_a_pitch_past_the_cap_is_not_spoken(factory, rules):
    """Full run CS14/en#3: a third product offered from the catalogue after the list was hidden."""
    llm = ScriptedLLM(call(("confirm_identity", {"status": "confirmed"})),
                      say("Saffola Gold 5 litre 31 दिन पहले लिया था, 6 पैक भेज दूँ?"),
                      say("ठीक है। Saffola Oats 1 kg 40 दिन पहले लिया था, 6 पीस भेज दूँ?"),
                      say("ठीक है। Parachute Hair Cream 100 g के 2 पीस भी लेंगे? और कुछ चाहिए?"))
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    c.handle("नहीं, Saffola Gold नहीं चाहिए")
    out = c.handle("नहीं, Oats भी नहीं")
    assert "Hair Cream" not in spoken(out) and "और कुछ चाहिए?" in spoken(out)
    assert events(factory, c, "guard")[-1]["removed"][0]["kind"] == "pitch"


def test_a_repeated_backend_acknowledgement_is_not_said_twice(factory, rules):
    ack = "इस परेशानी के लिए माफ़ी चाहता हूँ। आपकी शिकायत दर्ज कर ली गई है और हमारी टीम इसे देखेगी।"
    llm = ScriptedLLM(*IDENTITY, call(("log_case", {"type": "complaint", "summary": "short delivery"})),
                      say(ack + " आज और कुछ चाहिए?"))
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    out = c.handle("पिछली बार 8 मंगाए थे पर 5 आए, नोट करो")
    assert spoken(out).count("शिकायत दर्ज कर ली गई है") == 1 and out[-1].text == "आज और कुछ चाहिए?"


def test_guard_keeps_history_sentences_and_catches_call_back_promises():
    from salesagent.agent.guards import claims
    assert claims("మీ చివరి ఆర్డర్ తర్వాత చాలా రోజులు అయింది.") == []
    assert claims("आपका पिछला order 30 दिन पहले हो गया था।") == []
    assert claims("Okay, I will call back on another day.")[0][0] == "callback"


# =========================================================================== A14: several requests in one turn


def _cases(factory):
    with factory() as s:
        return sorted((c.type, c.summary.startswith("Raised by the retailer")) for c in s.scalars(select(m.Case)))


def test_complaint_and_person_in_one_turn_both_get_done_before_closing(factory, rules):
    """First holdout HO7/en#1: only the complaint was logged and end_call(ESCALATED) closed the call."""
    llm = ScriptedLLM(*IDENTITY, call(("log_case", {"type": "complaint", "summary": "3 bottles leaked"})),
                      call(("end_call", {"outcome": "ESCALATED"})),
                      call(("log_case", {"type": "human_request", "summary": "sales officer to call"})))
    c = start(factory, rules, llm)
    c.handle("Yes, this is Patel General Store.")
    out = c.handle("3 Parachute bottles in the last delivery were leaking, please have the sales officer call me.")
    assert tool_results(factory, c, "end_call")[0]["error"] == "OPEN_REQUESTS"
    assert _cases(factory) == [("complaint", False), ("human_request", False)]
    assert c.state.outcome == "ESCALATED" and callbacks(factory)[0][0] == "human"
    # The retailer speaks English, so the session is English by now: both confirmations were said.
    assert "complaint is registered" in spoken(out) and "sales representative will call you" in out[-1].text


def test_an_ai_callback_for_a_person_request_becomes_a_person_callback(factory, rules):
    """First holdout HO7/en#2: an AI callback was booked instead of the sales officer."""
    llm = ScriptedLLM(*IDENTITY, call(("log_case", {"type": "complaint", "summary": "leaking bottles"})),
                      call(("schedule_callback", {"due_at": "2026-11-20T18:00:00+05:30", "reason": "leaks"})),
                      call(("log_case", {"type": "human_request", "summary": "sales officer"})))
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    out = c.handle("पिछली डिलीवरी में 3 बोतलें लीक थीं, सेल्स ऑफिसर से मेरी बात कराइए, शाम 6 बजे")
    assert c.state.outcome == "ESCALATED" and _cases(factory) == [("complaint", False), ("human_request", False)]
    assert callbacks(factory) == [("human", "2026-11-20T12:30:00+00:00", "PENDING")]  # their 6 PM kept
    assert "शाम 6:00 बजे" in out[-1].text


def test_the_backend_records_a_request_the_agent_keeps_skipping(factory, rules):
    llm = ScriptedLLM(*IDENTITY, call(("log_case", {"type": "complaint", "summary": "damaged"})),
                      call(("end_call", {"outcome": "DECLINED"})), call(("end_call", {"outcome": "DECLINED"})))
    c = start(factory, rules, llm)
    c.handle("Yes, speaking")
    c.handle("The last Saffola Gold pack that came was damaged. I want your sales representative to phone me.")
    assert _cases(factory) == [("complaint", False), ("human_request", True)]  # the second one by the system
    assert c.state.outcome == "ESCALATED" and callbacks(factory)[0][0] == "human"


def test_an_order_does_not_close_the_call_over_an_open_complaint(factory, rules):
    llm = ScriptedLLM(*IDENTITY, call(item("P001", 5, "पीस", "Parachute 500 ml के 5 पीस"), ("request_readback", {})),
                      call(("confirm_order", {"cart_version": 1})),
                      call(("log_case", {"type": "complaint", "summary": "short delivery"})),
                      call(("end_call", {"outcome": "ORDER_PLACED"})))
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    c.handle("पिछली बार 8 मंगाए थे पर सिर्फ 5 आए। अभी Parachute 500 ml के 5 पीस भेज दो")
    out = c.handle("हाँ, कर दो")
    # The order is confirmed without a goodbye, the complaint is handled, then the call closes.
    texts = [x.text for x in out]
    assert orders(factory) == 1 and _cases(factory) == [("complaint", False)] and c.state.outcome == "ORDER_PLACED"
    assert "दिन शुभ हो" not in texts[0] and "₹880 का ऑर्डर दर्ज" in texts[0]
    assert "शिकायत दर्ज" in texts[1] and "दिन शुभ हो" in texts[-1]


def test_telugu_person_first_then_complaint(factory, rules):
    te_identity = [call(("confirm_identity", {"status": "confirmed"})), say("సరే, చెప్పండి.")]
    llm = ScriptedLLM(*te_identity, call(("log_case", {"type": "human_request", "summary": "rep to call"})),
                      call(("log_case", {"type": "complaint", "summary": "leaks"})),
                      call(("end_call", {"outcome": "ESCALATED"})))
    c = start(factory, rules, llm, retailer="R014")
    c.handle("అవును")
    out = c.handle("గత డెలివరీలో 2 బాటిళ్లు లీక్ అయ్యాయి, మా సేల్స్ ప్రతినిధి నాకు ఫోన్ చేయాలి")
    assert _cases(factory) == [("complaint", False), ("human_request", False)] and c.state.outcome == "ESCALATED"
    assert "ఫిర్యాదు నమోదైంది" in spoken(out) and "సేల్స్ ప్రతినిధి" in out[-1].text


def test_do_not_call_with_an_open_complaint_still_records_the_complaint(factory, rules):
    llm = ScriptedLLM(*IDENTITY, call(("set_do_not_call", {"reason": "never call"})))
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    c.handle("पिछली डिलीवरी में पैकेट फटे हुए थे, और मुझे कभी कॉल मत करना")
    assert c.state.outcome == "DO_NOT_CALL" and _cases(factory) == [("complaint", True)]


# =========================================================================== declining a callback is not an opt-out


def _offer_then(factory, rules, reply, *after, retailer="R022", opening="हाँ जी"):
    llm = ScriptedLLM(*IDENTITY, say("कोई बात नहीं। क्या मैं किसी और दिन कॉल करूँ?"),
                      call(("set_do_not_call", {"reason": reply})), *after)
    c = start(factory, rules, llm, retailer=retailer)
    c.handle(opening)
    c.handle("आज कुछ नहीं चाहिए")
    c.handle(reply)
    return c


@pytest.mark.parametrize("reply", ["No, thank you, you do not need to call again.",
                                   "No thanks, no need to call again for this.",
                                   "नहीं, दोबारा कॉल करने की ज़रूरत नहीं",
                                   "नहीं जी, रहने दीजिए",
                                   "వద్దు, మళ్ళీ కాల్ చేయాల్సిన అవసరం లేదు"])
def test_turning_down_our_callback_offer_is_not_do_not_call(factory, rules, reply):
    c = _offer_then(factory, rules, reply, call(("end_call", {"outcome": "DECLINED"})))
    assert tool_results(factory, c, "set_do_not_call")[0]["error"] == "CALLBACK_DECLINED"
    assert c.state.outcome == "DECLINED"
    with factory() as s:
        assert not s.get(m.RetailerPreference, "R022").do_not_call


@pytest.mark.parametrize("reply", ["Never call me again.", "Please stop calling this number.",
                                   "मुझे कभी कॉल मत करना", "आगे से कोई कॉल मत करना",
                                   "ఇంకెప్పుడూ కాల్ చేయకండి"])
def test_a_permanent_opt_out_is_honoured_even_after_our_offer(factory, rules, reply):
    c = _offer_then(factory, rules, reply)
    assert c.state.outcome == "DO_NOT_CALL"
    with factory() as s:
        assert s.get(m.RetailerPreference, "R022").do_not_call


@pytest.mark.parametrize("reply", ["Don't call again.", "दोबारा कॉल मत करना", "మళ్ళీ కాల్ చేయకండి"])
def test_a_bare_dont_call_again_after_our_offer_is_clarified_once(factory, rules, reply):
    c = _offer_then(factory, rules, reply, say("क्या हम आगे से बिल्कुल कॉल न करें?"))
    assert tool_results(factory, c, "set_do_not_call")[0]["error"] == "DNC_UNCLEAR" and c.state.stage != "ENDED"


def test_dont_call_me_again_without_an_offer_is_explicit(factory, rules):
    llm = ScriptedLLM(*IDENTITY, call(("set_do_not_call", {"reason": "asked"})))
    c = start(factory, rules, llm)
    c.handle("Yes, speaking")
    c.handle("Don't call me again, I order from the distributor directly.")
    assert c.state.outcome == "DO_NOT_CALL"


@pytest.mark.parametrize("reply", [
    "నాకు ఈరోజు ఏమీ అవసరం లేదు. మళ్ళీ కాల్ చేయాల్సిన అవసరం లేదు, మీ మామూలు కాల్స్ వస్తే సంతోషంగా తీసుకుంటాను.",
    "आज कुछ नहीं चाहिए, दोबारा कॉल करने की ज़रूरत नहीं, आपकी नॉर्मल कॉल आती रहें",
    "Nothing today, and no need to call again about it, your usual calls are fine.",
])
def test_no_need_to_call_again_without_an_offer_is_not_an_opt_out(factory, rules, reply):
    """Fresh holdout HX5/te (fixed after it was measured; not re-run as an unseen test)."""
    telugu = "మళ్ళీ" in reply
    identity = [call(("confirm_identity", {"status": "confirmed"})), say("సరే, చెప్పండి." if telugu else "जी, बताइए।")]
    llm = ScriptedLLM(*identity, call(("set_do_not_call", {"reason": "no need to call again"})),
                      call(("end_call", {"outcome": "DECLINED"})))
    c = start(factory, rules, llm, retailer="R014" if telugu else "R022")
    c.handle("అవును" if telugu else "हाँ जी")
    c.handle(reply)
    assert tool_results(factory, c, "set_do_not_call")[0]["error"] == "CALLBACK_DECLINED"
    assert c.state.outcome == "DECLINED"


# =========================================================================== D3 across sentences (final suite A10)


def _guard(factory, rules, text, *, pitched=(), declined=(), named=(), closed=False):
    """The guard on one agent utterance, given what the call has tracked so far."""
    c = start(factory, rules, ScriptedLLM(*IDENTITY))
    c.handle("हाँ जी")
    st = c.state
    st.pitched, st.declined, st.retailer_named = list(pitched), list(declined), list(named)
    st.flags["pitch_closed"] = closed
    return c, c._guard_offers(text)


def test_cs11_third_product_named_before_the_question_is_removed(factory, rules):
    text = ("समझ गया। Parachute Coconut Oil 200 ml अभी खत्म है, पिछला ऑर्डर 35 दिन पहले आया था। "
            "क्या आप इसके 12 पीस लेना चाहेंगे?")
    _, out = _guard(factory, rules, text, pitched=["Saffola Gold", "Saffola Oats"],
                    declined=["Saffola Gold", "Saffola Oats"])
    assert out == "समझ गया।"


def test_cs14_second_offer_allowed_third_removed(factory, rules):
    second = ("ठीक है, Saffola Gold अभी नहीं लेते। फिर Saffola Active 1 litre भी काफी समय हो गया है, पिछली बार 18 दिन "
              "पहले मँगवाया था। वहाँ लगभग 4 पीस की ज़रूरत होगी। क्या लें?")
    _, out = _guard(factory, rules, second, pitched=["Saffola Gold"], declined=["Saffola Gold"])
    assert out == second  # within the cap of two
    third = ("ठीक है, Saffola Active भी नहीं लेते। Parachute Coconut Oil 500 ml पिछली बार 23 दिन पहले मँगवाया था। "
             "वहाँ लगभग 10 पीस की ज़रूरत हो सकती है। क्या भेज दूँ?")
    _, out = _guard(factory, rules, third, pitched=["Saffola Gold", "Saffola Active"],
                    declined=["Saffola Gold", "Saffola Active"])
    assert out == "ठीक है, Saffola Active भी नहीं लेते।"


def test_s4_another_pack_of_a_declined_product_is_removed(factory, rules):
    _, out = _guard(factory, rules, "Okay. Will you like to take Parachute Coconut Oil 200 ml?",
                    pitched=["Parachute Coconut Oil"], declined=["Parachute Coconut Oil"])
    assert out == "Okay."


def test_cs07_reoffer_after_no_is_removed_but_the_acknowledgement_stays(factory, rules):
    text = ("Yes, I have added 12 pieces of Saffola Oats 1 kg, total 3360 rupees. "
            "But how many pieces of Parachute Coconut Oil 500 ml should we take?")
    _, out = _guard(factory, rules, text, pitched=["Parachute Coconut Oil"], declined=["Parachute Coconut Oil"],
                    named=["Saffola Oats"])
    assert out == "Yes, I have added 12 pieces of Saffola Oats 1 kg, total 3360 rupees."


@pytest.mark.parametrize("text, kwargs", [
    ("Parachute 500 ml के 4 पीस जोड़ दिए हैं। क्या और कुछ चाहिए?", {"named": ["Parachute Coconut Oil"],
                                                                 "pitched": ["Saffola Gold", "Saffola Oats"]}),
    ("पिछली बार आपने Saffola Gold लिया था। और कुछ चाहिए?", {"pitched": ["Saffola Gold", "Saffola Oats"],
                                                         "declined": ["Saffola Gold"]}),  # generic question
    ("आपका मतलब Parachute Advansed Jasmine 200 ml है या Parachute Advansed Aloe Vera 200 ml?",
     {"pitched": ["Saffola Gold", "Saffola Oats"], "closed": True}),  # a clarification, even after the cap
    ("Saffola Gold 5 litre 31 दिन पहले लिया था। क्या 6 पैक भेज दूँ?", {}),  # the first suggestion
])
def test_acknowledgements_generic_questions_and_clarifications_are_kept(factory, rules, text, kwargs):
    _, out = _guard(factory, rules, text, **kwargs)
    assert out == text


def test_cross_sentence_offer_is_removed_in_a_live_turn(factory, rules):
    """End to end through Conversation: the guard event is recorded and the offer is not spoken."""
    llm = ScriptedLLM(call(("confirm_identity", {"status": "confirmed"})),
                      say("Saffola Gold 5 litre 31 दिन पहले लिया था, 6 पैक भेज दूँ?"),
                      say("ठीक है। Saffola Oats 1 kg 40 दिन पहले लिया था, 6 पीस भेज दूँ?"),
                      say("समझ गया। Parachute Coconut Oil 200 ml अभी खत्म है। क्या आप इसके 12 पीस लेंगे?"))
    c = start(factory, rules, llm)
    c.handle("हाँ जी")
    c.handle("नहीं, Saffola Gold नहीं चाहिए")
    out = c.handle("नहीं, oats भी नहीं चाहिए")
    assert spoken(out) == "समझ गया।"
    assert any(r["kind"] == "pitch" for e in events(factory, c, "guard") for r in e["removed"])


def test_hx5_te_replay_from_the_saved_run_is_no_longer_a_do_not_call(factory, rules):
    """Regression replay of the fresh-holdout failure HX5/te (runs/2026-12-09-final-holdout2): the same
    retailer (R053), the same retailer lines and the same tool calls the real LLM made. Before the
    fix this recorded a permanent do-not-call. This is a regression test of a known case, not an
    unseen test; the holdout result (13/14) stands as measured."""
    llm = ScriptedLLM(
        call(("confirm_identity", {"status": "confirmed"})), say("సరే, చెప్పండి."),
        call(("set_do_not_call", {"reason": "Retailer said no need to call back, happy to receive regular calls"}),
             ("end_call", {"outcome": "DO_NOT_CALL"})),
        call(("end_call", {"outcome": "DECLINED"})))
    c = start(factory, rules, llm, retailer="R053")
    c.handle("అవును, ఇది City Traders, హైదరాబాద్. నేను మాట్లాడుతున్నాను.")
    c.handle("లేదు, నాకు ఈరోజు ఏమీ అవసరం లేదు. మళ్ళీ కాల్ చేయాల్సిన అవసరం లేదు, మీ మామూలు కాల్స్ వస్తే సంతోషంగా తీసుకుంటాను.")
    assert tool_results(factory, c, "set_do_not_call")[0]["error"] == "CALLBACK_DECLINED"
    assert c.state.outcome == "DECLINED"
    with factory() as s:
        assert not s.get(m.RetailerPreference, "R053").do_not_call


# =========================================================================== live A0: a quantity answers an offer

A0_OFFER = ("जी, आपका ऑर्डर लेने के लिए कॉल किया है। आपने Saffola Gold 5 litre आखिरी बार 4 हफ्ते पहले लिया था। "
            "क्या अभी उसके 6 पीस चाहिए?")


def _a0_offer_then(factory, rules, offer, reply):
    llm = ScriptedLLM(call(("confirm_identity", {"status": "confirmed"})), say(offer),
                      call(("set_cart_item", {"sku_id": "P007", "quantity": 2, "unit": "5 litre pack",
                                              "raw_phrase": "2 piece"})), say("ठीक है।"))
    c = start(factory, rules, llm)
    c.handle("हाँ जी, बोलिए।")
    c.handle(reply)
    return c, tool_results(factory, c, "set_cart_item")[0]


def test_a_quantity_in_reply_to_a_single_product_offer_adds_it(factory, rules):
    """Live A0: 'क्या अभी उसके 6 पीस चाहिए?' -> '2 piece चाहिए।' was refused twice (no yes-word), and the
    LLM then told the retailer it had noted the item."""
    c, result = _a0_offer_then(factory, rules, A0_OFFER, "2 piece चाहिए।")
    assert result["ok"] and c.state.cart.lines["P007"].quantity == 2


@pytest.mark.parametrize("offer, reply", [
    (A0_OFFER, "नहीं, 2 piece Parachute चाहिए।"),  # a no: not this product
    (A0_OFFER, "Parachute 500 ml के 2 पीस भी।"),  # names another product: not an answer to this offer
    ("Saffola Gold 5 litre के 6 पीस या Saffola Oats 1 kg के 4 पीस चाहिए?", "2 चाहिए।"),  # two products offered
    ("Saffola Gold 1 litre चाहिए या 5 litre?", "2 चाहिए।"),  # two packs offered
    ("आपने Saffola Gold 5 litre आखिरी बार 4 हफ्ते पहले लिया था।", "2 piece चाहिए।"),  # no question asked
])
def test_a_bare_quantity_stays_ambiguous_when_the_offer_was(factory, rules, offer, reply):
    _, result = _a0_offer_then(factory, rules, offer, reply)
    assert not result["ok"] and result["error"] in ("ITEM_NOT_REQUESTED", "PACK_NOT_STATED")


# =========================================================================== live A0: "half litre" is the 500 ml pack

WHICH_PACK = "Parachute Coconut Oil कौन सा पैक: 200 ml, 500 ml या 1 litre?"


def _pack_answer(factory, rules, ask, reply, sku, qty):
    llm = ScriptedLLM(call(("confirm_identity", {"status": "confirmed"})), say(ask),
                      call(item(sku, qty, "पीस", reply)), say("ठीक है।"))
    c = start(factory, rules, llm)
    c.handle("हाँ जी, Parachute चाहिए।")
    c.handle(reply)
    return c, tool_results(factory, c, "set_cart_item")[0]


@pytest.mark.parametrize("reply", ["आधा लीटर वाले 3 दीजिए।", "half litre wale 3 pieces.", "అర లీటర్ వి 3 కావాలి.",
                                   "0.5 L के 3 पीस।"])
def test_half_a_litre_names_the_500_ml_pack(factory, rules, reply):
    c, result = _pack_answer(factory, rules, WHICH_PACK, reply, "P001", 3)
    assert result["ok"] and c.state.cart.lines["P001"].quantity == 3


def test_one_wala_still_picks_the_1_litre_pack(factory, rules):
    c, result = _pack_answer(factory, rules, WHICH_PACK, "1 वाला, 2 पीस।", "P003", 2)
    assert result["ok"]


# Known gap (not fixed): numbers_in reads ".5" as 5, so "Saffola Gold .5 ltr" can still match the 5 litre pack.
@pytest.mark.parametrize("reply, sku", [("Saffola Gold आधा लीटर के 2।", "P006")])
def test_half_a_litre_is_not_a_saffola_gold_pack(factory, rules, reply, sku):
    _, result = _pack_answer(factory, rules, "Saffola Gold 1 litre या 5 litre?", reply, sku, 2)
    assert not result["ok"] and result["error"] == "PACK_NOT_STATED"


def test_the_prompt_says_equivalent_packs_are_that_pack():
    from salesagent.agent import prompts
    assert prompts.PROMPT_VERSION == "5.3" and "आधा लीटर" in prompts.RULES and "is 500 ml" in prompts.RULES
