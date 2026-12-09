"""Recorded calls through the voice path (offline, no credit): the 14 Phase 5 calls of the six
surprise scenarios (run 1 of every language variant, final full suite, real-LLM transcripts) are
replayed through text mode and through the voice pipeline with a fake STT and TTS, and must match.

The replayed LLM gives back the agent's recorded tool calls and words in order, so the content is
realistic: long Hindi, English and Telugu sentences, real read-backs, language switches,
out-of-stock substitutes. Each replay is first checked to reproduce the recorded outcome and order
(docs/eval/voice-live/replay-notes.md explains the two that drifted until the guard's removed text
was put back); then text and voice must match exactly.
"""

import json
from pathlib import Path

import pytest

from salesagent.agent.llm import LLMResponse, ToolCall
from salesagent.db.ingest import reseed
from tests.integration.test_voice_parity import run_text, run_voice, snapshot

pytestmark = pytest.mark.db

RUN = Path(__file__).resolve().parents[2] / "docs" / "eval" / "runs" / "2026-12-09-final-full" / "results.jsonl"


def recorded() -> dict[str, dict]:
    rows = [json.loads(x) for x in RUN.read_text().splitlines() if x.strip()]
    return {r["key"]: r for r in rows if r.get("session_id") and r["scenario"] in ("S1", "S2", "S3", "S4", "S5", "S6")
            and r["run"] == 1}


class ReplayLLM:
    """The agent's recorded tool calls and words, in order. A language-rewrite request gets its own
    text back, so it never consumes a recorded step."""

    def __init__(self, events: list[dict]):
        self.steps, removed = [], []
        for e in events:
            p = e["payload"]
            if e["type"] == "guard":
                # The recording keeps the text after the output guard cleaned it. Put back what the guard
                # removed, so it fires again and asks for the same correction round in the same turn;
                # without this, every later step lands one turn late (S1/en, S4/hi).
                removed += [x["text"] for x in p["removed"]]
            elif e["type"] == "tool" and p["result"].get("error") != "SKIPPED":
                self.steps.append(LLMResponse(tool_calls=[ToolCall(f"r{e['seq']}", p["name"], p["args"])]))
            elif e["type"] == "agent" and p["source"] == "llm":
                self.steps.append(LLMResponse(text=" ".join([p["text"], *removed]).strip()))
                removed = []

    def complete(self, messages, tools):
        if len(messages) == 1 and messages[0]["content"].startswith("Translate this reply"):
            return LLMResponse(text=messages[0]["content"].rsplit("Reply: ", 1)[1])
        return self.steps.pop(0) if self.steps else LLMResponse(text="")


CALLS = recorded()


def test_the_recording_covers_every_surprise_scenario_in_every_language_it_was_run_in():
    assert sorted(CALLS) == ["S1/en", "S1/hi", "S2/en", "S2/hi", "S3/en", "S3/hi", "S4/en", "S4/hi", "S5/en",
                             "S5/hi", "S6/en", "S6/hi", "S6/te"]


@pytest.mark.parametrize("key", sorted(CALLS))
def test_a_recorded_call_says_and_does_the_same_in_voice(key, factory, rules, test_engine, rows):
    r = CALLS[key]
    lines = [e["payload"]["text"] for e in r["events"] if e["type"] == "user"]
    text_spoken, text_conv = run_text(factory, rules, None, lines, retailer=r["retailer"],
                                      llm=ReplayLLM(r["events"]))
    text_db = snapshot(factory, text_conv)
    # The replay reproduces the recorded call: same outcome and order lines as Phase 5 measured.
    assert text_db["outcome"][1] == r["outcome"]
    assert [dict(o[2]) for o in text_db["orders"]] == [o["items"] for o in r["orders"]]
    reseed(test_engine, rows)
    voice_spoken, voice_conv, bridge = run_voice(factory, rules, None, lines, retailer=r["retailer"],
                                                 llm=ReplayLLM(r["events"]), gap=0.45)
    voice_db = snapshot(factory, voice_conv)
    assert voice_spoken == text_spoken
    assert voice_db == text_db
    assert bridge.dropped == [] and all(s.state == "played" for s in bridge._spoken)
