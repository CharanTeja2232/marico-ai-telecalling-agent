"""The spend meter, the per-call limits and the gate that keeps paid voice testing within ₹40."""

from pipecat.frames.frames import LLMContextUserTurnFrame
from pipecat.tests.utils import SleepFrame

from salesagent.agent.conversation import Say
from salesagent.agent.llm import MeteredClient
from salesagent.config import business_rules
from salesagent.voice.bridge import VoiceBridge
from salesagent.voice.meter import (
    Budget,
    CallMeter,
    Prices,
    append_ledger,
    call_row,
    demo_calls_admitted,
    gate,
    limit,
    load_budget,
    load_prices,
    read_ledger,
    spent,
    worst_case_call,
)
from tests.voice_support import FakeConv, FakeOutput, FakeTTS, drive, user_turn

PRICES = Prices(stt_per_min=0.49, tts_per_1k_chars=3.0, llm={"input": 15, "cached_input": 5, "output": 60})


def budget(tmp_path, **kw):
    values = {"credits_at_start_inr": 45.0, "cap_inr": 40.0, "max_call_s": 150, "max_tts_chars": 1200,
              "in_flight_chars": 800, "in_flight_s": 60, "tts_retry_margin": 0.10, "llm_worst_case_inr": 0.6,
              "tax_multiplier": 1.18, "ledger": tmp_path / "ledger.jsonl", "demo_reserve_inr": 0.0, **kw}
    return Budget(**values)


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_the_configured_prices_and_budget_load():
    p, b = load_prices(), load_budget()
    assert (p.stt_per_min, p.tts_per_1k_chars, b.cap_inr, b.credits_at_start_inr) == (0.49, 3.0, 40.0, 45.0)
    assert b.tax_multiplier == 1.18 and b.in_flight_chars >= 2 * 374  # one largest Phase 5 reply + one replay
    assert p.llm["output"] == 60  # the highest published LLM price, as in Phase 5


def test_a_call_costs_its_connection_time_characters_and_tokens(tmp_path):
    class LLM:
        def complete(self, messages, tools):
            from salesagent.agent.llm import LLMResponse
            return LLMResponse(text="ok", usage={"prompt_tokens": 10_000, "completion_tokens": 1_000,
                                                 "cached_tokens": 8_000})
    clock, llm = Clock(), MeteredClient(LLM())
    meter = CallMeter(PRICES, budget(tmp_path), llm=llm, clock=clock)
    meter.start()
    meter.tts("x" * 600)
    llm.complete([], None)
    clock.t = 90.0
    meter.stop()
    clock.t = 500.0  # time after the call ended is not billed
    cost = meter.cost()
    assert cost["stt_inr"] == 0.74 and cost["tts_inr"] == 1.8  # 91 s: per-second billing rounds up
    assert cost["llm_inr"] == round((2_000 * 15 + 8_000 * 5 + 1_000 * 60) / 1e6, 3)
    assert abs(cost["total_inr"] - (91 / 60 * 0.49 + 1.8 + 0.13) * 1.18) < 0.01  # GST on top


def test_worst_case_for_one_call_bounds_every_limit_and_what_is_in_flight(tmp_path):
    # 211 s of STT; 2,000 characters (the limit, the reply in flight, one replay) + 10% resends; ₹0.6 LLM; GST
    stt, tts = 211 / 60 * 0.49, 2.0 * 3.0 * 1.1
    assert worst_case_call(PRICES, budget(tmp_path)) == round((stt + tts + 0.6) * 1.18, 2) == 10.53


def test_the_gate_stops_before_a_call_that_could_exceed_the_cap(tmp_path):
    b = budget(tmp_path)
    assert gate(PRICES, b)[0]
    append_ledger(b.ledger, {"type": "text_rehearsal", "cost": {"total_inr": 1.5}})  # rehearsals count too
    for _ in range(9):  # + 9 calls at ₹3 = ₹28.50 metered; ₹11.50 left is enough for one worst case
        append_ledger(b.ledger, {"type": "call", "cost": {"total_inr": 3.0}})
    assert gate(PRICES, b)[0]
    append_ledger(b.ledger, {"type": "call", "cost": {"total_inr": 1.0}})  # ₹10.50 left < ₹10.53
    ok, msg = gate(PRICES, b)
    assert not ok and "₹10.50 left" in msg


def test_a_dashboard_reading_counts_when_it_shows_more_spent_than_the_meter(tmp_path):
    b = budget(tmp_path)
    append_ledger(b.ledger, {"type": "call", "cost": {"total_inr": 2.0}})
    append_ledger(b.ledger, {"type": "dashboard", "balance_inr": 41.5})  # ₹3.50 gone by the dashboard
    assert spent(read_ledger(b.ledger), b) == {"metered_inr": 2.0, "dashboard_inr": 3.5, "used_inr": 3.5}
    append_ledger(b.ledger, {"type": "dashboard", "balance_inr": 44.0})  # dashboard lagging: the meter wins
    assert spent(read_ledger(b.ledger), b)["used_inr"] == 2.0


def test_each_call_is_numbered_with_a_running_total(tmp_path):
    b = budget(tmp_path)
    meter = CallMeter(PRICES, b, clock=Clock())
    meter.tts("y" * 1000)
    first = call_row(label="A0-hi", session_id="s1", retailer="R022", meter=meter, outcome="ORDER_PLACED", budget=b)
    append_ledger(b.ledger, first)
    second = call_row(label="S3-hi", session_id="s2", retailer="R022", meter=meter, outcome=None, budget=b)
    assert (first["n"], second["n"], second["cumulative_metered_inr"]) == (1, 2, round(2 * 3.0 * 1.18, 2))


# --------------------------------------------------------------------------- limits inside a call


def bridge_with_meter(conv, b, *, audio_s=0.1):
    from pipecat.pipeline.pipeline import Pipeline

    from salesagent.voice.bridge import PlaybackTap, TranscriptTap
    meter = CallMeter(PRICES, b)
    bridge = VoiceBridge(conv, business_rules().voice, meter=meter)
    pipe = Pipeline([TranscriptTap(bridge), bridge, FakeTTS(audio_s=audio_s), PlaybackTap(bridge), FakeOutput()])
    return bridge, meter, pipe


def test_past_the_character_limit_the_reply_finishes_then_the_call_hangs_up(tmp_path):
    conv = FakeConv([Say("x" * 80, "llm")], [Say("never", "llm")])
    bridge, meter, pipe = bridge_with_meter(conv, budget(tmp_path, max_tts_chars=50))
    drive(pipe, [*user_turn("हाँ जी"), SleepFrame(0.4), *user_turn("Parachute चाहिए")], settle=0.3)
    assert bridge.stop_reason == "more than 50 characters spoken" and bridge._spoken[-1].state == "played"
    assert [t for t, _ in conv.turns] == ["हाँ जी"]  # nothing after the limit reaches the core
    assert bridge._ended and conv.hang_ups == 1 and meter.tts_chars == 80
    assert ("voice_limit_stop", {"reason": "more than 50 characters spoken"}) in conv.events


def test_a_call_past_its_time_limit_hangs_up(tmp_path):
    conv = FakeConv()
    bridge, meter, pipe = bridge_with_meter(conv, budget(tmp_path, max_call_s=1))
    drive(pipe, [SleepFrame(1.6)], settle=0.2)
    assert bridge.stop_reason == "call longer than 1 s" and bridge._ended and conv.hang_ups == 1
    assert 1.0 <= meter.seconds() < 3.0


def test_a_turn_while_the_call_closes_on_a_limit_is_not_started(tmp_path):
    conv = FakeConv([Say("x" * 80, "llm")], [Say("never", "llm")])
    bridge, _, pipe = bridge_with_meter(conv, budget(tmp_path, max_tts_chars=50), audio_s=0.8)
    late = LLMContextUserTurnFrame(text="Parachute चाहिए", timestamp="")  # arrives while the reply still plays
    drive(pipe, [*user_turn("हाँ जी"), SleepFrame(0.3), late], settle=0.8)
    assert [t for t, _ in conv.turns] == ["हाँ जी"] and bridge.dropped[-1]["reason"] == "limit_reached"
    assert bridge._ended and conv.hang_ups == 1


def test_a_turn_queued_before_the_limit_tripped_does_not_run(tmp_path):
    conv = FakeConv([Say("x" * 80, "llm")], [Say("never", "llm")], delay=0.3)
    bridge, _, pipe = bridge_with_meter(conv, budget(tmp_path, max_tts_chars=50))
    late = LLMContextUserTurnFrame(text="Parachute चाहिए", timestamp="")  # queued while the first turn runs
    drive(pipe, [*user_turn("हाँ जी"), SleepFrame(0.1), late], settle=1.0)
    assert [t for t, _ in conv.turns] == ["हाँ जी"] and bridge.stop_reason and conv.hang_ups == 1


def test_validation_calls_stop_short_of_the_demo_reserve_and_demo_calls_may_use_it(tmp_path):
    b = budget(tmp_path, demo_reserve_inr=12.0)
    assert (limit(b, demo=False), limit(b, demo=True)) == (28.0, 40.0)
    append_ledger(b.ledger, {"type": "call", "cost": {"total_inr": 17.5}})  # ₹10.50 left of 28 < ₹10.53
    assert not gate(PRICES, b)[0]  # a validation call would reach into the reserve
    ok, msg = gate(PRICES, b, demo=True)  # ₹22.50 left of 40
    assert ok and "Demo reserve ₹12" in msg


def test_how_many_demo_calls_the_worst_case_gate_admits():
    worst = 10.53
    assert demo_calls_admitted(12.0, worst, 3.6) == 1  # ₹12 alone: one call, then ₹8.40 < ₹10.53
    assert demo_calls_admitted(17.73, worst, 3.6) == 3  # 10.53 + 2 × 3.6: three calls
    assert demo_calls_admitted(23.4, worst, 3.6) == 4
    assert demo_calls_admitted(10.0, worst, 3.6) == 0
