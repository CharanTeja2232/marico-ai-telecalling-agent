"""The real entry point, `voice.pipeline.run_bot`, end to end with no network and no credit: the Sarvam
STT and TTS classes and the LLM client are swapped for fakes; everything else is real (spend gate,
Conversation.start, the voice_start event, Silero VAD, Smart Turn, the user aggregator, the bridge, the
connect and disconnect handlers, the ledger row). A wiring bug here would otherwise cost a paid call."""

import asyncio
from types import SimpleNamespace

import pytest
from pipecat.processors.frame_processor import FrameProcessor
from pipecat.services.sarvam.stt import SarvamSTTService
from pipecat.services.sarvam.tts import SarvamTTSService
from sqlalchemy import select

from salesagent.db import models as m
from salesagent.voice import pipeline as vp
from salesagent.voice.meter import Budget, read_ledger
from tests.integration.test_agent_core import ScriptedLLM
from tests.voice_support import FakeTTS

pytestmark = pytest.mark.db


class Passthrough(FrameProcessor):
    """Forwards every frame (a bare FrameProcessor swallows them, StartFrame included)."""

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        await self.push_frame(frame, direction)


class Transport:
    def __init__(self):
        self.handlers = {}

    def input(self):
        return Passthrough(name="transport-in")

    def output(self):
        return Passthrough(name="transport-out")

    def event_handler(self, name):
        def register(fn):
            self.handlers[name] = fn
            return fn
        return register


class FakeSTT(Passthrough):
    Settings = SarvamSTTService.Settings

    def __init__(self, **kwargs):
        super().__init__()


class FakeSarvamTTS(FakeTTS):
    Settings = SarvamTTSService.Settings

    def __init__(self, **kwargs):
        super().__init__(audio_s=0.05)


def budget(tmp_path, cap=40.0):
    return Budget(credits_at_start_inr=45.0, cap_inr=cap, max_call_s=150, max_tts_chars=1200, in_flight_chars=800,
                  in_flight_s=60, tts_retry_margin=0.1, llm_worst_case_inr=0.6, tax_multiplier=1.18,
                  ledger=tmp_path / "ledger.jsonl")


@pytest.fixture
def offline(monkeypatch, factory, tmp_path):
    monkeypatch.setattr(vp, "SarvamSTTService", FakeSTT)
    monkeypatch.setattr(vp, "SarvamTTSService", FakeSarvamTTS)
    monkeypatch.setattr(vp, "OpenAICompatibleClient", lambda **kw: ScriptedLLM())
    monkeypatch.setattr(vp, "session_factory", lambda: factory)
    b = budget(tmp_path)
    monkeypatch.setattr(vp, "load_budget", lambda: b)
    return b


def args(label="wiring", **extra):
    return SimpleNamespace(cli_args=SimpleNamespace(retailer="R022", label=label, **extra),
                           pipeline_idle_timeout_secs=None, handle_sigint=False)


def test_a_call_connects_speaks_the_opening_hangs_up_and_is_metered(offline, factory):
    transport = Transport()

    async def call():
        bot = asyncio.create_task(vp.run_bot(transport, args()))
        for _ in range(200):
            if "on_client_connected" in transport.handlers or bot.done():
                break
            await asyncio.sleep(0.05)
        if bot.done():
            bot.result()  # raise what went wrong
        await asyncio.sleep(3.0)  # the pipeline starts (Silero and Smart Turn load their models)
        await transport.handlers["on_client_connected"](transport, None)
        await asyncio.sleep(1.0)  # the opening is spoken
        await transport.handlers["on_client_disconnected"](transport, None)
        await asyncio.wait_for(bot, 10)

    asyncio.run(call())
    (row,) = read_ledger(offline.ledger)
    assert row["type"] == "call" and row["label"] == "wiring" and row["outcome"] == "DROPPED"
    assert row["tts_chars"] > 50 and 0 < row["cost"]["total_inr"] < 1  # the opening, ~1 s of STT
    with factory() as s:
        kinds = [e.type for e in s.scalars(select(m.CallEvent).where(
            m.CallEvent.session_id == row["session_id"]).order_by(m.CallEvent.seq))]
    assert kinds[0] == "voice_start" and "hang_up" in kinds and kinds[-1] == "voice_cost"


def test_the_gate_refuses_a_call_that_could_cross_the_cap(offline, monkeypatch, tmp_path, factory):
    monkeypatch.setattr(vp, "load_budget", lambda: budget(tmp_path, cap=5.0))  # less than one worst case
    asyncio.run(vp.run_bot(Transport(), args()))
    with factory() as s:
        assert s.scalar(select(m.CallSession)) is None  # refused before any session (or Sarvam) was touched


def test_a_recorded_call_is_saved_as_a_stereo_wav(offline, monkeypatch, tmp_path):
    import wave
    monkeypatch.setattr(vp, "RECORDINGS", tmp_path / "recordings")
    transport = Transport()

    async def call():
        bot = asyncio.create_task(vp.run_bot(transport, args(label="rec", record=True)))
        for _ in range(200):
            if "on_client_connected" in transport.handlers or bot.done():
                break
            await asyncio.sleep(0.05)
        await asyncio.sleep(3.0)
        await transport.handlers["on_client_connected"](transport, None)
        await asyncio.sleep(1.0)
        await transport.handlers["on_client_disconnected"](transport, None)
        await asyncio.wait_for(bot, 10)

    asyncio.run(call())
    (wav,) = (tmp_path / "recordings").glob("rec-*.wav")
    with wave.open(str(wav)) as f:
        assert f.getnchannels() == 2 and f.getnframes() > 0  # the opening, on the agent's channel
