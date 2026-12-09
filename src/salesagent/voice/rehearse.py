"""Real-LLM text rehearsal of the live voice scripts (paid: LLM only, about ₹0.15 per script).

    .venv/bin/python -m salesagent.voice.rehearse              # all seven scripts
    .venv/bin/python -m salesagent.voice.rehearse S4-te        # one script (e.g. after a fix)

Each script runs through the real agent core in voice mode with the real LLM and judge, on a freshly
seeded evaluation database. After each turn the core gets the playback report the voice bridge would
send: every read-back heard in full, except where the script talks over it on purpose (A0's barge-in),
which is reported as cut. So the core sees exactly what it will see in the live call, minus speech.

Spend goes to the same ledger and gate as the live calls (the ₹40 cap includes this rehearsal), and
the scored results, with full events, go to docs/eval/voice-live/text-rehearsal.jsonl.
"""

from __future__ import annotations

import argparse
import json
import sys
import time

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from salesagent.agent.confirmation import LLMMeaningJudge
from salesagent.agent.conversation import Conversation
from salesagent.agent.llm import MeteredClient, OpenAICompatibleClient
from salesagent.config import business_rules, settings
from salesagent.db import models as m
from salesagent.db.ingest import read_workbook, reseed, to_rows
from salesagent.eval.run import _clock, cost_inr
from salesagent.voice.live_matrix import BY_CALL, MATRIX, LiveCall
from salesagent.voice.meter import ROOT, append_ledger, gate, limit, load_budget, load_prices, read_ledger, spent
from salesagent.voice.scorecard import render, score

OUT = ROOT / "docs" / "eval" / "voice-live" / "text-rehearsal.jsonl"
BARGE_IN = "while the read-back is still playing"


def rehearse(live: LiveCall, factory, llm: MeteredClient, rules, judge=None) -> dict:
    conv = Conversation.start(factory, llm, judge or LLMMeaningJudge(llm), rules, retailer_id=live.retailer,
                              mode="voice", clock=_clock())
    with factory() as s:
        stock0 = {i.sku_id: i.available_units for i in s.scalars(select(m.DistributorInventory).where(
            m.DistributorInventory.distributor_id == conv.distributor_id))}
    conv.record("voice_start", {"label": live.id, "stock0": stock0, "rehearsal": "text"})
    conv.opening()
    for i, (line, lang) in enumerate(live.lines):
        if conv.state.stage == "ENDED":
            break
        for say in conv.handle(line, lang):
            if say.readback:  # what the bridge reports once the audio has played (or been talked over)
                cut = BARGE_IN in live.cue.get(i + 1, "")
                conv.readback_played(say.readback, completed=not cut)
    if conv.state.stage == "CONFIRM" and live.confirm_line:  # read back after the last line: confirm once
        line, lang = live.confirm_line
        for say in conv.handle(line, lang):
            if say.readback:
                conv.readback_played(say.readback, completed=True)
    if conv.state.stage != "ENDED":
        conv.hang_up()  # the tester hangs up after the last line
    return score(factory, live, conv.session_id)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("calls", nargs="*", help=f"any of {', '.join(BY_CALL)} (default: all)")
    ap.add_argument("--max-inr", type=float, default=1.6,
                    help="stop before all text rehearsals together (ledger) pass this (₹, with tax)")
    args = ap.parse_args(argv)
    unknown = [c for c in args.calls if c not in BY_CALL]
    if unknown:
        ap.error(f"unknown calls {unknown}")
    cfg, rules, prices, budget = settings(), business_rules(), load_prices(), load_budget()
    if cfg.sarvam_api_key is None:
        print("SARVAM_API_KEY is not set in .env", file=sys.stderr)
        return 2
    engine = create_engine(cfg.eval_database_url, pool_pre_ping=True)
    rows = to_rows(read_workbook(cfg.resolved_workbook_path()))
    factory = sessionmaker(engine, expire_on_commit=False)
    client = OpenAICompatibleClient(api_key=cfg.sarvam_api_key.get_secret_value(), model=cfg.llm_model)
    per_script = round(budget.llm_worst_case_inr * budget.tax_multiplier, 2)
    for live in [BY_CALL[c] for c in args.calls] or MATRIX:
        ledger = read_ledger(budget.ledger)
        used = spent(ledger, budget)["used_inr"]
        total = sum(r["cost"]["total_inr"] for r in ledger if r.get("type") == "text_rehearsal")
        if used + per_script > limit(budget, demo=False) or total + per_script > args.max_inr:
            print(f"Stopping before {live.id}: spent ₹{used:.2f} of ₹{limit(budget, False):.0f}; "
                  f"rehearsal ₹{total:.2f} "
                  f"of ₹{args.max_inr:.2f}; one script costs at most ₹{per_script:.2f}.")
            break
        reseed(engine, rows)
        llm = MeteredClient(client)
        started = time.monotonic()
        card = rehearse(live, factory, llm, rules)
        usage = {"calls": llm.calls, **llm.tokens}
        cost = round(cost_inr(usage, prices.llm) * budget.tax_multiplier, 3)
        append_ledger(budget.ledger, {"type": "text_rehearsal", "label": live.id, "session_id": card["session_id"],
                                      "llm": usage, "cost": {"llm_inr": cost, "tax_multiplier": budget.tax_multiplier,
                                                             "total_inr": cost}})
        row = {**card, "llm": usage, "cost_inr": cost, "seconds": round(time.monotonic() - started, 1)}
        with OUT.open("a") as f:
            f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        print(render(card))
        print(f"LLM: {usage['calls']} requests, ₹{cost:.3f} with tax\n")
    total = sum(r["cost"]["total_inr"] for r in read_ledger(budget.ledger) if r.get("type") == "text_rehearsal")
    print(f"Text rehearsal spend so far ₹{total:.2f}. {gate(prices, budget)[1]}")
    engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main())
