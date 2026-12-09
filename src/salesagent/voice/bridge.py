"""The voice bridge (ADR-018): Pipecat owns audio and turn-taking; the agent core owns the turn.

    transport.in → STT → TranscriptTap → user aggregator (VAD, turn stop) → VoiceBridge
                 → TTS → PlaybackTap → transport.out

Pipecat runs every processor on one asyncio event loop; frames move between processors through
queues, so audio keeps flowing while any one processor waits. The agent core (`Conversation`) is
synchronous and blocks on LLM and database calls. The bridge therefore runs it in a worker thread,
**one job at a time**, in the order the jobs arrived:

- a retailer turn → `Conversation.handle` (turns that queue up behind a running one are merged);
- a playback report → `Conversation.readback_played`;
- the hang-up → `Conversation.hang_up`.

One queue, one worker: the core never sees two turns at once, and a playback report is applied
before any turn that came after it.

The three processors:

- **TranscriptTap** (before the aggregator, which consumes transcripts) notes each final
  transcript's language and time, and drops a repeated final transcript.
- **VoiceBridge** receives each finished retailer turn, drops echo and duplicates, queues it, and
  speaks each returned `Say` with its own `TTSSpeakFrame` (`text_type` "<kind>#<n>").
- **PlaybackTap** (after TTS) sees what was synthesised and what the transport played. A `Say` is
  *played* when its synthesis finished and the bot then stopped speaking; it is *cut* when an
  interruption arrives first. The read-back counts as heard only when played (build-plan §5).
"""

from __future__ import annotations

import asyncio
import string
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

from loguru import logger
from pipecat.frames.frames import (
    AggregatedTextFrame,
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    CancelFrame,
    EndFrame,
    EndWorkerFrame,
    Frame,
    InterruptionFrame,
    LLMContextFrame,
    LLMContextUserTurnFrame,
    StartFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
    TTSSpeakFrame,
    TTSStoppedFrame,
    UserStartedSpeakingFrame,
    UserStoppedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from salesagent.agent import templates
from salesagent.agent.conversation import Conversation, Say
from salesagent.config import VoiceRules
from salesagent.voice.meter import CallMeter

DOWN, UP = FrameDirection.DOWNSTREAM, FrameDirection.UPSTREAM
_PUNCT = string.punctuation + "।॥…“”‘’«»—–"


def tokens(text: str) -> list[str]:
    return [w for w in (t.strip(_PUNCT).lower() for t in text.split()) if w]


def normalise(text: str) -> str:
    return " ".join(tokens(text))


def echo_overlap(heard: str, spoken: list[str]) -> float:
    """Share of the heard words that the bot was saying. The bot hearing itself (Phase 0 L2:
    "3 pack रख दूँ?" came back as a retailer turn and added 3 packs) scores near 1."""
    words = tokens(heard)
    if not words:
        return 0.0
    bot = {w for s in spoken for w in tokens(s)}
    return sum(w in bot for w in words) / len(words)


def language_code(language) -> str | None:
    value = getattr(language, "value", language)
    if not value:
        return None
    return "en-IN" if str(value).startswith("en") else str(value)  # as in Phase 0: en-US etc. are English


@dataclass
class Spoken:
    """One Say sent to TTS, and what happened to its audio."""
    n: int
    text: str
    kind: str  # opening | llm | template | readback (the closing is a template)
    reply: int
    readback: tuple[int, int] | None = None
    interruptible: bool = True
    resumed: bool = False
    pushed_at: float = 0.0
    ctx: str | None = None
    synthesised: bool = False
    first_audio_at: float | None = None
    audio_s: float = 0.0
    state: str = "queued"  # queued -> played | cut
    ended_at: float | None = None

    @property
    def text_type(self) -> str:
        return f"{self.kind}#{self.n}"


@dataclass
class _UserTurn:
    started_at: float
    during_speech: bool  # began while the bot was speaking (the only time echo is possible)
    window: list[str]  # what the bot was saying then
    speech_end: float | None = None
    texted: bool = False


@dataclass
class _Job:
    kind: str  # turn | call | stop
    text: str = ""
    language: str | None = None
    meta: dict = field(default_factory=dict)
    fn: Callable[[], object] | None = None
    done: asyncio.Future | None = None


class VoiceBridge(FrameProcessor):
    def __init__(self, conv: Conversation, rules: VoiceRules, *,
                 tts_language: Callable[[str], Frame] | None = None, clock: Callable[[], float] = time.time,
                 meter: CallMeter | None = None):
        super().__init__()
        self.conv, self.rules, self._tts_language_frame, self._clock = conv, rules, tts_language, clock
        self.meter = meter
        self._busy = False  # a turn is in the core right now
        self.stop_reason: str | None = None  # a spend limit ended the call
        self._jobs: deque[_Job] = deque()
        self._wake = asyncio.Event()
        self._worker: asyncio.Task | None = None
        self._spoken: list[Spoken] = []
        self._by_ctx: dict[str, Spoken] = {}
        self._reply = 0
        self._held: list[Say] = []
        self._held_meta: dict | None = None
        self._user_speaking = False
        self._bot_speaking = False
        self._bot_stopped_at = 0.0
        self._turn: _UserTurn | None = None
        self._last_vad_end: float | None = None
        self._transcripts: list[tuple[float, str, str | None]] = []
        self._last_accepted: tuple[float, str] | None = None
        self._replied_since_accept = True
        self._last_cut: tuple[float, list[Spoken]] | None = None
        self._tts_lang = conv.state.language
        self._ending = False
        self._ended = False
        self._closed = False
        self._timers: set[asyncio.Task] = set()
        self._latency: dict[int, dict] = {}  # reply number -> its turn's timings, until its first audio
        self.latency: list[dict] = []  # finished rows (also recorded as call events)
        self.dropped: list[dict] = []

    # ------------------------------------------------------------------ public

    def open(self) -> None:
        """Speak the opening (the AI disclosure, ADR-014). Uninterruptible: it is always heard."""
        self._enqueue(_Job("opening"))

    async def disconnect(self, timeout: float = 15.0) -> None:
        """The retailer hung up. Unanswered turns are dropped; a running turn finishes; then the
        call ends as DROPPED (or ORDER_PLACED if an order was committed), open requests logged."""
        if self._closed:
            return
        self._closed = True
        if self.meter:
            self.meter.stop()
        if self.conv.state.stage == "ENDED":  # said goodbye already; nothing to record
            return
        if self._worker is None or self._worker.done():
            await asyncio.to_thread(self.conv.hang_up)
            return
        self._jobs = deque(j for j in self._jobs if j.kind != "turn")
        done = asyncio.get_running_loop().create_future()
        self._enqueue(_Job("call", fn=self.conv.hang_up, done=done))
        try:
            await asyncio.wait_for(done, timeout)
        except TimeoutError:
            logger.error("hang_up did not finish in {}s", timeout)

    def note_transcript(self, text: str, language) -> None:
        self._transcripts.append((self._clock(), text, language_code(language)))

    def is_repeat(self, text: str) -> bool:
        """A final transcript identical to the previous one, moments later (TranscriptTap drops it,
        so the aggregator never sees "15 पीस 15 पीस")."""
        if not self._transcripts:
            return False
        at, last, _ = self._transcripts[-1]
        return normalise(text) == normalise(last) and self._clock() - at < self.rules.duplicate_window_s

    # ------------------------------------------------------------------ frames

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, StartFrame):
            await self.push_frame(frame, direction)
            if self._worker is None:
                self._worker = self.create_task(self._run_jobs(), "voice-bridge-jobs")
                if self.meter:
                    self.meter.start()
                    self._timer(self._watchdog(), "voice-limit-watchdog")
            return
        if isinstance(frame, (EndFrame, CancelFrame)):
            await self._shutdown()
            await self.push_frame(frame, direction)
            return
        if direction == DOWN:
            if isinstance(frame, UserStartedSpeakingFrame):
                self._on_user_started()
            elif isinstance(frame, VADUserStoppedSpeakingFrame):
                self._last_vad_end = frame.timestamp - frame.stop_secs  # when speech really ended (Phase 0 V12)
                if self._turn:
                    self._turn.speech_end = self._last_vad_end
            elif isinstance(frame, UserStoppedSpeakingFrame):
                await self._on_user_stopped()
            elif isinstance(frame, LLMContextUserTurnFrame):
                if not frame.speculation:
                    await self._on_turn_text(frame.text)
                return
            elif isinstance(frame, LLMContextFrame):
                return  # no LLM service downstream: the core runs the LLM (ADR-018)
        await self.push_frame(frame, direction)

    # ------------------------------------------------------------------ the retailer's turns

    def _on_user_started(self) -> None:
        now = self._clock()
        active = self._bot_speaking or now - self._bot_stopped_at < self.rules.echo_tail_s
        window = [s.text for s in self._spoken if s.state == "queued" or (s.ended_at and now - s.ended_at < 2.0)]
        self._turn = _UserTurn(started_at=now, during_speech=active, window=window if active else [])
        self._user_speaking = True

    async def _on_user_stopped(self) -> None:
        self._user_speaking = False
        if self._held:  # a reply that was ready while the retailer was talking: never talk over them
            says, meta, self._held, self._held_meta = self._held, self._held_meta, [], None
            await self._speak(says, meta)
        if self._turn is not None:
            self._timer(self._check_empty(self._turn), "voice-empty-turn")

    async def _check_empty(self, turn: _UserTurn) -> None:
        await asyncio.sleep(self.rules.empty_turn_wait_s)
        if not turn.texted:  # noise or a cough cut the bot off and said nothing
            await self._resume(turn, "empty")

    async def _on_turn_text(self, text: str) -> None:
        now = self._clock()
        turn = self._turn or _UserTurn(started_at=now, during_speech=False, window=[])
        turn.texted = True
        language, stt_at = self._turn_language()
        reason = None
        if self.stop_reason:
            reason = "limit_reached"  # the call is closing on a spend limit: start nothing new
        elif not text.strip():
            reason = "empty"
        elif turn.during_speech and echo_overlap(text, turn.window) >= self.rules.echo_min_overlap:
            reason = "echo"
        elif (self._last_accepted and not self._replied_since_accept and normalise(text) == self._last_accepted[1]
              and now - self._last_accepted[0] < self.rules.duplicate_window_s):
            reason = "duplicate"
        if reason:
            row = {"text": text, "reason": reason, "during_speech": turn.during_speech}
            self.dropped.append(row)
            self._enqueue(_Job("call", fn=lambda: self.conv.record("voice_dropped", row)))
            await self._resume(turn, reason)
            return
        self._last_accepted, self._replied_since_accept = (now, normalise(text)), False
        speech_end = turn.speech_end or self._last_vad_end or now
        self._enqueue(_Job("turn", text=text, language=language,
                           meta={"speech_end": speech_end, "stt_at": stt_at, "turn_at": now}))

    def _turn_language(self) -> tuple[str | None, float | None]:
        parts, self._transcripts = self._transcripts, []
        if not parts:
            return None, None
        longest = max(parts, key=lambda p: len(p[1]))
        return longest[2], max(p[0] for p in parts)

    async def _resume(self, turn: _UserTurn, reason: str) -> None:
        """What cut the bot off was not the retailer: say again what was cut, once."""
        if not self._last_cut or self._last_cut[0] < turn.started_at - 0.5:
            return
        _, cut = self._last_cut
        self._last_cut = None
        again = [s for s in cut if s.reply == self._reply and not s.resumed]
        for s in again:
            s.resumed = True
            await self._push(Spoken(n=len(self._spoken) + 1, text=s.text, kind=s.kind, reply=s.reply,
                                    readback=s.readback, resumed=True))
        if again:
            self._enqueue(_Job("call", fn=lambda: self.conv.record(
                "voice_resumed", {"reason": reason, "texts": [s.text for s in again]})))

    # ------------------------------------------------------------------ jobs (one at a time, in a thread)

    def _enqueue(self, job: _Job) -> None:
        self._jobs.append(job)
        self._wake.set()

    async def _run_jobs(self) -> None:
        while True:
            while not self._jobs:
                self._wake.clear()
                await self._wake.wait()
            job = self._jobs.popleft()
            if job.kind == "stop":
                return
            try:
                if job.kind == "turn":
                    while self._jobs and self._jobs[0].kind == "turn":  # they spoke again while we worked
                        nxt = self._jobs.popleft()
                        job = _Job("turn", text=f"{job.text} {nxt.text}", language=nxt.language or job.language,
                                   meta={**nxt.meta, "speech_end": nxt.meta["speech_end"], "merged": True})
                    await self._run_turn(job)
                elif job.kind == "opening":
                    says = await asyncio.to_thread(self.conv.opening)
                    await self._speak(says, None, kind="opening")
                else:
                    await asyncio.to_thread(job.fn)
            except Exception:  # noqa: BLE001 - one failed job must not stop the call
                logger.exception("voice bridge job {} failed", job.kind)
            finally:
                if job.done and not job.done.done():
                    job.done.set_result(None)

    async def _run_turn(self, job: _Job) -> None:
        if self._closed or self.stop_reason:  # hung up, or closing on a spend limit: start nothing new
            return
        self._busy = True
        try:
            await self._turn_in_core(job)
        finally:
            self._busy = False
        if self.meter and (reason := self.meter.over_limit()):
            await self._limit_stop(reason)
        await self._maybe_end()

    async def _turn_in_core(self, job: _Job) -> None:
        started = self._clock()
        try:
            says = await asyncio.to_thread(self.conv.handle, job.text, job.language)
        except Exception:  # noqa: BLE001 - never dead air (review P5)
            logger.exception("handle failed")
            says = [Say(templates.lang(self.conv.state.language)["fallback"], "template")]
        done = self._clock()
        meta = {**job.meta, "queue_s": started - job.meta["turn_at"], "agent_s": done - started,
                "core": dict(self.conv.timing), "text": job.text, "language": job.language}
        if self._closed:
            return
        if self._user_speaking:
            self._held, self._held_meta = self._held + says, meta
            return
        await self._speak(says, meta)

    # ------------------------------------------------------------------ speaking

    async def _speak(self, says: list[Say], meta: dict | None, kind: str | None = None) -> None:
        lang = self.conv.state.language
        if lang != self._tts_lang and self._tts_language_frame:
            await self.push_frame(self._tts_language_frame(lang))  # TTS follows the session language (§8)
            self._tts_lang = lang
        self._reply += 1
        ending = self.conv.state.stage == "ENDED"
        if meta is not None:
            self._latency[self._reply] = {**meta, "pushed_at": self._clock()}
        for say in says:
            k = kind or ("readback" if say.readback else say.source)
            await self._push(Spoken(n=len(self._spoken) + 1, text=say.text, kind=k, reply=self._reply,
                                    readback=say.readback, interruptible=k != "opening" and not ending))
        self._replied_since_accept = True
        if ending and not self._ending:
            self._ending = True  # the closing is uninterruptible; the pipeline ends once it has played
            self._timer(self._end_after_timeout(), "voice-end-timeout")
            await self._maybe_end()

    async def _push(self, sp: Spoken) -> None:
        sp.pushed_at = self._clock()
        self._spoken.append(sp)
        if self.meter:
            self.meter.tts(sp.text)
        frame = TTSSpeakFrame(sp.text, append_to_context=False, text_type=sp.text_type)
        if not sp.interruptible:
            frame.interruptible = False
        await self.push_frame(frame)

    async def _watchdog(self) -> None:
        while not self._ending:
            await asyncio.sleep(1.0)
            if reason := self.meter.over_limit():
                await self._limit_stop(reason)
                return

    async def _limit_stop(self, reason: str) -> None:
        """A spend limit (config/voice_budget.yaml) ends the call: the reply being spoken finishes, no
        new turn starts, and the call ends through hang_up (DROPPED; nothing is placed without the
        retailer's yes, and open requests are still logged)."""
        if self._ending or self.stop_reason:
            return
        self.stop_reason, self._ending = reason, True
        logger.warning("ending the call: {}", reason)
        self._enqueue(_Job("call", fn=lambda: self.conv.record("voice_limit_stop", {"reason": reason})))
        self._timer(self._end_after_timeout(), "voice-end-timeout")
        await self._maybe_end()

    async def _maybe_end(self) -> None:
        if self._ending and not self._ended and not self._busy and all(s.state != "queued" for s in self._spoken):
            self._ended = True
            await self.push_frame(EndWorkerFrame(reason="call ended"), UP)

    async def _end_after_timeout(self) -> None:
        await asyncio.sleep(self.rules.end_timeout_s)
        if not self._ended:
            logger.warning("closing playback never reported; ending the pipeline")
            self._ended = True
            await self.push_frame(EndWorkerFrame(reason="call ended (timeout)"), UP)

    def _timer(self, coro, name: str) -> None:
        task = self.create_task(coro, name)
        self._timers.add(task)
        task.add_done_callback(self._timers.discard)

    async def _shutdown(self) -> None:
        if self.meter:
            self.meter.stop()
        for task in list(self._timers):
            await self.cancel_task(task, timeout=0.5)
        if self._worker:
            self._enqueue(_Job("stop"))
            await self.cancel_task(self._worker, timeout=1.0)
            self._worker = None
        if self.conv.state.stage != "ENDED":  # the pipeline stopped without a goodbye or a disconnect
            await asyncio.to_thread(self.conv.hang_up)

    # ------------------------------------------------------------------ playback (from PlaybackTap)

    def on_tts_text(self, text_type: str, ctx: str) -> None:
        kind, _, n = text_type.rpartition("#")
        if kind and n.isdigit() and 0 < int(n) <= len(self._spoken):
            sp = self._spoken[int(n) - 1]
            sp.ctx = ctx
            self._by_ctx[ctx] = sp

    def on_tts_audio(self, frame: TTSAudioRawFrame) -> None:
        sp = self._by_ctx.get(frame.context_id or "")
        if sp is None:
            return
        now = self._clock()
        sp.audio_s += len(frame.audio) / (2 * frame.sample_rate * frame.num_channels)
        if sp.first_audio_at is None:
            sp.first_audio_at = now
            self._finish_latency(sp)

    def on_tts_stopped(self, ctx: str) -> None:
        sp = self._by_ctx.get(ctx)
        if sp:
            sp.synthesised = True

    def on_bot_started(self) -> None:
        self._bot_speaking = True

    async def on_bot_stopped(self) -> None:
        now = self._clock()
        self._bot_speaking, self._bot_stopped_at = False, now
        for sp in self._spoken:
            if sp.state == "queued" and sp.synthesised:  # synthesised, and the output has drained since
                sp.state, sp.ended_at = "played", now
                if sp.readback:
                    self._report_readback(sp, True)
        await self._maybe_end()

    async def on_interruption(self) -> None:
        now = self._clock()
        cut = [s for s in self._spoken if s.state == "queued" and s.interruptible]
        for sp in cut:
            sp.state, sp.ended_at = "cut", now
            if sp.readback:
                self._report_readback(sp, False, cut_after_audio_s=(
                    round(now - sp.first_audio_at - sp.audio_s, 2) if sp.first_audio_at else None))
            row = self._latency.pop(sp.reply, None)
            if row is not None:
                self._record_latency({**row, "cut_before_audio": True}, None)
        if cut:
            self._last_cut = (now, cut)
        await self._maybe_end()

    def _report_readback(self, sp: Spoken, completed: bool, **detail) -> None:
        key = sp.readback
        self._enqueue(_Job("call", fn=lambda: self.conv.readback_played(key, completed)))
        if not completed:
            self._enqueue(_Job("call", fn=lambda: self.conv.record(
                "voice_interrupted", {"readback": list(key), "resumed": sp.resumed, **detail})))

    # ------------------------------------------------------------------ latency (ADR-012)

    def _finish_latency(self, sp: Spoken) -> None:
        row = self._latency.pop(sp.reply, None)
        if row is None:
            return
        self._record_latency(row, sp)

    def _record_latency(self, row: dict, sp: Spoken | None) -> None:
        def ms(x):
            return None if x is None else round(x * 1000)
        end = row["speech_end"]
        core = row.get("core", {})
        out = {
            "text": row.get("text"), "language": row.get("language"), "merged": row.get("merged", False),
            "stt_ms": ms(row["stt_at"] - end) if row.get("stt_at") else None,  # speech end → final transcript
            "turn_ms": ms(row["turn_at"] - end),  # speech end → turn released by turn detection
            "queue_ms": ms(row["queue_s"]),
            "agent_ms": ms(row["agent_s"]),
            "llm_ms": core.get("llm_ms"), "llm_rounds": core.get("llm_rounds"),
            "rewrite_ms": core.get("rewrite_ms"), "tools_ms": core.get("tools_ms"),
            "tts_ms": ms(sp.first_audio_at - row["pushed_at"]) if sp else None,  # push → first audio out of TTS
            "meaningful_ms": ms(sp.first_audio_at - end) if sp else None,  # the headline (ADR-012)
            "cut_before_audio": row.get("cut_before_audio", False),
        }
        self.latency.append(out)
        self._enqueue(_Job("call", fn=lambda: self.conv.record("latency", out, latency_ms=out["meaningful_ms"])))


class TranscriptTap(FrameProcessor):
    """Between STT and the user aggregator: notes each final transcript's language and time for the
    bridge, and drops a final transcript that repeats the previous one moments later."""

    def __init__(self, bridge: VoiceBridge):
        super().__init__()
        self._bridge = bridge

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, TranscriptionFrame) and direction == DOWN:
            if self._bridge.is_repeat(frame.text):
                self._bridge.dropped.append({"text": frame.text, "reason": "repeated_transcript"})
                return
            self._bridge.note_transcript(frame.text, frame.language)
        await self.push_frame(frame, direction)


class PlaybackTap(FrameProcessor):
    """Between TTS and the output transport: reports synthesis, playback and interruptions."""

    def __init__(self, bridge: VoiceBridge):
        super().__init__()
        self._bridge = bridge

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        b = self._bridge
        if direction == DOWN and isinstance(frame, AggregatedTextFrame) and frame.context_id:
            b.on_tts_text(str(frame.text_type), frame.context_id)
        elif isinstance(frame, TTSAudioRawFrame):
            b.on_tts_audio(frame)
        elif isinstance(frame, TTSStoppedFrame) and frame.context_id:
            b.on_tts_stopped(frame.context_id)
        elif direction == UP and isinstance(frame, BotStartedSpeakingFrame):
            b.on_bot_started()
        elif direction == UP and isinstance(frame, BotStoppedSpeakingFrame):
            await b.on_bot_stopped()
        elif isinstance(frame, InterruptionFrame):
            await b.on_interruption()
        await self.push_frame(frame, direction)
