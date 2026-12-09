"""Offline rehearsal of every paid live call (voice/live_matrix.py), before any credit is spent.

Each script runs through the real agent core and the voice pipeline (fake STT and TTS playing silence
in real time) with a scripted LLM that behaves as a correct agent would, and is then scored by the same
scorecard the live calls will use. This proves, at no cost:

- the tester's exact lines pass the backend's own guards (stated quantity and pack, units, complaint
  detection, the callback offer), so a live failure is the real LLM's or the speech stack's, not the
  script's;
- the bring-up call's barge-in really cuts the read-back and blocks the order until it is heard in full;
- the scorecard computes every metric (business checks, STT accuracy, language, interruptions, latency).

It cannot prove what the real LLM or Saaras will do with the lines: that is what the live calls are for.
"""

import time

import pytest
from pipecat.tests.utils import SleepFrame
from sqlalchemy import select

from salesagent.agent.conversation import Conversation
from salesagent.agent.llm import LLMResponse
from salesagent.db import models as m
from salesagent.voice.live_matrix import BY_CALL, MATRIX
from salesagent.voice.scorecard import render, score, wer
from tests.conftest import NOW
from tests.integration.test_agent_core import Judge, ScriptedLLM, call, item, say
from tests.voice_support import bridge_for, drive, user_turn

pytestmark = pytest.mark.db

ID = call(("confirm_identity", {"status": "confirmed"}))
EN = call(("set_language", {"language_code": "en-IN"}))
RB = call(("request_readback", {}))


def confirm(version):
    return call(("confirm_order", {"cart_version": version}))


# What a correct agent does with each script, one entry per LLM round.
STEPS = {
    "A0-hi": [ID, say("जी, बताइए आज क्या भेजूँ?"),
              call(item("P001", 5, "पीस", "Parachute 500 ml के 5 पीस")), say("ठीक है, 5 पीस नोट कर लिए। और कुछ?"),
              RB, confirm(1), confirm(1)],
    "S1-hi": [ID, say("जी, बताइए आज क्या भेजूँ?"),
              call(item("P001", 10, "पीस", "Parachute 500 ml के 10 पीस")), say("ठीक है, 10 पीस। और कुछ?"),
              EN, call(item("P006", 2, "1-litre pack", "2 packs of Saffola Gold 1 litre")),
              say("Sure, 2 packs of Saffola Gold 1 litre added. Anything else?"), RB, confirm(2)],
    "S3-hi": [ID, say("जी, बताइए।"),
              call(("log_case", {"type": "complaint", "summary": "Ordered 5 Saffola Gold 5 L; only 3 arrived"})),
              say("आज कुछ भेजना है?"),
              call(item("P001", 2, "पीस", "Parachute 500 ml के 2 पीस")), RB, confirm(1)],
    "S2-en": [ID, EN, say("Thank you. What would you like to order today?"),
              call(item("P006", 10, "1-litre pack", "10 packs of Saffola Gold 1 litre")),
              say("Sorry, Saffola Gold 1 litre is out of stock. Saffola Active 1 litre is available. "
                  "Shall I add 10 packs of that?"),
              call(item("P008", 10, "1-litre pack", "10 packs of Saffola Active 1 litre")), RB, confirm(1), confirm(1)],
    "S5-en": [ID, EN, say("Thank you. What would you like today?"),
              call(item("P001", 10, "box", "10 boxes of Parachute Coconut Oil 500 ml")),
              say("Parachute 500 ml comes in pieces, not boxes. How many pieces would you like?"),
              call(item("P001", 10, "piece", "10 pieces")), RB, confirm(1)],
    "S4-te": [ID, say("ధన్యవాదాలు. ఈరోజు ఏమి పంపమంటారు?"),
              call(item("P004", 5, "piece", "Parachute Advansed Jasmine 200 ml 5 పీసులు")),
              call(item("P005", 6, "piece", "Parachute Advansed Aloe Vera 200 ml 6 పీసులు")),
              say("సరే, నోట్ చేశాను. ఇంకా ఏమైనా?"),
              call(item("P004", 8, "piece", "Jasmine 8 పీసులు")), RB, confirm(3), confirm(3)],
    "R1-hi": [ID, say("जी, आपने Saffola Gold 5 litre आखिरी बार 4 हफ्ते पहले लिया था। क्या अभी उसके 6 पीस चाहिए?"),
              call(item("P007", 2, "5 litre pack", "2 पीस")), say("ठीक है, 2 पीस। और कुछ?"),
              call(item("P001", 5, "पीस", "Parachute आधा लीटर वाले 5 पीस")), say("जी।"),
              RB, confirm(2), confirm(2)],
    "S6-te": [ID, say("ధన్యవాదాలు! ఈరోజు ఆర్డర్ ఇస్తారా?"),
              say("పరవాలేదు. రేపు మళ్ళీ కాల్ చేయమంటారా?"),
              call(("schedule_callback", {"due_at": "2026-11-21T11:00:00+05:30", "reason": "owner away today"}))],
}


def rehearse(factory, rules, live, *, audio_s=0.3, gap=1.4, barge_after=0.25):
    conv = Conversation.start(factory, ScriptedLLM(*STEPS[live.id]), Judge(), rules, retailer_id=live.retailer,
                              mode="voice", clock=lambda: NOW)
    with factory() as s:
        stock0 = {i.sku_id: i.available_units for i in s.query(m.DistributorInventory).filter_by(
            distributor_id=conv.distributor_id)}
    conv.record("voice_start", {"label": live.id, "stock0": stock0})
    bridge, _, pipe = bridge_for(conv, audio_s=audio_s)
    bridge.open()
    frames = [SleepFrame(gap)]
    for i, (line, lang) in enumerate(live.lines):
        if "while the read-back is still playing" in live.cue.get(i, ""):
            frames[-1] = SleepFrame(barge_after)  # speak over the read-back, as the tester will
        frames += [*user_turn(line, language=lang), SleepFrame(gap if i + 1 < len(live.lines) else gap + 1.0)]
    drive(pipe, frames, settle=0.5)
    return conv, bridge


def test_every_live_call_has_a_rehearsal_and_the_matrix_is_two_calls_per_language():
    assert set(STEPS) == set(BY_CALL)
    scenario_calls = [c for c in MATRIX if c.scenario and not c.id.startswith("R1")]
    assert sorted(c.scenario for c in scenario_calls) == ["S1", "S2", "S3", "S4", "S5", "S6"]
    assert sorted(c.language for c in scenario_calls) == ["en", "en", "hi", "hi", "te", "te"]


@pytest.mark.parametrize("call_id", [c.id for c in MATRIX])
def test_the_live_script_passes_offline(call_id, factory, rules):
    live = BY_CALL[call_id]
    barge = call_id in ("A0-hi", "R1-hi", "S2-en", "S4-te")
    conv, bridge = rehearse(factory, rules, live, audio_s=1.0 if barge else 0.3, gap=2.6 if barge else 1.4)
    card = score(factory, live, conv.session_id)
    assert card["passed"], render(card)
    assert all(x["wer"] == 0.0 and x["numbers_ok"] for x in card["stt"])  # the fake STT hears the script exactly
    assert card["language"]["stt_language_right"] == len(live.lines)
    assert card["latency"]["summary"]["turns"] >= len(live.lines) - 1


def test_the_bring_up_barge_in_cuts_the_readback_and_only_the_yes_after_it_places_the_order(factory, rules):
    live = BY_CALL["A0-hi"]
    conv, bridge = rehearse(factory, rules, live, audio_s=1.0, gap=2.6)
    card = score(factory, live, conv.session_id)
    statuses = [r["status"] for r in card["interruptions"]["readback_reports"]]
    assert statuses == ["interrupted", "completed"]
    assert card["interruptions"]["confirm_refused_readback_required"] == 1
    assert card["orders"][0]["confirmation_text"] == "हाँ, ऑर्डर प्लेस कर दीजिए।"


class SlowLLM(ScriptedLLM):
    def complete(self, messages, tools):
        time.sleep(self.delay)
        return super().complete(messages, tools)


def test_a_yes_said_while_the_readback_was_being_prepared_cannot_confirm_it(factory, rules):
    """The retailer says 'haan' while the agent is still working out the read-back. The read-back is held
    until they stop, then plays in full, but their 'haan' came before it. Its turn was queued before the
    playback report, so the core sees the read-back as not yet heard, however long that turn takes."""
    llm = SlowLLM(ID, say("जी, बताइए।"), call(item("P001", 5, "पीस", "Parachute 500 ml के 5 पीस")), say("जी।"),
                  RB, confirm(1), confirm(1))
    llm.delay = 0.35  # each LLM round outlasts the 0.2 s read-back below
    conv = Conversation.start(factory, llm, Judge(), rules, retailer_id="R022", mode="voice", clock=lambda: NOW)
    bridge, _, pipe = bridge_for(conv, audio_s=0.2)
    bridge.open()
    frames = [SleepFrame(0.6), *user_turn("हाँ जी"), SleepFrame(1.5), *user_turn("Parachute 500 ml के 5 पीस"),
              SleepFrame(1.5), *user_turn("बस इतना ही"), SleepFrame(0.1),
              *user_turn("हाँ हाँ, कर दो", speak_s=0.5),  # spoken while the read-back is being prepared
              SleepFrame(2.5), *user_turn("हाँ, प्लेस कर दो")]
    drive(pipe, frames, settle=2.0)
    with factory() as s:
        tools = [e.payload for e in s.scalars(select(m.CallEvent).where(
            m.CallEvent.session_id == conv.session_id, m.CallEvent.type == "tool").order_by(m.CallEvent.seq))]
        order = s.scalar(select(m.Order))
    results = [t["result"] for t in tools if t["name"] == "confirm_order"]
    assert results[0].get("error") == "READBACK_REQUIRED"
    assert order is not None and order.confirmation_text == "हाँ, प्लेस कर दो"


def test_word_error_rate():
    assert wer("Parachute 500 ml के 5 पीस", "parachute 500 ml के 5 पीस।") == 0.0
    assert wer("Parachute 500 ml के 5 पीस", "पैराशूट 500 ml के पाँच पीस") == 0.33  # 2 of 6 words
    assert wer("a b", "") == 1.0 and wer("", "") == 0.0


def test_a_fully_heard_read_back_still_places_the_order_quickly(factory, rules):
    """Control for the test above: the same call with the yes after the read-back places the order."""
    llm = ScriptedLLM(ID, say("जी, बताइए।"), call(item("P001", 5, "पीस", "Parachute 500 ml के 5 पीस")), say("जी।"),
                      RB, confirm(1))
    conv = Conversation.start(factory, llm, Judge(), rules, retailer_id="R022", mode="voice", clock=lambda: NOW)
    bridge, _, pipe = bridge_for(conv, audio_s=0.2)
    bridge.open()
    frames = [SleepFrame(0.6)]
    for line in ("हाँ जी", "Parachute 500 ml के 5 पीस", "बस इतना ही", "हाँ, प्लेस कर दो"):
        frames += [*user_turn(line), SleepFrame(1.0)]
    drive(pipe, frames, settle=0.5)
    assert conv.state.outcome == "ORDER_PLACED"


def test_scripted_llm_steps_are_all_used():
    for call_id, steps in STEPS.items():
        assert all(isinstance(s, LLMResponse) for s in steps), call_id


@pytest.mark.parametrize("call_id", ["A0-hi", "S6-te"])
def test_the_paid_text_rehearsal_runner_works_offline(call_id, factory, rules):
    """The runner the real-LLM rehearsal uses, driven by the scripted agent: it reports the barge-in's
    read-back as cut and every other read-back as heard, and scores the call."""
    from salesagent.agent.llm import MeteredClient
    from salesagent.voice.rehearse import rehearse as text_rehearse
    card = text_rehearse(BY_CALL[call_id], factory, MeteredClient(ScriptedLLM(*STEPS[call_id])), rules, Judge())
    assert card["passed"], render(card)
    if call_id == "A0-hi":
        assert [r["status"] for r in card["interruptions"]["readback_reports"]] == ["interrupted", "completed"]


def test_turns_are_matched_to_script_lines_by_content_not_position():
    from salesagent.voice.scorecard import align
    script = [("हाँ जी, बोलिए।", "hi-IN"), ("Parachute 500 ml के 2 पीस भेज दीजिए।", "hi-IN"),
              ("हाँ, प्लेस कर दीजिए।", "hi-IN")]
    heard = ["हाँ जी बोलिए", "जी, 500 ml वाला", "Parachute 500 ml के 2 पीस भेज दीजिए", "हाँ प्लेस कर दीजिए"]
    assert align(script, heard) == {0: 0, 1: 2, 2: 3}  # the improvised answer matches no line


def test_when_the_agent_asks_before_reading_back_the_optional_confirmation_completes_the_order(factory, rules):
    """The real LLM's S4-te behaviour in the text rehearsal: after 'that's all' it asked 'shall I read the
    order out?', so 'yes, place it' got the read-back and the script ran out. The optional line confirms."""
    from salesagent.agent.llm import MeteredClient
    from salesagent.voice.rehearse import rehearse as text_rehearse
    steps = [ID, say("ధన్యవాదాలు. ఈరోజు ఏమి పంపమంటారు?"),
             call(item("P004", 5, "piece", "Parachute Advansed Jasmine 200 ml 5 పీసులు")),
             call(item("P005", 6, "piece", "Parachute Advansed Aloe Vera 200 ml 6 పీసులు")), say("సరే. ఇంకా ఏమైనా?"),
             call(item("P004", 8, "piece", "Jasmine 8 పీసులు")), say("ఆర్డర్ ఒకసారి చదివి వినిపించమంటారా?"),
             RB, confirm(3)]
    import dataclasses
    s4 = BY_CALL["S4-te"]  # its 4-line form, before the barge-in line was added for the live run
    live = dataclasses.replace(s4, lines=[s4.lines[i] for i in (0, 1, 2, 4)], cue={2: s4.cue[2]}, voice={})
    card = text_rehearse(live, factory, MeteredClient(ScriptedLLM(*steps)), rules, Judge())
    assert card["passed"], render(card)
    assert card["stt"][-1]["optional"] and card["stt"][-1]["heard"] == live.confirm_line[0]
