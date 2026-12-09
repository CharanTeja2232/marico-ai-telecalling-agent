"""A voice call in the browser: SmallWebRTC ↔ Pipecat (Silero VAD, Smart Turn, Saaras STT, Bulbul TTS)
↔ VoiceBridge ↔ Conversation, the same agent core Phase 5 evaluated (ADR-018).

    .venv/bin/python -m salesagent.voice.pipeline -t webrtc --retailer R022 --label S3-hi

then open http://localhost:7860/client and press Connect. Paid validation runs under a hard spend
cap (config/voice_budget.yaml): the server refuses to start a call unless the spend so far plus the
worst case for one more call fits, ends a call that runs past its limits, and writes each call's
metered cost to the ledger (docs/eval/voice-live/ledger.jsonl). Use headphones until the echo guard has
been checked live with speakers (plan item 7). Every call writes real rows to the development
database (session, events with per-turn latency, order, stock); reseed it for a clean slate.

    transport.in → Saaras STT → TranscriptTap → user aggregator (VAD + Smart Turn) → VoiceBridge
                 → Bulbul TTS → PlaybackTap → transport.out

There is no Pipecat LLM service: the bridge hands each finished retailer turn to
`Conversation.handle`, which runs the LLM, tools, guards and templates. The user aggregator is used
only for turn-taking (it decides when the retailer has finished and interrupts the bot when they
start); its LLM context is never sent anywhere.
"""

from __future__ import annotations

import argparse
import asyncio
import wave

from loguru import logger
from pipecat.audio.turn.smart_turn.base_smart_turn import SmartTurnParams
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import TTSUpdateSettingsFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMUserAggregator, LLMUserAggregatorParams
from pipecat.processors.audio.audio_buffer_processor import AudioBufferProcessor
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.services.sarvam.stt import SarvamSTTService
from pipecat.services.sarvam.tts import SarvamTTSService
from pipecat.transcriptions.language import Language
from pipecat.transports.base_transport import BaseTransport, TransportParams
from pipecat.turns.user_stop import TurnAnalyzerUserTurnStopStrategy
from pipecat.turns.user_turn_strategies import UserTurnStrategies
from pipecat.workers.runner import WorkerRunner

from salesagent.agent.confirmation import LLMMeaningJudge
from salesagent.agent.conversation import Conversation
from salesagent.agent.llm import MeteredClient, OpenAICompatibleClient
from salesagent.config import VoiceRules, business_rules, settings
from salesagent.db import models as m
from salesagent.db.session import session_factory
from salesagent.voice.bridge import PlaybackTap, TranscriptTap, VoiceBridge
from salesagent.voice.meter import ROOT, CallMeter, append_ledger, call_row, gate, load_budget, load_prices

RECORDINGS = ROOT / "docs" / "eval" / "voice-live" / "recordings"  # git-ignored (size); a demo fallback


def tts_language_frame(language: str) -> TTSUpdateSettingsFrame:
    return TTSUpdateSettingsFrame(delta=SarvamTTSService.Settings(language=Language(language)))


def recorder(path) -> AudioBufferProcessor:
    """Records the call as a stereo WAV (retailer left, agent right), written when the call ends. Local
    only: no API cost. Used to keep a recorded demo as a fallback."""
    rec = AudioBufferProcessor(num_channels=2, auto_start_recording=True)

    @rec.event_handler("on_audio_data")
    async def save(_, audio: bytes, sample_rate: int, num_channels: int):
        path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path), "wb") as f:
            f.setnchannels(num_channels)
            f.setsampwidth(2)
            f.setframerate(sample_rate)
            f.writeframes(audio)
        logger.info(f"Recording saved: {path}")

    return rec


def build(transport: BaseTransport, conv: Conversation, voice: VoiceRules, api_key: str,
          meter: CallMeter | None = None, record_to=None) -> tuple[Pipeline, VoiceBridge]:
    stt = SarvamSTTService(api_key=api_key, mode=voice.stt_mode, keyterms=voice.keyterms,
                           settings=SarvamSTTService.Settings(model=voice.stt_model))
    tts = SarvamTTSService(api_key=api_key, settings=SarvamTTSService.Settings(
        model=voice.tts_model, voice=voice.tts_voice, language=Language(conv.state.language)))
    turns = UserTurnStrategies(stop=[TurnAnalyzerUserTurnStopStrategy(
        turn_analyzer=LocalSmartTurnAnalyzerV3(params=SmartTurnParams(stop_secs=voice.smart_turn_stop_secs)))])
    user = LLMUserAggregator(LLMContext(), params=LLMUserAggregatorParams(
        vad_analyzer=SileroVADAnalyzer(), user_turn_strategies=turns,
        empty_user_turn=None))  # a wordless turn is the bridge's to handle (it resumes what was cut)
    bridge = VoiceBridge(conv, voice, tts_language=tts_language_frame, meter=meter)
    stages = [transport.input(), stt, TranscriptTap(bridge), user, bridge, tts, PlaybackTap(bridge),
              transport.output()]
    if record_to is not None:
        stages.append(recorder(record_to))  # after the output: hears both the retailer and what was played
    return Pipeline(stages), bridge


async def run_bot(transport: BaseTransport, runner_args: RunnerArguments):
    cfg, rules = settings(), business_rules()
    if cfg.sarvam_api_key is None:
        raise SystemExit("SARVAM_API_KEY is not set in .env")
    prices, budget = load_prices(), load_budget()
    demo = bool(getattr(runner_args.cli_args, "demo", False))
    ok, msg = gate(prices, budget, demo=demo)
    logger.info(msg)
    if not ok:
        logger.error("Refusing the call: it could exceed the spend cap.")
        return
    key = cfg.sarvam_api_key.get_secret_value()
    args = runner_args.cli_args
    retailer, label = getattr(args, "retailer", None) or "R022", getattr(args, "label", None) or "adhoc"
    llm = MeteredClient(OpenAICompatibleClient(api_key=key, model=cfg.llm_model))  # agent and judge
    meter = CallMeter(prices, budget, llm=llm)
    factory = session_factory()
    conv = await asyncio.to_thread(Conversation.start, factory, llm, LLMMeaningJudge(llm), rules,
                                   retailer_id=retailer, mode="voice")
    await asyncio.to_thread(conv.record, "voice_start", {"label": label, "stock0": _stock(factory, conv)})
    record_to = RECORDINGS / f"{label}-{conv.session_id}.wav" if getattr(args, "record", False) else None
    pipeline, bridge = build(transport, conv, rules.voice, key, meter=meter, record_to=record_to)
    worker = PipelineWorker(pipeline, params=PipelineParams(enable_metrics=True),
                            idle_timeout_secs=runner_args.pipeline_idle_timeout_secs)
    runner = WorkerRunner(handle_sigint=runner_args.handle_sigint)
    await runner.add_workers(worker)

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info(f"Connected: retailer {retailer}, language {conv.state.language}, session {conv.session_id}")
        bridge.open()

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        await bridge.disconnect()
        logger.info(f"Call over: {conv.state.outcome}; session {conv.session_id}")
        await runner.cancel()

    await runner.run()
    meter.stop()
    row = call_row(label=label, session_id=str(conv.session_id), retailer=retailer, meter=meter,
                   outcome=conv.state.outcome, budget=budget)
    append_ledger(budget.ledger, row)
    await asyncio.to_thread(conv.record, "voice_cost", row)
    c = row["cost"]
    logger.info(f"Call {row['n']} ({label}): {row['seconds']} s, {row['tts_chars']} characters; metered "
                f"₹{c['total_inr']:.2f} (STT ₹{c['stt_inr']:.2f}, TTS ₹{c['tts_inr']:.2f}, LLM ₹{c['llm_inr']:.2f})")
    logger.info(gate(prices, budget, demo=demo)[1])


def _stock(factory, conv: Conversation) -> dict[str, int]:
    """The distributor's stock before the call, for the business-correctness checks."""
    with factory() as s:
        return {i.sku_id: i.available_units for i in s.query(m.DistributorInventory).filter_by(
            distributor_id=conv.distributor_id)}


async def bot(runner_args: RunnerArguments):
    transport = await create_transport(runner_args, {
        "webrtc": lambda: TransportParams(audio_in_enabled=True, audio_out_enabled=True),
    })
    await run_bot(transport, runner_args)


if __name__ == "__main__":
    from pipecat.runner.run import main

    parser = argparse.ArgumentParser(description="Marico telecalling agent: voice call in the browser")
    parser.add_argument("--retailer", default="R022", help="retailer to call (default R022)")
    parser.add_argument("--label", default="adhoc", help="test-matrix label for the spend ledger, e.g. S3-hi")
    parser.add_argument("--demo", action="store_true", help="a demo call: may use the protected demo reserve")
    parser.add_argument("--record", action="store_true", help="save the call as a stereo WAV (local, no API cost)")
    known, _ = parser.parse_known_args()
    allowed, message = gate(load_prices(), load_budget(), demo=known.demo)
    print(message)
    if not allowed:
        raise SystemExit("Not starting: one more call could exceed the spend cap (config/voice_budget.yaml).")
    main(parser)
