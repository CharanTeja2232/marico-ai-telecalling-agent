"""Test doubles for the voice bridge: a TTS and an output transport that 'play' silence in real
time, so barge-in, playback completion and echo can be tested without audio or Sarvam."""

from __future__ import annotations

import asyncio
import sys
import threading
import time
from types import SimpleNamespace

from loguru import logger
from pipecat.frames.frames import (
    AggregatedTextFrame,
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    InterruptionFrame,
    LLMContextUserTurnFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
    TTSSpeakFrame,
    TTSStartedFrame,
    TTSStoppedFrame,
    TTSUpdateSettingsFrame,
    UserStartedSpeakingFrame,
    UserStoppedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.tests.utils import SleepFrame, run_test

from salesagent.agent.conversation import Say
from salesagent.config import business_rules
from salesagent.voice.bridge import PlaybackTap, TranscriptTap, VoiceBridge

logger.remove()  # Pipecat logs every frame link at DEBUG; keep test output readable
logger.add(sys.stderr, level="WARNING")

UP, DOWN = FrameDirection.UPSTREAM, FrameDirection.DOWNSTREAM
RATE = 16000


class FakeTTS(FrameProcessor):
    """Turns each TTSSpeakFrame into text, started, audio (`audio_s` of silence), stopped."""

    def __init__(self, *, synth_s: float = 0.02, audio_s: float = 0.1):
        super().__init__()
        self.synth_s, self.audio_s = synth_s, audio_s
        self.received: list = []  # TTSSpeakFrame and TTSUpdateSettingsFrame, in arrival order

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if isinstance(frame, TTSUpdateSettingsFrame):
            self.received.append(frame)
            return
        if isinstance(frame, TTSSpeakFrame):
            self.received.append(frame)
            ctx = f"ctx{len(self.received)}"
            await asyncio.sleep(self.synth_s)
            await self.push_frame(AggregatedTextFrame(text=frame.text, text_type=frame.text_type, context_id=ctx))
            await self.push_frame(TTSStartedFrame(context_id=ctx))
            audio = TTSAudioRawFrame(b"\0\0" * int(RATE * self.audio_s), RATE, 1, context_id=ctx)
            audio.interruptible = frame.interruptible
            await self.push_frame(audio)
            await self.push_frame(TTSStoppedFrame(context_id=ctx))
            return
        await self.push_frame(frame, direction)


class FakeOutput(FrameProcessor):
    """Plays audio in real time: BotStartedSpeaking on the first audio, BotStoppedSpeaking once it
    has all played (plus a short tail, like the real transport). An interruption stops what is
    interruptible at once."""

    def __init__(self, tail: float = 0.03):
        super().__init__()
        self.tail = tail
        self._speaking, self._until, self._keep, self._watch = False, 0.0, 0.0, None

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if isinstance(frame, TTSAudioRawFrame):
            now = time.monotonic()
            if not self._speaking:
                self._speaking, self._until = True, now
                await self.push_frame(BotStartedSpeakingFrame(), UP)
            self._until = max(self._until, now) + len(frame.audio) / (2 * frame.sample_rate * frame.num_channels)
            if not frame.interruptible:
                self._keep = self._until
            if self._watch is None:
                self._watch = self.create_task(self._watcher())
        elif isinstance(frame, InterruptionFrame):
            self._until = max(time.monotonic(), self._keep)
        await self.push_frame(frame, direction)

    async def _watcher(self):
        while time.monotonic() < self._until + self.tail:
            await asyncio.sleep(0.005)
        self._speaking, self._watch = False, None
        await self.push_frame(BotStoppedSpeakingFrame(), UP)


class FakeConv:
    """Stands in for Conversation: scripted replies, records what the bridge asked of it."""

    def __init__(self, *replies, delay: float = 0.0, language: str = "hi-IN"):
        self.replies = list(replies)
        self.delay = delay
        self.state = SimpleNamespace(language=language, stage="ORDER")
        self.timing: dict = {}
        self.turns: list[tuple[str, str | None]] = []
        self.reports: list[tuple[tuple[int, int], bool]] = []
        self.events: list[tuple[str, dict]] = []
        self.hang_ups = 0
        self._active, self.max_active = 0, 0
        self._lock = threading.Lock()

    def opening(self):
        return [Say("नमस्ते! मैं एक AI असिस्टेंट बोल रहा हूँ।", "template")]

    def handle(self, text, language=None):
        with self._lock:
            self._active += 1
            self.max_active = max(self.max_active, self._active)
        try:
            time.sleep(self.delay)
            self.turns.append((text, language))
            self.timing = {"llm_ms": 5, "llm_rounds": 1, "tools_ms": 0, "rewrite_ms": 0, "total_ms": 6}
            step = self.replies.pop(0) if self.replies else [Say("जी।", "llm")]
            return step(self) if callable(step) else step
        finally:
            with self._lock:
                self._active -= 1

    def readback_played(self, key, completed):
        self.reports.append((tuple(key), completed))
        return True

    def record(self, kind, payload, latency_ms=None):
        self.events.append((kind, payload))

    def hang_up(self):
        self.hang_ups += 1
        self.state.stage = "ENDED"


def user_turn(text: str, *, speak_s: float = 0.05, language: str | None = "hi-IN", transcript: bool = True):
    """The frames Pipecat's STT and user aggregator produce for one retailer turn."""
    frames = [UserStartedSpeakingFrame(), InterruptionFrame(), SleepFrame(speak_s)]
    if transcript and text:
        frames.append(TranscriptionFrame(text, "u1", "", language=language))
    frames += [VADUserStoppedSpeakingFrame(stop_secs=0.2), UserStoppedSpeakingFrame()]
    if text or not transcript:
        frames.append(LLMContextUserTurnFrame(text=text, timestamp=""))
    return frames


def bridge_for(conv, *, audio_s=0.1, synth_s=0.02, tts_language=None):
    bridge = VoiceBridge(conv, business_rules().voice, tts_language=tts_language)
    tts = FakeTTS(audio_s=audio_s, synth_s=synth_s)
    pipeline = Pipeline([TranscriptTap(bridge), bridge, tts, PlaybackTap(bridge), FakeOutput()])
    return bridge, tts, pipeline


def drive(pipeline, frames, *, settle: float = 0.4):
    asyncio.run(run_test(pipeline, frames_to_send=[*frames, SleepFrame(settle)]))
