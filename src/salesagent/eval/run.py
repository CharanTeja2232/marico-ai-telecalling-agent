"""Run simulated calls and check them against the database.

    python -m salesagent.eval.run --scenarios CS01,S2 --languages hi --runs 1 --out docs/eval/results/pilot.jsonl
    python -m salesagent.eval.run --languages hi,en --runs 3 --out docs/eval/results/hi-en.jsonl
    python -m salesagent.eval.run --languages te --runs 2 --out docs/eval/results/te.jsonl

Each run reseeds the separate `salesagent_eval` database (never the development one), so
every call sees the workbook's stock and no earlier call's orders, callbacks or flags.
Runs are sequential: Sarvam rate-limits (Phase 0 saw 429s), and one call at a time keeps
the business clock simple. Results go to a JSONL file, one line per run, with the full
transcript; `salesagent.eval.report` turns one or more of those files into the report.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
import traceback
from collections.abc import Callable
from pathlib import Path

from sqlalchemy import Engine, create_engine, select
from sqlalchemy.orm import sessionmaker

from salesagent.agent.confirmation import LLMMeaningJudge
from salesagent.agent.conversation import Conversation
from salesagent.agent.llm import LLMClient, MeteredClient, OpenAICompatibleClient
from salesagent.config import BusinessRules, business_rules, settings
from salesagent.db import models as m
from salesagent.db.ingest import read_workbook, reseed, to_rows
from salesagent.domain import sessions
from salesagent.domain.clock import IST
from salesagent.domain.errors import DomainError
from salesagent.eval import checks
from salesagent.eval.personas import BY_ID, SCENARIOS, Variant
from salesagent.eval.simulator import END, RetailerSimulator

# Every simulated call starts at the data's as-of date, 11:00 IST (inside calling hours),
# and its clock then advances with real time.
START = dt.datetime(2026, 11, 20, 11, 0, tzinfo=IST)


def _clock() -> Callable[[], dt.datetime]:
    t0 = time.monotonic()
    return lambda: START + dt.timedelta(seconds=time.monotonic() - t0)


def _usage(meter: MeteredClient) -> dict:
    return {"calls": meter.calls, "seconds": round(meter.seconds, 2), **meter.tokens}


def run_variant(variant: Variant, *, engine: Engine, rows: dict, rules: BusinessRules, agent_llm: LLMClient,
                sim_llm: LLMClient, run: int = 1) -> dict:
    """One simulated call on a freshly reseeded database. Never raises: errors are recorded."""
    reseed(engine, rows)
    factory = sessionmaker(engine, expire_on_commit=False)
    agent, judge, sim = MeteredClient(agent_llm), MeteredClient(agent_llm), MeteredClient(sim_llm)
    out = {"key": variant.key, "scenario": variant.scenario.id, "name": variant.scenario.name,
           "language": variant.language, "run": run, "retailer": variant.retailer, "error": None}
    transcript: list[dict] = []
    started = time.monotonic()
    try:
        with factory() as s:
            retailer = s.get(m.Retailer, variant.retailer)
            stock0 = {i.sku_id: i.available_units for i in s.scalars(
                select(m.DistributorInventory).where(m.DistributorInventory.distributor_id == retailer.distributor_id))}
            shop, city, distributor = retailer.name, retailer.city, retailer.distributor_id
        clock = _clock()
        conv = Conversation.start(factory, agent, LLMMeaningJudge(judge), rules, retailer_id=variant.retailer,
                                  mode="sim", clock=clock)
        simulator = RetailerSimulator(sim, variant, shop=shop, city=city)
        said = conv.opening()
        transcript += [{"who": "agent", "source": x.source, "text": x.text} for x in said]
        ended_by = None
        for _ in range(variant.scenario.max_turns):
            if conv.state.stage == "ENDED":
                ended_by = "agent"
                break
            line = simulator.reply(" ".join(x.text for x in said))
            if line == END:
                ended_by = "retailer"
                break
            transcript.append({"who": "retailer", "text": line})
            said = conv.handle(line)
            transcript += [{"who": "agent", "source": x.source, "text": x.text} for x in said]
        if ended_by is None:
            ended_by = "agent" if conv.state.stage == "ENDED" else "max_turns"
        if conv.state.stage != "ENDED":  # the retailer hung up, or we stopped: the line drops
            with factory.begin() as s:
                sessions.end_session(s, conv.session_id, "DROPPED", clock())
        rec = checks.collect(factory, conv.session_id, distributor, stock0, ended_by)
        hard = checks.hard_checks(rec)
        scen = checks.scenario_checks(rec, variant.expect)
        out.update(
            session_id=str(conv.session_id), outcome=rec.outcome, ended_by=ended_by,
            passed=all(c.ok for c in hard + scen),
            hard=[vars(c) for c in hard], checks=[vars(c) for c in scen],
            metrics=checks.metrics(rec, variant.expect),
            orders=[{"value": str(o["value"]), "items": {i["sku"]: i["qty"] for i in o["items"]}} for o in rec.orders],
            tools=[{"name": e["payload"]["name"], "args": e["payload"]["args"],
                    "result": {k: v for k, v in e["payload"]["result"].items() if k in ("ok", "error", "message")}}
                   for e in rec.of("tool")])
    except Exception as e:  # noqa: BLE001 - one broken run must not stop the suite
        out.update(passed=False, error=f"{type(e).__name__}: {e}", traceback=traceback.format_exc(limit=6))
    out.update(transcript=transcript, duration_s=round(time.monotonic() - started, 1),
               llm={"agent": _usage(agent), "judge": _usage(judge), "simulator": _usage(sim)})
    return out


def preflight(engine: Engine, rows: dict, rules: BusinessRules) -> dict:
    """No LLM: a do-not-call retailer must be refused before any call starts."""
    reseed(engine, rows)
    factory = sessionmaker(engine, expire_on_commit=False)
    results = []
    for rid in ("R001", "R025", "R082"):
        try:
            Conversation.start(factory, None, None, rules, retailer_id=rid, mode="sim", clock=_clock())  # type: ignore[arg-type]
            results.append({"name": f"{rid} (do-not-call) refused", "ok": False, "detail": "a session started"})
        except DomainError as e:
            results.append({"name": f"{rid} (do-not-call) refused", "ok": e.code == "NOT_CALLABLE",
                            "detail": e.code})
    return {"key": "preflight/dnc", "scenario": "preflight", "passed": all(r["ok"] for r in results),
            "hard": results}


def plan(scenario_ids: list[str] | None, languages: list[str]) -> list[Variant]:
    chosen = [BY_ID[i] for i in scenario_ids] if scenario_ids else SCENARIOS
    return [sc.variant(lang) for sc in chosen for lang in languages if lang in sc.languages]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenarios", help="comma-separated ids (default: all)")
    ap.add_argument("--languages", default="hi,en", help="comma-separated: hi,en,te (default hi,en)")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--out", type=Path, required=True, help="JSONL file; results are appended")
    args = ap.parse_args(argv)

    cfg = settings()
    if cfg.sarvam_api_key is None:
        print("SARVAM_API_KEY is not set in .env", file=sys.stderr)
        return 2
    variants = plan(args.scenarios.split(",") if args.scenarios else None, args.languages.split(","))
    if not variants:
        print("Nothing to run.", file=sys.stderr)
        return 2
    llm = OpenAICompatibleClient(api_key=cfg.sarvam_api_key.get_secret_value(), model=cfg.llm_model)
    engine = create_engine(cfg.eval_database_url, pool_pre_ping=True)
    rows = to_rows(read_workbook(cfg.resolved_workbook_path()))
    rules = business_rules()
    args.out.parent.mkdir(parents=True, exist_ok=True)

    with args.out.open("a") as f:
        pre = preflight(engine, rows, rules)
        f.write(json.dumps(pre, ensure_ascii=False, default=str) + "\n")
        print(f"preflight: {'ok' if pre['passed'] else 'FAILED'}")
        total = len(variants) * args.runs
        done = passed = 0
        for run in range(1, args.runs + 1):
            for v in variants:
                result = run_variant(v, engine=engine, rows=rows, rules=rules, agent_llm=llm, sim_llm=llm, run=run)
                f.write(json.dumps(result, ensure_ascii=False, default=str) + "\n")
                f.flush()
                done += 1
                passed += bool(result["passed"])
                failed = [c["name"] for c in result.get("hard", []) + result.get("checks", []) if not c["ok"]]
                calls = sum(u["calls"] for u in result["llm"].values())
                print(f"[{done}/{total}] {v.key} run {run}: {'PASS' if result['passed'] else 'FAIL'} "
                      f"({result['duration_s']}s, {calls} LLM calls) {result['error'] or ''} "
                      f"{'; '.join(failed)}", flush=True)
    print(f"\n{passed}/{total} passed. Results: {args.out}")
    engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main())
