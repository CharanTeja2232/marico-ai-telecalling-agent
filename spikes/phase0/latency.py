"""Latency probe for the Phase 0 voice bot, plus a summary command.

`LatencyProbe` is a Pipecat observer: it sees every frame push without being in
the pipeline, so it can't change behaviour. For each retailer turn it records,
relative to the real end of speech (VAD stop time minus VAD stop_secs):

- meaningful_ms: first audio of real content (LLM answer or read-back)
- filler_ms:     first audio of a filler phrase, if one played
- stt_final_ms, turn_end_ms, llm_first_text_ms, tools (name + duration),
  service TTFB metrics reported by Pipecat

Audio is classified through the TTS context: TTSSpeakFrame(text_type="filler")
gives that context's TTSTextFrames text_type "filler", and TTSAudioRawFrames
carry the same context_id (plan ADR-012).

Usage (summary of all recorded sessions):
    .venv/bin/python spikes/phase0/latency.py [files...]
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    FunctionCallInProgressFrame,
    FunctionCallResultFrame,
    LLMTextFrame,
    MetricsFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
    TTSTextFrame,
    UserStoppedSpeakingFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.metrics.metrics import TTFBMetricsData
from pipecat.observers.base_observer import BaseObserver, FramePushed
from pipecat.processors.frame_processor import FrameDirection

import common as c


class LatencyProbe(BaseObserver):
    def __init__(self, out_path: Path, session_tag: str):
        super().__init__()
        self._out = out_path
        self._tag = session_tag
        self._turn_no = 0
        self._last_vad_stop: tuple[float, float] | None = None  # (timestamp, stop_secs)
        self._transcripts: list[tuple[float, str, str | None]] = []
        self._turn: dict | None = None
        self._ctx_type: dict[str, str] = {}
        self._ctx_text: dict[str, str] = {}
        # Read by the bot's filler logic: has the bot produced anything since a tool call started?
        self.last_llm_text_at = 0.0
        self.last_audio_at = 0.0

    async def on_push_frame(self, data: FramePushed):
        if not data.first_push:
            return
        f, now = data.frame, time.time()
        # Some frames are broadcast as two copies (upstream and downstream); count each event once.
        # Phase 0 live test: without this, every turn was recorded twice and every tool call twice.
        if data.direction != FrameDirection.DOWNSTREAM and isinstance(
                f, (UserStoppedSpeakingFrame, FunctionCallInProgressFrame, FunctionCallResultFrame,
                    BotStartedSpeakingFrame, VADUserStartedSpeakingFrame, VADUserStoppedSpeakingFrame)):
            return

        if isinstance(f, VADUserStoppedSpeakingFrame):
            self._last_vad_stop = (f.timestamp, f.stop_secs)
        elif isinstance(f, VADUserStartedSpeakingFrame):
            # Retailer talks again: close the previous turn if the bot already answered it.
            if self._turn and self._turn.get("audio"):
                self._finish()
        elif isinstance(f, TranscriptionFrame):
            lang = getattr(f.language, "value", f.language)
            self._transcripts.append((now, f.text, lang))
        elif isinstance(f, UserStoppedSpeakingFrame):
            self._open_turn(now)
        elif isinstance(f, LLMTextFrame):
            self.last_llm_text_at = now
            if self._turn is not None:
                self._turn.setdefault("llm_first_text", now)
        elif isinstance(f, FunctionCallInProgressFrame) and self._turn is not None:
            self._turn["tools"].append({"name": f.function_name, "id": f.tool_call_id, "start": now})
        elif isinstance(f, FunctionCallResultFrame) and self._turn is not None:
            for t in self._turn["tools"]:
                if t["id"] == f.tool_call_id and "end" not in t:
                    t["end"] = now
        elif isinstance(f, TTSTextFrame):
            if f.context_id:
                self._ctx_type.setdefault(f.context_id, str(f.text_type))
                self._ctx_text[f.context_id] = (self._ctx_text.get(f.context_id, "") + " " + f.text).strip()
        elif isinstance(f, TTSAudioRawFrame):
            self.last_audio_at = now
            if self._turn is not None:
                self._turn["audio"].setdefault(f.context_id or "?", now)
        elif isinstance(f, BotStartedSpeakingFrame) and self._turn is not None:
            self._turn.setdefault("bot_started", now)
        elif isinstance(f, MetricsFrame) and self._turn is not None:
            for d in f.data:
                if isinstance(d, TTFBMetricsData) and d.value:
                    self._turn["ttfb"].append({"processor": d.processor, "secs": round(d.value, 3)})

    def _open_turn(self, now: float) -> None:
        if self._turn is not None:
            self._finish()
        if self._last_vad_stop:
            ts, stop_secs = self._last_vad_stop
            speech_end = ts - stop_secs
        else:
            speech_end, stop_secs = now, 0.0
        self._turn = {"speech_end": speech_end, "vad_stop_secs": stop_secs, "turn_end": now,
                      "tools": [], "audio": {}, "ttfb": []}

    def _finish(self) -> None:
        t = self._turn
        self._turn = None
        if t is None:
            return
        self._turn_no += 1
        base = t["speech_end"]
        ms = lambda x: round((x - base) * 1000) if x else None
        texts = [x for x in self._transcripts if x[0] >= base - 2.0]
        self._transcripts = []
        contexts = []
        for ctx, first in sorted(t["audio"].items(), key=lambda kv: kv[1]):
            kind = "filler" if self._ctx_type.get(ctx) == "filler" else "meaningful"
            contexts.append({"context_id": ctx, "kind": kind, "text_type": self._ctx_type.get(ctx),
                             "first_audio_ms": ms(first), "text": self._ctx_text.get(ctx, "")[:120]})
        first_of = lambda kind: next((x["first_audio_ms"] for x in contexts if x["kind"] == kind), None)
        row = {
            "session": self._tag, "turn": self._turn_no,
            "user_text": " ".join(x[1] for x in texts), "user_language": texts[-1][2] if texts else None,
            "had_tool": bool(t["tools"]),
            "tools": [{"name": x["name"], "ms": round((x["end"] - x["start"]) * 1000) if "end" in x else None}
                      for x in t["tools"]],
            "vad_stop_ms": round(t["vad_stop_secs"] * 1000),
            "stt_final_ms": ms(max(x[0] for x in texts)) if texts else None,
            "turn_end_ms": ms(t["turn_end"]),
            "llm_first_text_ms": ms(t.get("llm_first_text")),
            "meaningful_ms": first_of("meaningful"),
            "filler_ms": first_of("filler"),
            "bot_started_ms": ms(t.get("bot_started")),
            "ttfb": t["ttfb"],
            "contexts": contexts,
        }
        c.write_jsonl(self._out, [row])

    def flush(self) -> None:
        if self._turn and self._turn.get("audio"):
            self._finish()


# --------------------------------------------------------------------------- summary


def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    v = sorted(values)
    k = (len(v) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return round(v[lo] + (v[hi] - v[lo]) * (k - lo))


def summarize(paths: list[Path]) -> dict:
    rows = [json.loads(line) for p in paths for line in p.read_text().splitlines() if line.strip()]
    groups = {"no_tool": [r for r in rows if not r["had_tool"]], "with_tool": [r for r in rows if r["had_tool"]]}
    out = {"turns": len(rows), "sessions": len({r["session"] for r in rows})}
    for name, rs in groups.items():
        g = {"turns": len(rs)}
        for key in ("meaningful_ms", "filler_ms", "stt_final_ms", "turn_end_ms", "llm_first_text_ms", "bot_started_ms"):
            vals = [r[key] for r in rs if r.get(key) is not None]
            g[key] = {"n": len(vals), "p50": _pct(vals, 0.5), "p95": _pct(vals, 0.95)}
        tool_ms = [t["ms"] for r in rs for t in r["tools"] if t["ms"] is not None]
        g["tool_ms"] = {"n": len(tool_ms), "p50": _pct(tool_ms, 0.5), "p95": _pct(tool_ms, 0.95)}
        out[name] = g
    return out


if __name__ == "__main__":
    files = [Path(p) for p in sys.argv[1:]] or sorted(c.OUT_DIR.glob("latency-*.jsonl"))
    if not files:
        raise SystemExit(f"No latency files in {c.OUT_DIR}. Run voice_bot.py and talk to it first.")
    print(json.dumps(summarize(files), indent=2))
