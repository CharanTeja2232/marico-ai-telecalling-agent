"""A voice call in the browser: SmallWebRTC ↔ Pipecat (Silero VAD, Smart Turn, Saaras STT, Bulbul TTS)
↔ VoiceBridge ↔ Conversation, the same agent core Phase 5 evaluated (ADR-018).

    .venv/bin/python -m salesagent.voice.pipeline --retailer R022

then open http://localhost:7860/client and press Connect. Use headphones until the echo guard has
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

from loguru import logger
from pipecat.audio.turn.smart_turn.base_smart_turn import SmartTurnParams
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import TTSUpdateSettingsFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMUserAggregator, LLMUserAggregatorParams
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
from salesagent.agent.llm import OpenAICompatibleClient
from salesagent.config import VoiceRules, business_rules, settings
from salesagent.db.session import session_factory
from salesagent.voice.bridge import PlaybackTap, TranscriptTap, VoiceBridge


def tts_language_frame(language: str) -> TTSUpdateSettingsFrame:
    return TTSUpdateSettingsFrame(delta=SarvamTTSService.Settings(language=Language(language)))


def build(transport: BaseTransport, conv: Conversation, voice: VoiceRules,
          api_key: str) -> tuple[Pipeline, VoiceBridge]:
    stt = SarvamSTTService(api_key=api_key, mode=voice.stt_mode, keyterms=voice.keyterms,
                           settings=SarvamSTTService.Settings(model=voice.stt_model))
    tts = SarvamTTSService(api_key=api_key, settings=SarvamTTSService.Settings(
        model=voice.tts_model, voice=voice.tts_voice, language=Language(conv.state.language)))
    turns = UserTurnStrategies(stop=[TurnAnalyzerUserTurnStopStrategy(
        turn_analyzer=LocalSmartTurnAnalyzerV3(params=SmartTurnParams(stop_secs=voice.smart_turn_stop_secs)))])
    user = LLMUserAggregator(LLMContext(), params=LLMUserAggregatorParams(
        vad_analyzer=SileroVADAnalyzer(), user_turn_strategies=turns,
        empty_user_turn=None))  # a wordless turn is the bridge's to handle (it resumes what was cut)
    bridge = VoiceBridge(conv, voice, tts_language=tts_language_frame)
    pipeline = Pipeline([transport.input(), stt, TranscriptTap(bridge), user, bridge, tts, PlaybackTap(bridge),
                         transport.output()])
    return pipeline, bridge


async def run_bot(transport: BaseTransport, runner_args: RunnerArguments):
    cfg, rules = settings(), business_rules()
    if cfg.sarvam_api_key is None:
        raise SystemExit("SARVAM_API_KEY is not set in .env")
    key = cfg.sarvam_api_key.get_secret_value()
    retailer = getattr(runner_args.cli_args, "retailer", None) or "R022"
    llm = OpenAICompatibleClient(api_key=key, model=cfg.llm_model)
    conv = await asyncio.to_thread(Conversation.start, session_factory(), llm, LLMMeaningJudge(llm), rules,
                                   retailer_id=retailer, mode="voice")
    pipeline, bridge = build(transport, conv, rules.voice, key)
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


async def bot(runner_args: RunnerArguments):
    transport = await create_transport(runner_args, {
        "webrtc": lambda: TransportParams(audio_in_enabled=True, audio_out_enabled=True),
    })
    await run_bot(transport, runner_args)


if __name__ == "__main__":
    from pipecat.runner.run import main

    parser = argparse.ArgumentParser(description="Marico telecalling agent: voice call in the browser")
    parser.add_argument("--retailer", default="R022", help="retailer to call (default R022)")
    main(parser)
