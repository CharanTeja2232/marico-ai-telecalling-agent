"""Voice latency per stage, from the `latency` events the bridge records for every answered turn.

    .venv/bin/python -m salesagent.voice.report                 # all voice calls in the dev database
    .venv/bin/python -m salesagent.voice.report --since 2026-12-10T09:00

The headline is end of the retailer's speech → first audio of a meaningful reply (ADR-012), split
into turns where a tool ran and turns without. The stages explain it: STT (speech end → final
transcript), turn detection (→ turn released), queue, agent (LLM rounds, tools, language rewrite),
TTS (reply sent → first audio). p50 and p95 use linear interpolation, as in Phase 0.
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys

from sqlalchemy import select

from salesagent.db import models as m
from salesagent.db.session import session_factory

STAGES = [("meaningful_ms", "Speech end → first meaningful audio"), ("stt_ms", "Speech end → final transcript"),
          ("turn_ms", "Speech end → turn released"), ("queue_ms", "Waiting for a previous turn"),
          ("agent_ms", "Agent (whole turn)"), ("llm_ms", "  LLM rounds"), ("tools_ms", "  Tools"),
          ("rewrite_ms", "  Language rewrite"), ("tts_ms", "TTS: reply sent → first audio")]


def pct(values: list[float], q: float) -> int | None:
    if not values:
        return None
    v = sorted(values)
    k = (len(v) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return round(v[lo] + (v[hi] - v[lo]) * (k - lo))


def used_tool(row: dict) -> bool:
    return bool(row.get("tools_ms")) or (row.get("llm_rounds") or 0) > 1


def summarise(rows: list[dict]) -> dict:
    """{group: {stage: {"n", "p50", "p95"}}} for groups all / tool / no_tool; turns cut before any
    audio have no meaningful time and are counted separately."""
    heard = [r for r in rows if not r.get("cut_before_audio")]
    groups = {"all": heard, "tool": [r for r in heard if used_tool(r)],
              "no_tool": [r for r in heard if not used_tool(r)]}
    out: dict = {"turns": len(rows), "cut_before_audio": len(rows) - len(heard),
                 "rewrites": sum(1 for r in heard if r.get("rewrite_ms"))}
    for name, group in groups.items():
        out[name] = {}
        for key, _ in STAGES:
            values = [r[key] for r in group if r.get(key) is not None]
            out[name][key] = {"n": len(values), "p50": pct(values, 0.5), "p95": pct(values, 0.95)}
    return out


def render(summary: dict) -> str:
    def cell(s):
        return "–" if s["p50"] is None else f"{s['p50']} / {s['p95']} (n={s['n']})"
    lines = [f"Turns: {summary['turns']} (cut before any audio: {summary['cut_before_audio']}; "
             f"with a language rewrite: {summary['rewrites']})", "",
             "| Stage (ms, p50 / p95) | All turns | Tool turns | No-tool turns |", "|---|---|---|---|"]
    for key, label in STAGES:
        lines.append(f"| {label} | {cell(summary['all'][key])} | {cell(summary['tool'][key])} | "
                     f"{cell(summary['no_tool'][key])} |")
    return "\n".join(lines)


def load(since: dt.datetime | None = None) -> list[dict]:
    with session_factory()() as s:
        q = (select(m.CallEvent.payload).join(m.CallSession, m.CallSession.session_id == m.CallEvent.session_id)
             .where(m.CallEvent.type == "latency", m.CallSession.mode == "voice"))
        if since:
            q = q.where(m.CallEvent.ts >= since)
        return list(s.scalars(q.order_by(m.CallEvent.event_id)))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--since", type=dt.datetime.fromisoformat, help="only events at or after this time")
    args = ap.parse_args(argv)
    print(render(summarise(load(args.since))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
