"""Score one live voice call from the database, with no LLM: business correctness, interruptions,
language and speech-to-text accuracy, latency and cost, all from the same call.

    .venv/bin/python -m salesagent.voice.scorecard S2-en              # the latest call with that label
    .venv/bin/python -m salesagent.voice.scorecard S2-en --session <uuid>

Business correctness is the Phase 5 evaluator, unchanged: hard invariants H1–H12 and the scenario's
checks. Its advisory LLM audits are skipped to save credit. Speech-to-text accuracy compares each
transcript with the scripted line the tester read: a word error rate, and whether every number in the
line was heard. The rows go to docs/eval/voice-live/results.jsonl.
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path

from sqlalchemy import select

from salesagent.agent.numbers import numbers_in
from salesagent.config import business_rules
from salesagent.db import models as m
from salesagent.db.session import session_factory
from salesagent.eval import checks
from salesagent.voice.bridge import tokens
from salesagent.voice.live_matrix import BY_CALL, LiveCall
from salesagent.voice.meter import ROOT
from salesagent.voice.report import summarise

RESULTS = ROOT / "docs" / "eval" / "voice-live" / "results.jsonl"


def wer(reference: str, heard: str) -> float:
    """Word error rate: word-level edit distance over the number of reference words."""
    ref, hyp = tokens(reference), tokens(heard)
    if not ref:
        return 0.0 if not hyp else 1.0
    prev = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        cur = [i] + [0] * len(hyp)
        for j, h in enumerate(hyp, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (r != h))
        prev = cur
    return round(prev[-1] / len(ref), 2)


def align(script: list[tuple[str, str]], heard: list[str], max_wer: float = 0.6) -> dict[int, int]:
    """Script line -> heard turn, in order, by content: each turn is matched to the first remaining script
    line it resembles (WER <= max_wer). Turns the tester improvised (an answer to an unexpected question)
    match nothing and are reported as unscripted, so they can't skew the speech-to-text numbers."""
    out, j = {}, 0
    for k, text in enumerate(heard):
        for i in range(j, len(script)):
            if wer(script[i][0], text) <= max_wer:
                out[i], j = k, i + 1
                break
    return out


def latest_session(factory, call: LiveCall) -> uuid.UUID | None:
    with factory() as s:
        q = (select(m.CallEvent.session_id).join(m.CallSession, m.CallSession.session_id == m.CallEvent.session_id)
             .where(m.CallEvent.type == "voice_start", m.CallSession.mode == "voice",
                    m.CallSession.retailer_id == call.retailer).order_by(m.CallEvent.event_id.desc()))
        for sid in s.scalars(q):
            label = s.scalar(select(m.CallEvent.payload).where(m.CallEvent.session_id == sid,
                                                               m.CallEvent.type == "voice_start"))["label"]
            if label == call.id:
                return sid
    return None


def score(factory, call: LiveCall, session_id: uuid.UUID) -> dict:
    with factory() as s:
        retailer = s.get(m.Retailer, call.retailer)
        start = s.scalar(select(m.CallEvent.payload).where(m.CallEvent.session_id == session_id,
                                                           m.CallEvent.type == "voice_start"))
    stock0 = (start or {}).get("stock0", {})
    rec = checks.collect(factory, session_id, retailer.distributor_id, stock0, ended_by="agent")
    events_of = rec.of
    rec.ended_by = "retailer" if events_of("hang_up") else "agent"
    code = {"hi": "hi-IN", "en": "en-IN", "te": "te-IN"}[call.language]
    hard = checks.hard_checks(rec)
    scen = checks.scenario_checks(rec, call.expect, language=code, switches=call.switches,
                                  switch_turns=business_rules().conversation.language_switch_turns)

    # ------------------------------------------------------------------ speech to text, language
    heard = [e["payload"] for e in events_of("user")]
    script = list(call.lines) + ([call.confirm_line] if call.confirm_line else [])
    match = align(script, [h["text"] for h in heard])
    stt, unscripted = [], [h["text"] for k, h in enumerate(heard) if k not in match.values()]
    for i, (line, lang) in enumerate(script):
        if i == len(call.lines) and i not in match:
            continue  # the optional confirmation was not needed
        got = heard[match[i]] if i in match else None
        stt.append({"line": line, "expected_language": lang, "heard": got and got["text"],
                    "stt_language": got and got.get("language"), "wer": wer(line, got["text"]) if got else None,
                    "numbers_ok": got is not None and set(numbers_in(line)) <= set(numbers_in(got["text"])),
                    "optional": i == len(call.lines)})
    matched = [x for x in stt if x["heard"] is not None]
    language = {
        "stt_language_right": sum(x["stt_language"] == x["expected_language"] for x in matched),
        "turns": len(matched), "unscripted_turns": unscripted,
        "agent_language_mismatches": checks.language_mismatches(rec),
        "session_language_end": rec.state.get("language"),
        "switches": [e["payload"] for e in events_of("language")],
    }

    # ------------------------------------------------------------------ interruptions
    readbacks = [e["payload"] for e in events_of("readback")]
    confirms = [e["payload"]["result"] for e in events_of("tool") if e["payload"]["name"] == "confirm_order"]
    interruptions = {
        "readbacks_requested": len(rec.tools("request_readback", ok=True)) + sum(
            1 for r in confirms if r.get("error") == "READBACK_REQUIRED"),
        "readback_reports": readbacks,
        "cut": [e["payload"] for e in events_of("voice_interrupted")],
        "resumed": [e["payload"] for e in events_of("voice_resumed")],
        "dropped": [e["payload"] for e in events_of("voice_dropped")],
        "confirm_refused_readback_required": sum(1 for r in confirms if r.get("error") == "READBACK_REQUIRED"),
        "limit_stop": [e["payload"] for e in events_of("voice_limit_stop")],
    }
    voice_checks = []
    if call.voice.get("readback_interrupted"):
        cut = any(r.get("status") == "interrupted" for r in readbacks)
        voice_checks.append(checks.Check("V the barge-in cut the read-back", cut, f"reports {readbacks}"))
    placed = [e["seq"] for e in events_of("tool") if e["payload"]["name"] == "confirm_order"
              and e["payload"]["result"].get("ok")]
    if placed:
        before = [e["payload"].get("status") for e in events_of("readback") if e["seq"] < placed[0]]
        voice_checks.append(checks.Check("V the order was confirmed on a read-back heard in full, not a cut one",
                                         bool(before) and before[-1] == "completed", f"reports before it {before}"))

    latency_rows = [e["payload"] for e in events_of("latency")]
    cost = next((e["payload"] for e in events_of("voice_cost")), None)
    all_checks = hard + scen + voice_checks
    return {
        "call": call.id, "session_id": str(session_id), "outcome": rec.outcome, "ended_by": rec.ended_by,
        "passed": all(c.ok for c in all_checks),
        "hard": [vars(c) for c in hard], "scenario": [vars(c) for c in scen], "voice": [vars(c) for c in voice_checks],
        "orders": [{"value": str(o["value"]), "items": {i["sku"]: i["qty"] for i in o["items"]},
                    "confirmation_text": o["confirmation_text"]} for o in rec.orders],
        "stt": stt, "language": language, "interruptions": interruptions,
        "latency": {"rows": latency_rows, "summary": summarise(latency_rows)},
        "cost": cost and cost.get("cost"), "transcript": [
            {"who": "agent" if e["type"] == "agent" else "retailer", "text": e["payload"]["text"],
             **({"source": e["payload"]["source"]} if e["type"] == "agent" else {})}
            for e in rec.events if e["type"] in ("agent", "user")],
    }


def render(r: dict) -> str:
    def marks(rows):
        return "\n".join(f"- {'✓' if c['ok'] else '✗'} {c['name']}{': ' + c['detail'] if c['detail'] else ''}"
                         for c in rows)
    lat = r["latency"]["summary"]["all"]["meaningful_ms"]
    lines = [f"## {r['call']}: {'PASS' if r['passed'] else 'FAIL'} ({r['outcome']}, ended by {r['ended_by']})",
             f"Session `{r['session_id']}`; cost {r['cost']}", "", "**Business correctness**",
             marks(r["hard"]), marks(r["scenario"]), marks(r["voice"]), "", "**Speech to text**"]
    for x in r["stt"]:
        lines.append(f"- '{x['line']}' → '{x['heard']}' ({x['stt_language']}, expected {x['expected_language']}; "
                     f"WER {x['wer']}; numbers {'ok' if x['numbers_ok'] else 'WRONG'})")
    lg, it = r["language"], r["interruptions"]
    off = len(lg["agent_language_mismatches"])
    lines += ["", f"**Language:** STT language right on {lg['stt_language_right']}/{lg['turns']} turns; session "
                  f"ended in {lg['session_language_end']}; agent off-language replies {off}",
              f"**Interruptions:** read-backs {it['readbacks_requested']}, reports {it['readback_reports']}, "
              f"cut {len(it['cut'])}, resumed {len(it['resumed'])}, dropped {[d['reason'] for d in it['dropped']]}",
              f"**Latency:** speech end → first meaningful audio p50 {lat['p50']} ms, p95 {lat['p95']} ms "
              f"(n={lat['n']})"]
    return "\n".join(lines)


def save(row: dict, path: Path = RESULTS) -> None:
    rows = [json.loads(x) for x in path.read_text().splitlines() if x.strip()] if path.exists() else []
    rows = [x for x in rows if x["session_id"] != row["session_id"]] + [row]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(x, ensure_ascii=False, default=str) + "\n" for x in rows))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("call", choices=sorted(BY_CALL))
    ap.add_argument("--session", type=uuid.UUID)
    args = ap.parse_args(argv)
    factory, call = session_factory(), BY_CALL[args.call]
    sid = args.session or latest_session(factory, call)
    if sid is None:
        print(f"No voice call labelled {call.id} found.", file=sys.stderr)
        return 2
    row = score(factory, call, sid)
    save(row)
    print(render(row))
    return 0


if __name__ == "__main__":
    sys.exit(main())
