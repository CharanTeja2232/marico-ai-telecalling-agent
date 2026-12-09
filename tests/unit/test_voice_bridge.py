"""The voice bridge with a fake TTS and output transport (real Pipecat frames and pipeline, no audio,
no Sarvam): one turn at a time, read-back heard in full, barge-in, echo, duplicates, disconnects."""

import asyncio

from pipecat.frames.frames import (
    InterruptionFrame,
    TranscriptionFrame,
    TTSUpdateSettingsFrame,
    UserStartedSpeakingFrame,
)
from pipecat.tests.utils import SleepFrame, run_test

from salesagent.agent.conversation import Say
from salesagent.voice.bridge import echo_overlap, normalise, tokens
from tests.voice_support import FakeConv, bridge_for, drive, user_turn

READBACK = Say("तो आपका ऑर्डर है: Parachute 500 ml, 15 पीस। कुल ₹2,640। क्या मैं ये ऑर्डर प्लेस कर दूँ?", "template",
               readback=(1, 2))


def spoken(bridge):
    return [(s.kind, s.state) for s in bridge._spoken]


# --------------------------------------------------------------------------- text helpers


def test_tokens_ignore_punctuation_case_and_danda():
    assert tokens("3 pack रख दूँ?") == ["3", "pack", "रख", "दूँ"]
    assert normalise("Haan, JI।") == "haan ji"


def test_echo_overlap_is_the_share_of_heard_words_the_bot_said():
    bot = ["Peanut Butter के 3 pack रख दूँ?"]
    assert echo_overlap("3 pack रख दूँ", bot) == 1.0  # Phase 0 L2: the bot heard its own question
    assert echo_overlap("नहीं, 5 pack रख दो", bot) == 0.4  # a real answer that reuses two words
    assert echo_overlap("", bot) == 0.0


# --------------------------------------------------------------------------- turns


def test_a_turn_reaches_the_core_with_the_stt_language_and_its_reply_is_spoken():
    conv = FakeConv([Say("15 पीस नोट कर लिए।", "llm")])
    bridge, tts, pipe = bridge_for(conv)
    drive(pipe, user_turn("Parachute 500 ml के 15 पीस", language="hi-IN"))
    assert conv.turns == [("Parachute 500 ml के 15 पीस", "hi-IN")]
    assert [f.text for f in tts.received] == ["15 पीस नोट कर लिए।"] and spoken(bridge) == [("llm", "played")]


def test_turns_run_one_at_a_time_and_turns_that_queue_up_are_merged():
    conv = FakeConv(delay=0.3)
    bridge, _, pipe = bridge_for(conv)
    drive(pipe, [*user_turn("Parachute के 15"), SleepFrame(0.05), *user_turn("और Saffola Gold"),
                 *user_turn("1 litre वाला")], settle=1.0)
    assert conv.max_active == 1  # never two turns in the core at once (§9a)
    assert [t for t, _ in conv.turns] == ["Parachute के 15", "और Saffola Gold 1 litre वाला"]


def test_a_reply_ready_while_the_retailer_is_still_talking_waits_for_them_to_stop():
    conv = FakeConv([Say("जी, बताइए।", "llm")], delay=0.1)
    bridge, tts, pipe = bridge_for(conv)
    frames = [*user_turn("हाँ जी"), UserStartedSpeakingFrame(), InterruptionFrame(), SleepFrame(0.3)]
    drive(pipe, frames, settle=0.0)
    assert tts.received == [] and bridge._held  # never talks over the retailer
    conv2 = FakeConv([Say("जी, बताइए।", "llm")], delay=0.1)
    bridge2, tts2, pipe2 = bridge_for(conv2)
    drive(pipe2, [*user_turn("हाँ जी"), *user_turn("Parachute चाहिए", speak_s=0.3)], settle=0.6)
    assert tts2.received[0].text == "जी, बताइए।" and [t for t, _ in conv2.turns] == ["हाँ जी", "Parachute चाहिए"]


def test_a_duplicate_turn_before_any_reply_is_dropped():
    conv = FakeConv(delay=0.3)
    bridge, _, pipe = bridge_for(conv)
    drive(pipe, [*user_turn("हाँ, कर दो", transcript=False), *user_turn("हाँ कर दो।", transcript=False)], settle=0.6)
    assert [t for t, _ in conv.turns] == ["हाँ, कर दो"] and bridge.dropped[0]["reason"] == "duplicate"


def test_the_same_words_after_a_reply_are_a_new_turn():
    conv = FakeConv()
    bridge, _, pipe = bridge_for(conv)
    drive(pipe, [*user_turn("हाँ"), SleepFrame(0.3), *user_turn("हाँ")])
    assert [t for t, _ in conv.turns] == ["हाँ", "हाँ"] and bridge.dropped == []


def test_a_repeated_final_transcript_never_reaches_the_aggregator():
    conv = FakeConv()
    bridge, _, pipe = bridge_for(conv)
    frames = [TranscriptionFrame("15 पीस", "u1", "", language="hi-IN"),
              TranscriptionFrame("15 पीस।", "u1", "", language="hi-IN")]
    drive(pipe, frames, settle=0.1)
    assert bridge.dropped == [{"text": "15 पीस।", "reason": "repeated_transcript"}]


# --------------------------------------------------------------------------- read-back heard in full


def test_a_readback_counts_only_after_its_audio_played_uninterrupted():
    conv = FakeConv([READBACK])
    bridge, _, pipe = bridge_for(conv, audio_s=0.3)
    drive(pipe, user_turn("बस इतना ही"), settle=0.0)
    assert conv.reports == []  # text produced, audio still playing: not heard yet
    conv = FakeConv([READBACK])
    bridge, _, pipe = bridge_for(conv, audio_s=0.3)
    drive(pipe, user_turn("बस इतना ही"), settle=0.6)
    assert conv.reports == [((1, 2), True)] and spoken(bridge) == [("readback", "played")]


def test_barge_in_during_the_readback_marks_it_interrupted_and_the_retailer_is_heard():
    conv = FakeConv([READBACK], [Say("ठीक है, 20 कर दिए।", "llm")])
    bridge, _, pipe = bridge_for(conv, audio_s=0.8)
    drive(pipe, [*user_turn("बस इतना ही"), SleepFrame(0.2), *user_turn("रुको, 20 कर दो")], settle=0.5)
    assert conv.reports == [((1, 2), False)]
    assert [t for t, _ in conv.turns] == ["बस इतना ही", "रुको, 20 कर दो"]
    assert any(k == "voice_interrupted" for k, _ in conv.events)


def test_an_interrupted_readback_never_completes_from_a_later_drain():
    conv = FakeConv([READBACK])
    bridge, _, pipe = bridge_for(conv, audio_s=0.8)
    drive(pipe, [*user_turn("बस इतना ही"), SleepFrame(0.2), *user_turn("हाँ")], settle=1.2)
    assert conv.reports[0] == ((1, 2), False) and ((1, 2), True) not in conv.reports


# --------------------------------------------------------------------------- self-hearing


def test_the_bot_hearing_its_own_question_is_dropped_and_the_cut_question_is_said_again():
    question = Say("Peanut Butter के 3 pack रख दूँ?", "llm")
    conv = FakeConv([question])
    bridge, tts, pipe = bridge_for(conv, audio_s=0.6)
    drive(pipe, [*user_turn("हाँ"), SleepFrame(0.15), *user_turn("3 pack रख दूँ")], settle=1.0)
    assert [t for t, _ in conv.turns] == ["हाँ"]  # the echo never reached the core (L2)
    assert bridge.dropped[0]["reason"] == "echo"
    assert [f.text for f in tts.received].count(question.text) == 2 and spoken(bridge)[-1] == ("llm", "played")


def test_a_real_answer_during_bot_speech_is_not_echo():
    conv = FakeConv([Say("Peanut Butter के 3 pack रख दूँ?", "llm")])
    bridge, _, pipe = bridge_for(conv, audio_s=0.6)
    drive(pipe, [*user_turn("हाँ"), SleepFrame(0.15), *user_turn("नहीं, 5 pack रख दो")], settle=0.5)
    assert [t for t, _ in conv.turns] == ["हाँ", "नहीं, 5 pack रख दो"] and bridge.dropped == []


def test_the_same_words_after_the_bot_stopped_are_not_echo():
    conv = FakeConv([Say("Parachute या Saffola?", "llm")])
    bridge, _, pipe = bridge_for(conv, audio_s=0.1)
    drive(pipe, [*user_turn("तेल चाहिए"), SleepFrame(0.4), *user_turn("Parachute")])
    assert [t for t, _ in conv.turns] == ["तेल चाहिए", "Parachute"]


def test_a_cough_that_cut_the_bot_off_resumes_what_was_cut():
    question = Say("और कुछ चाहिए?", "llm")
    conv = FakeConv([question])
    bridge, tts, pipe = bridge_for(conv, audio_s=0.6)
    drive(pipe, [*user_turn("हाँ"), SleepFrame(0.15), *user_turn("", transcript=False)], settle=1.2)
    assert [t for t, _ in conv.turns] == ["हाँ"] and [f.text for f in tts.received].count(question.text) == 2


def test_an_echo_that_cut_the_readback_lets_the_replayed_readback_complete():
    conv = FakeConv([READBACK])
    bridge, _, pipe = bridge_for(conv, audio_s=0.5)
    drive(pipe, [*user_turn("बस"), SleepFrame(0.15), *user_turn("क्या मैं ये ऑर्डर प्लेस कर दूँ")], settle=1.2)
    assert conv.reports == [((1, 2), False), ((1, 2), True)]  # heard in full on the replay


# --------------------------------------------------------------------------- opening, closing, language, hang-up


def test_the_opening_and_the_closing_cannot_be_interrupted_and_the_call_ends_after_the_closing():
    def close(c):
        c.state.stage = "ENDED"
        return [Say("आपका ₹2,640 का ऑर्डर दर्ज हो गया है।", "template"), Say("धन्यवाद!", "template")]
    conv = FakeConv(close)
    bridge, tts, pipe = bridge_for(conv, audio_s=0.3)
    bridge.open()
    drive(pipe, [SleepFrame(0.1), UserStartedSpeakingFrame(), InterruptionFrame(), SleepFrame(0.5),
                 *user_turn("हाँ, प्लेस कर दो")], settle=1.0)
    assert [f.interruptible for f in tts.received] == [False, False, False]
    assert spoken(bridge) == [("opening", "played"), ("template", "played"), ("template", "played")]
    assert bridge._ended and conv.hang_ups == 0


def test_tts_switches_language_before_the_reply_in_the_new_language():
    def switch(c):
        c.state.language = "en-IN"
        return [Say("Sure, how many packs?", "llm")]
    conv = FakeConv(switch)
    bridge, tts, pipe = bridge_for(conv, tts_language=lambda lang: TTSUpdateSettingsFrame(delta={"language": lang}))
    drive(pipe, user_turn("Can we speak in English please", language="en-IN"))
    assert isinstance(tts.received[0], TTSUpdateSettingsFrame) and tts.received[1].text == "Sure, how many packs?"


def test_disconnect_drops_unanswered_turns_and_hangs_up_once():
    conv = FakeConv(delay=0.3)
    bridge, _, pipe = bridge_for(conv)

    async def scenario():
        async def hang_up_soon():
            await asyncio.sleep(0.25)
            await bridge.disconnect()
        await asyncio.gather(run_test(pipe, frames_to_send=[*user_turn("हाँ"), *user_turn("Parachute"),
                                                             SleepFrame(0.8)]), hang_up_soon())
    asyncio.run(scenario())
    assert [t for t, _ in conv.turns] == ["हाँ"] and conv.hang_ups == 1


def test_every_answered_turn_gets_a_latency_row_with_each_stage():
    conv = FakeConv([Say("जी।", "llm")])
    bridge, _, pipe = bridge_for(conv)
    drive(pipe, user_turn("हाँ जी"))
    (row,) = bridge.latency
    assert {"stt_ms", "turn_ms", "queue_ms", "agent_ms", "llm_ms", "rewrite_ms", "tts_ms", "meaningful_ms"} <= set(row)
    assert row["meaningful_ms"] >= row["turn_ms"] + row["tts_ms"] - 5
    assert ("latency", row) in conv.events


# --------------------------------------------------------------------------- the real pipeline, latency report


def test_the_real_pipeline_assembles_in_order_without_connecting():
    from pipecat.processors.frame_processor import FrameProcessor

    from salesagent.config import business_rules
    from salesagent.voice import pipeline as vp

    class Transport:
        def input(self):
            return FrameProcessor(name="in")

        def output(self):
            return FrameProcessor(name="out")

    pipe, bridge = vp.build(Transport(), FakeConv(), business_rules().voice, "not-a-key")
    names = [type(p).__name__ for p in pipe.processors][1:-1]
    assert names == ["FrameProcessor", "SarvamSTTService", "TranscriptTap", "LLMUserAggregator", "VoiceBridge",
                     "SarvamTTSService", "PlaybackTap", "FrameProcessor"]  # no LLM service (ADR-018)
    assert vp.tts_language_frame("te-IN").delta.language == "te-IN"


def test_latency_summary_splits_tool_turns_and_skips_cut_ones():
    from salesagent.voice.report import pct, render, summarise

    rows = [{"meaningful_ms": 900, "tools_ms": 0, "llm_rounds": 1, "rewrite_ms": 0},
            {"meaningful_ms": 1500, "tools_ms": 40, "llm_rounds": 2, "rewrite_ms": 0},
            {"meaningful_ms": 2100, "tools_ms": 30, "llm_rounds": 3, "rewrite_ms": 800},
            {"meaningful_ms": None, "cut_before_audio": True}]
    s = summarise(rows)
    assert s["turns"] == 4 and s["cut_before_audio"] == 1 and s["rewrites"] == 1
    assert s["tool"]["meaningful_ms"] == {"n": 2, "p50": 1800, "p95": 2070}
    assert s["no_tool"]["meaningful_ms"]["p50"] == 900 and pct([1, 2, 3, 4], 0.5) == 2
    assert "Speech end → first meaningful audio" in render(s)
