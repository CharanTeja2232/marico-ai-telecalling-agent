"""The agent core's voice-mode contract with the bridge (ADR-018): a read-back counts only once its
audio was heard in full, reports are tied to one read-back, and a dropped line still logs requests."""

import pytest
from sqlalchemy import select

from salesagent.db import models as m
from tests.integration.test_agent_core import IDENTITY, ScriptedLLM, call, item, orders, say, start

pytestmark = pytest.mark.db


def to_readback(factory, rules, *more):
    llm = ScriptedLLM(*IDENTITY, call(item("P001", 3)), say("ठीक है, और कुछ?"), call(("request_readback", {})), *more)
    c = start(factory, rules, llm, mode="voice")
    c.handle("हाँ जी")
    c.handle("Parachute 500 ml के 3 पीस")
    out = c.handle("बस इतना ही")
    return c, out


def test_in_voice_the_readback_is_tagged_and_pending_until_the_bridge_reports_it_heard(factory, rules):
    c, out = to_readback(factory, rules)
    rb = c.state.readback
    assert out[-1].text == rb.text and out[-1].readback == (rb.version, rb.turn_index)
    assert rb.status == "pending" and all(s.readback is None for s in out[:-1])


def test_a_yes_before_the_readback_was_heard_reads_it_again_and_places_nothing(factory, rules):
    c, first = to_readback(factory, rules, call(("confirm_order", {"cart_version": 1})),
                           call(("confirm_order", {"cart_version": 1})))
    out = c.handle("हाँ, कर दो")  # the bridge never reported the audio as played
    assert orders(factory) == 0 and out[-1].readback is not None and out[-1].readback != first[-1].readback
    assert c.readback_played(out[-1].readback, True)
    out = c.handle("हाँ, प्लेस कर दो")
    assert orders(factory) == 1 and c.state.outcome == "ORDER_PLACED"


def test_an_interrupted_readback_cannot_be_confirmed(factory, rules):
    c, out = to_readback(factory, rules, call(("confirm_order", {"cart_version": 1})))
    assert c.readback_played(out[-1].readback, False) and c.state.readback.status == "interrupted"
    again = c.handle("हाँ")
    assert orders(factory) == 0 and again[-1].readback is not None  # read back in full again


def test_a_late_report_about_an_earlier_readback_cannot_complete_a_newer_one(factory, rules):
    c, first = to_readback(factory, rules, call(("confirm_order", {"cart_version": 1})))
    newer = c.handle("हाँ")[-1].readback  # pending -> read again
    assert not c.readback_played(first[-1].readback, True)
    assert c.state.readback.status == "pending" and (c.state.readback.version, c.state.readback.turn_index) == newer


def test_a_replayed_readback_completes_after_an_echo_cut_it(factory, rules):
    c, out = to_readback(factory, rules)
    key = out[-1].readback
    assert c.readback_played(key, False) and c.readback_played(key, True)
    assert c.state.readback.status == "completed" and not c.readback_played(key, False)


def test_a_dropped_line_logs_the_open_complaint_and_ends_the_call_dropped(factory, rules):
    llm = ScriptedLLM(*IDENTITY, say("ओह, कितनी बोतलें लीक थीं?"))
    c = start(factory, rules, llm, mode="voice")
    c.handle("हाँ जी")
    c.handle("पिछली डिलीवरी में Parachute की 2 बोतलें लीक थीं")
    assert "complaint" in c.state.open_requests
    c.hang_up()
    c.hang_up()  # a second disconnect report is harmless
    with factory() as s:
        cases = [x.type for x in s.scalars(select(m.Case))]
        session = s.get(m.CallSession, c.session_id)
    assert cases == ["complaint"] and session.outcome == "DROPPED" and session.stage == "ENDED"
    assert c.state.stage == "ENDED" and c.handle("हेलो?") == []


def test_each_turn_reports_where_its_time_went(factory, rules):
    c, _ = to_readback(factory, rules)
    assert c.timing["llm_rounds"] == 1 and c.timing["total_ms"] >= c.timing["llm_ms"] + c.timing["tools_ms"]
