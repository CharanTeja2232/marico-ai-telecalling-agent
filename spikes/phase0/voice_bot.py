"""Phase 0 voice bot: browser ↔ WebRTC ↔ Saaras ↔ Sarvam LLM ↔ Bulbul, through Pipecat.

Run:
    .venv/bin/python spikes/phase0/voice_bot.py
then open http://localhost:7860 and press Connect. Talk to it as retailer
R022 (National Stores, Lucknow) in Hindi, English or Telugu.

What this exercises (build-plan Phase 0):
- Stage swap mid-call: the tool handler changes the system prompt and tool list
  on the shared LLMContext (VERIFY → ORDER → CONFIRM → CLOSE).
- Verbatim read-back: request_readback pushes a TTSSpeakFrame and returns with
  run_llm=False, so the LLM never rephrases it. ReadbackTracker decides from
  frames whether it was heard in full or interrupted.
- Session-level language policy, applied by TranscriptTap before the turn
  reaches the LLM.
- Fillers only when a tool call is slow, tagged so latency stays honest.
- Tool calls one at a time (run_in_parallel=False) under a session lock.

Outputs (spikes/phase0/out/): latency-<session>.jsonl, session-<session>.jsonl.
"""

from __future__ import annotations

import asyncio
import os
import re
import time

from loguru import logger
from pipecat.adapters.llm.schemas.function_schema import FunctionSchema
from pipecat.adapters.llm.schemas.tools_schema import ToolsSchema
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import (
    BotStoppedSpeakingFrame,
    EndWorkerFrame,
    Frame,
    FunctionCallResultProperties,
    InterruptionFrame,
    TranscriptionFrame,
    TTSSpeakFrame,
    TTSStoppedFrame,
    TTSTextFrame,
    TTSUpdateSettingsFrame,
)
from pipecat.observers.base_observer import BaseObserver, FramePushed
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.processors.frameworks.rtvi.frames import RTVISendTextFrame
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.services.llm_service import FunctionCallParams
from pipecat.services.sarvam.llm import SarvamLLMService
from pipecat.services.sarvam.stt import SarvamSTTService
from pipecat.services.sarvam.tts import SarvamTTSService
from pipecat.transcriptions.language import Language
from pipecat.transports.base_transport import BaseTransport, TransportParams
from pipecat.workers.runner import WorkerRunner

import common as c
from latency import LatencyProbe

SKU_CODE = re.compile(r",?\s*\bP0\d\d\b,?")
BRAND_KEYTERMS = ["Marico", "Parachute", "Saffola", "Saffola Gold", "Saffola Oats", "Livon", "Set Wet",
                  "Nihar", "Nihar Naturals"]
# Tools that speak for themselves or are instant; no filler for these.
NO_FILLER_TOOLS = {"request_readback", "end_call", "confirm_identity", "set_language"}


def tools_schema(stage: str) -> ToolsSchema:
    return ToolsSchema(standard_tools=[
        FunctionSchema(name=n, description=c.TOOL_DEFS[n]["description"],
                       properties=c.TOOL_DEFS[n]["parameters"]["properties"],
                       required=c.TOOL_DEFS[n]["parameters"]["required"])
        for n in c.tool_names_for_stage(stage)
    ])


def refresh_context(context: LLMContext, session: c.SpikeSession) -> None:
    """Apply the session's stage to the LLM: new system prompt, new tool list."""
    messages = list(context.messages)
    messages[0] = {"role": "system", "content": session.system_prompt()}
    context.set_messages(messages)
    context.set_tools(tools_schema(session.stage))


def normalise_language(lang) -> str | None:
    code = getattr(lang, "value", lang)
    if not code:
        return None
    return "en-IN" if str(code).startswith("en") else str(code)


class TranscriptTap(FrameProcessor):
    """Sits between STT and the user aggregator: records each retailer turn in the
    session and applies the language policy *before* the LLM sees the turn, so a
    language switch reaches TTS ahead of the reply."""

    def __init__(self, session: c.SpikeSession, lock: asyncio.Lock, context: LLMContext, events):
        super().__init__()
        self._session, self._lock, self._context, self._events = session, lock, context, events

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        # Typed text from the client page arrives as RTVISendTextFrame; treat it as a retailer
        # turn too, so confirmation and reconfirmation checks can be exercised without a mic.
        if isinstance(frame, (TranscriptionFrame, RTVISendTextFrame)):
            lang = normalise_language(getattr(frame, "language", None))
            async with self._lock:
                switched = self._session.add_user_turn(frame.text, lang)
                if switched:
                    refresh_context(self._context, self._session)
            self._events({"type": "user", "text": frame.text, "language": lang})
            if switched:
                self._events({"type": "language_switch", "to": switched, "by": "policy"})
                await self.push_frame(TTSUpdateSettingsFrame(delta=SarvamTTSService.Settings(language=Language(switched))))
        await self.push_frame(frame, direction)


class ReadbackTracker(BaseObserver):
    """Marks the read-back 'completed' only if its audio finished playing with no
    interruption: TTSStoppedFrame for the read-back context, then BotStoppedSpeaking."""

    def __init__(self, session: c.SpikeSession, events):
        super().__init__()
        self._s, self._events = session, events
        self._ctx: str | None = None
        self._tts_done = False

    async def on_push_frame(self, data: FramePushed):
        if not data.first_push:
            return
        f, rb = data.frame, self._s.readback
        if rb is None:
            self._ctx, self._tts_done = None, False
            return
        if isinstance(f, TTSTextFrame) and str(f.text_type) == "readback" and rb["status"] == "pending":
            rb["status"], self._ctx, self._tts_done = "speaking", f.context_id, False
        elif isinstance(f, TTSStoppedFrame) and f.context_id and f.context_id == self._ctx:
            self._tts_done = True
        elif isinstance(f, InterruptionFrame) and rb["status"] in ("pending", "speaking"):
            rb["status"] = "interrupted"
            self._events({"type": "readback", "status": "interrupted", "version": rb["version"]})
        elif isinstance(f, BotStoppedSpeakingFrame) and rb["status"] == "speaking" and self._tts_done:
            rb["status"], rb["done_at"] = "completed", time.time()
            self._events({"type": "readback", "status": "completed", "version": rb["version"]})


async def run_bot(transport: BaseTransport, runner_args: RunnerArguments):
    key = c.sarvam_key()
    retailer = c.load_retailer(c.RETAILER_ID)
    session = c.SpikeSession(retailer, c.START_LANGUAGE)
    lock = asyncio.Lock()
    tag = time.strftime("%Y%m%d-%H%M%S")
    log_path = c.OUT_DIR / f"session-{tag}.jsonl"
    events = lambda e: c.write_jsonl(log_path, [{"t": time.time(), **e}])
    events({"type": "start", "retailer": retailer.retailer_id, "language": session.language,
            "llm": c.LLM_MODEL, "stt": f"{c.STT_MODEL}/{c.STT_MODE}", "tts": f"{c.TTS_MODEL}/{c.TTS_VOICE}"})

    stt = SarvamSTTService(
        api_key=key,
        mode=c.STT_MODE,
        keyterms=BRAND_KEYTERMS if c.STT_MODEL == "saaras:v4" else None,
        settings=SarvamSTTService.Settings(model=c.STT_MODEL),
    )
    tts_settings = dict(model=c.TTS_MODEL, language=Language(session.language))
    if c.TTS_MODEL == "bulbul:v3":
        tts_settings["voice"] = c.TTS_VOICE
    tts = SarvamTTSService(api_key=key, settings=SarvamTTSService.Settings(**tts_settings))

    async def strip_sku_codes(text: str, text_type: str) -> str:
        # The prompt forbids saying SKU codes, but the LLM check caught one anyway ("P002").
        return SKU_CODE.sub("", text)

    tts.add_text_transformer(strip_sku_codes)
    llm_settings = dict(model=c.LLM_MODEL)
    if os.getenv("SPIKE_LLM_REASONING"):
        llm_settings["reasoning_effort"] = os.getenv("SPIKE_LLM_REASONING")
    llm = SarvamLLMService(api_key=key, settings=SarvamLLMService.Settings(**llm_settings), run_in_parallel=False)

    context = LLMContext(messages=[{"role": "system", "content": session.system_prompt()}],
                         tools=tools_schema(session.stage))
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context, user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer()))

    probe = LatencyProbe(c.OUT_DIR / f"latency-{tag}.jsonl", tag)
    tracker = ReadbackTracker(session, events)
    tap = TranscriptTap(session, lock, context, events)

    # ---- tools: Pipecat calls these; the logic lives in common.SpikeSession -------------

    async def handle_tool(params: FunctionCallParams):
        name, args = params.function_name, dict(params.arguments or {})
        async with lock:
            result, effects = session.run_tool(name, args)
            if effects.get("stage_changed") or effects.get("language_changed"):
                refresh_context(params.context, session)
            elif name == "set_cart_item":
                refresh_context(params.context, session)  # cart snapshot lives in the prompt
        events({"type": "tool", "name": name, "args": args, "result": result, "stage": session.stage})
        if effects.get("language_changed"):
            await params.llm.push_frame(TTSUpdateSettingsFrame(
                delta=SarvamTTSService.Settings(language=Language(effects["language_changed"]))))
        if effects.get("end_call"):
            # Goodbye template, then end: EndWorkerFrame travels behind the audio, so it plays first.
            await params.llm.push_frame(TTSSpeakFrame(effects["speak_verbatim"], text_type="closing"))
            await params.result_callback(result, properties=FunctionCallResultProperties(run_llm=False))
            await params.llm.push_frame(EndWorkerFrame(reason="end_call"))
            return
        if "speak_verbatim" in effects:
            await params.llm.push_frame(TTSSpeakFrame(effects["speak_verbatim"], text_type="readback"))
            await params.result_callback(result, properties=FunctionCallResultProperties(run_llm=False))
            return
        await params.result_callback(result)

    for name in c.TOOL_DEFS:
        llm.register_function(name, handle_tool)

    @llm.event_handler("on_function_calls_started")
    async def on_function_calls_started(service, function_calls):
        if c.FILLER_DELAY_MS < 0 or all(fc.function_name in NO_FILLER_TOOLS for fc in function_calls):
            return
        started = time.time()

        async def maybe_filler():
            await asyncio.sleep(c.FILLER_DELAY_MS / 1000)
            # Only if nothing has been said or generated since the tool call began, and never once
            # the call is closing (a filler fired into a shutting-down pipeline in the smoke test).
            if session.ended or session.stage == "CLOSE":
                return
            if probe.last_llm_text_at < started and probe.last_audio_at < started:
                await tts.queue_frame(TTSSpeakFrame(c.LANGUAGES[session.language]["filler"],
                                                    append_to_context=False, text_type="filler"))
                events({"type": "filler"})

        asyncio.create_task(maybe_filler())

    pipeline = Pipeline([
        transport.input(),
        stt,
        tap,
        user_aggregator,
        llm,
        tts,
        transport.output(),
        assistant_aggregator,
    ])
    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
        observers=[probe, tracker],
        idle_timeout_secs=runner_args.pipeline_idle_timeout_secs,
    )
    runner = WorkerRunner(handle_sigint=runner_args.handle_sigint)
    await runner.add_workers(worker)

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info(f"Client connected; retailer {retailer.retailer_id}, language {session.language}")
        # Deterministic opening: the AI disclosure must never depend on the LLM.
        opening = session.opening_line()
        events({"type": "agent", "text": opening, "source": "template"})
        await worker.queue_frames([TTSSpeakFrame(opening, text_type="opening")])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        probe.flush()
        events({"type": "end", "stage": session.stage, "cart": session.cart, "records": session.records})
        logger.info(f"Session log: {log_path}")
        await runner.cancel()

    await runner.run()


async def bot(runner_args: RunnerArguments):
    transport = await create_transport(runner_args, {
        "webrtc": lambda: TransportParams(audio_in_enabled=True, audio_out_enabled=True),
    })
    await run_bot(transport, runner_args)


if __name__ == "__main__":
    from pipecat.runner.run import main

    main()
