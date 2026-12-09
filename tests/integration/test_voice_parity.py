"""Text/voice parity (Phase 6 requirement 6, plan item 10), controlled: the same retailer lines and the
same scripted LLM run once through `Conversation.handle` in text mode and once through the voice
pipeline (TranscriptTap → VoiceBridge → TTS → PlaybackTap → output, with a fake TTS and output that
play silence in real time). Every spoken line, every tool call and every database outcome must match.

The STT language given to the voice run is what text mode detects for the same line, so the inputs
are identical; what differs is only the path. Then one case where voice must differ: a barge-in on
the read-back means the order is not placed until the read-back is heard in full.
"""

import pytest
from pipecat.tests.utils import SleepFrame
from sqlalchemy import select

from salesagent.agent.conversation import Conversation
from salesagent.agent.language import detect_text_language
from salesagent.agent.llm import LLMResponse
from salesagent.db import models as m
from salesagent.db.ingest import reseed
from tests.conftest import NOW
from tests.integration.test_agent_core import IDENTITY, Judge, ScriptedLLM, call, item, say
from tests.voice_support import bridge_for, drive, user_turn

pytestmark = pytest.mark.db

# name -> (LLM steps, retailer lines). Each is a call shape the Phase 5 suite covered.
SCRIPTS = {
    "order_hindi": (lambda: [*IDENTITY, call(item("P001", 3)), say("ठीक है।"), call(item("P007", 2, "पैक")),
                             say("जी।"), call(("request_readback", {})),
                             call(("confirm_order", {"cart_version": 2}), ("end_call", {"outcome": "ORDER_PLACED"}))],
                    ["हाँ जी, बोलिए", "Parachute 500 ml के 3 पीस", "Saffola Gold 5 litre के 2 पैक", "बस इतना ही",
                     "हाँ, कन्फर्म कर दीजिए"]),
    "order_telugu": (lambda: [*IDENTITY, call(item("P001", 3)), say("సరే."), call(("request_readback", {})),
                              call(("confirm_order", {"cart_version": 1}))],
                     ["అవును", "Parachute 500 ml 3 పీసులు", "అంతే", "అవును, ఆర్డర్ ప్లేస్ చేయండి. ఇంకేమీ వద్దు."]),
    "busy_callback": (lambda: [LLMResponse(text="ठीक है, मैं 5:30 बजे कॉल करूँगा।", tool_calls=call(
                          ("schedule_callback", {"due_at": "2026-11-20T17:30:00+05:30", "reason": "busy"})
                      ).tool_calls)],
                      ["अभी दुकान पर बहुत भीड़ है, 5:30 PM के बाद कॉल करिएगा।"]),
    "not_today_offer": (lambda: [*IDENTITY, call(("end_call", {"outcome": "DECLINED"})),
                                 say("कोई बात नहीं। क्या मैं किसी और दिन कॉल करूँ?"),
                                 call(("end_call", {"outcome": "DECLINED"}))],
                        ["हाँ जी", "आज कुछ नहीं चाहिए", "नहीं, ज़रूरत नहीं"]),
    "complaint_and_order": (lambda: [*IDENTITY, LLMResponse(text="माफ़ी चाहता हूँ, मैं नोट कर लेता हूँ।",
                                                             tool_calls=call(
                                ("log_case", {"type": "complaint", "summary": "5 ordered, 3 came"}),
                                item("P001", 2, "pieces", "Parachute 500 ml के 2 pieces")).tool_calls),
                            say("Parachute के 2 पीस डाल दिए। और कुछ?")],
                            ["हाँ जी", "पिछली बार 5 packs मंगाए थे पर 3 आए, ये नोट करना। "
                                       "और Parachute 500 ml के 2 pieces भेज दो"]),
    "complaint_and_person_english": (lambda: [*IDENTITY,
                                              call(("log_case", {"type": "complaint", "summary": "3 bottles leaked"})),
                                              call(("end_call", {"outcome": "ESCALATED"})),
                                              call(("log_case", {"type": "human_request",
                                                                 "summary": "officer to call"}))],
                                     ["Yes, this is Patel General Store.",
                                      "3 Parachute bottles in the last delivery were leaking, please have the sales "
                                      "officer call me."]),
    "do_not_call": (lambda: [*IDENTITY, call(("set_do_not_call", {"reason": "asked never to be called"}))],
                    ["हाँ जी", "मुझे दोबारा कॉल मत करना"]),
}


def snapshot(factory, conv):
    with factory() as s:
        session = s.get(m.CallSession, conv.session_id)
        events = s.scalars(select(m.CallEvent).where(m.CallEvent.session_id == conv.session_id)
                           .order_by(m.CallEvent.seq)).all()
        return {
            "outcome": (session.stage, session.outcome),
            "orders": [(str(o.order_value_inr), o.confirmation_text, sorted(
                (x.sku_id, x.quantity)
                for x in s.scalars(select(m.OrderItem).where(m.OrderItem.order_id == o.order_id))))
                for o in s.scalars(select(m.Order))],
            "cases": sorted(c.type for c in s.scalars(select(m.Case))),
            "callbacks": sorted((c.assignee, c.due_at.isoformat(), c.status) for c in s.scalars(select(m.Callback))),
            "dnc": bool(getattr(s.get(m.RetailerPreference, conv.retailer_id), "do_not_call", False)),
            "tools": [(e.payload["name"], e.payload["args"], e.payload["result"].get("ok"),
                       e.payload["result"].get("error")) for e in events if e.type == "tool"],
            "turns": [e.payload["text"] for e in events if e.type == "user"],
        }


def run_text(factory, rules, steps, lines, *, retailer="R022", llm=None):
    conv = Conversation.start(factory, llm or ScriptedLLM(*steps()), Judge(), rules, retailer_id=retailer,
                              clock=lambda: NOW)
    spoken = [s.text for s in conv.opening()]
    for line in lines:
        if conv.state.stage == "ENDED":
            break
        spoken += [s.text for s in conv.handle(line)]
    if conv.state.stage != "ENDED":
        conv.hang_up()  # a script that stops mid-call: the voice run's line drops when the pipeline ends
    return spoken, conv


def run_voice(factory, rules, steps, lines, *, gap=0.6, retailer="R022", llm=None):
    conv = Conversation.start(factory, llm or ScriptedLLM(*steps()), Judge(), rules, retailer_id=retailer,
                              mode="voice", clock=lambda: NOW)
    bridge, _, pipe = bridge_for(conv, audio_s=0.05)
    bridge.open()
    frames = [SleepFrame(0.3)]
    for line in lines:
        frames += [*user_turn(line, language=detect_text_language(line)), SleepFrame(gap)]
    drive(pipe, frames, settle=0.5)
    return [s.text for s in bridge._spoken if not s.resumed], conv, bridge


@pytest.mark.parametrize("name", list(SCRIPTS))
def test_text_and_voice_reach_the_same_outcome_with_the_same_words(name, factory, rules, test_engine, rows):
    steps, lines = SCRIPTS[name]
    text_spoken, text_conv = run_text(factory, rules, steps, lines)
    text_db = snapshot(factory, text_conv)
    reseed(test_engine, rows)
    voice_spoken, voice_conv, bridge = run_voice(factory, rules, steps, lines)
    voice_db = snapshot(factory, voice_conv)
    assert voice_spoken == text_spoken
    assert voice_db == text_db
    assert (voice_conv.state.stage, voice_conv.state.outcome) == (text_conv.state.stage, text_conv.state.outcome)
    assert bridge.dropped == [] and all(s.state == "played" for s in bridge._spoken)


def test_in_voice_a_barge_in_on_the_readback_holds_the_order_until_it_is_heard_in_full(factory, rules):
    steps = lambda: [*IDENTITY, call(item("P001", 3)), say("ठीक है।"), call(("request_readback", {})),  # noqa: E731
                     call(("confirm_order", {"cart_version": 1})), call(("confirm_order", {"cart_version": 1}))]
    conv = Conversation.start(factory, ScriptedLLM(*steps()), Judge(), rules, retailer_id="R022", mode="voice",
                              clock=lambda: NOW)
    bridge, _, pipe = bridge_for(conv, audio_s=0.8)
    bridge.open()
    frames = [SleepFrame(1.0)]
    for line in ("हाँ जी", "Parachute 500 ml के 3 पीस"):
        frames += [*user_turn(line), SleepFrame(1.2)]
    frames += [*user_turn("बस इतना ही"), SleepFrame(0.3),  # the read-back starts playing...
               *user_turn("हाँ हाँ, कर दो"), SleepFrame(1.5),  # ...and the retailer talks over it
               *user_turn("हाँ, प्लेस कर दो")]
    drive(pipe, frames, settle=1.5)
    db = snapshot(factory, conv)
    confirms = [t for t in db["tools"] if t[0] == "confirm_order"]
    assert confirms[0][2:] == (False, "READBACK_REQUIRED")  # the interrupted read-back could not be confirmed
    assert confirms[1][2] is True and db["outcome"] == ("ENDED", "ORDER_PLACED")
    assert db["orders"][0][1] == "हाँ, प्लेस कर दो"  # the yes given after hearing it in full
    assert [s.kind for s in bridge._spoken].count("readback") == 2
