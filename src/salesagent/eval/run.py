"""Run simulated calls and check them against the database.

    python -m salesagent.eval.run --name 2026-12-09-baseline --languages hi,en,te --runs 3 --budget-inr 67
    python -m salesagent.eval.run --name smoke --scenarios CS01,S2 --languages hi --runs 1

Each suite writes a new folder `docs/eval/runs/<name>/` and refuses to reuse one, so earlier
results are never overwritten:

    manifest.json   git commit, model, prompt version, file hashes, business rules, pricing,
                    token usage and estimated cost per component (agent, judge, audit, simulator)
    results.jsonl   one line per call: checks, metrics, transcript, tool calls, usage
    report.md       generated summary (salesagent.eval.report)

The manifest and results are made read-only when the suite ends. Triage goes in a separate
`triage.yaml` next to them.

Every call reseeds the separate `salesagent_eval` database (never the development one), so it
sees the workbook's stock and no earlier call's orders, callbacks or flags. Calls run one at a
time: Sarvam rate-limits (Phase 0 saw 429s), and it keeps the business clock simple. Before each
call the runner checks the budget against the most expensive published price and stops early
rather than exceed it.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import importlib.metadata
import json
import os
import subprocess
import sys
import time
import traceback
from collections.abc import Callable
from pathlib import Path

import yaml
from sqlalchemy import Engine, create_engine, select
from sqlalchemy.orm import sessionmaker

from salesagent.agent import prompts
from salesagent.agent.confirmation import LLMMeaningJudge
from salesagent.agent.conversation import Conversation
from salesagent.agent.llm import LLMClient, MeteredClient, OpenAICompatibleClient
from salesagent.config import ROOT, BusinessRules, business_rules, settings
from salesagent.db import models as m
from salesagent.db.ingest import read_workbook, reseed, to_rows
from salesagent.domain import sessions
from salesagent.domain.clock import IST
from salesagent.domain.errors import DomainError
from salesagent.eval import checks, simulator
from salesagent.eval.personas import BY_ID, LANGUAGE_CODES, SCENARIOS, Variant
from salesagent.eval.simulator import END, RetailerSimulator

# Every simulated call starts at the data's as-of date, 11:00 IST (inside calling hours),
# and its clock then advances with real time.
START = dt.datetime(2026, 11, 20, 11, 0, tzinfo=IST)
RUNS_DIR = ROOT / "docs" / "eval" / "runs"
PRICING_PATH = ROOT / "config" / "eval_pricing.yaml"
COMPONENTS = ("agent", "judge", "audit", "simulator")
EVALUATOR_VERSION = "v2"  # v1: baseline; v2: deterministic H10, H12, D3 pitching, brief-aware out-of-stock


def _clock() -> Callable[[], dt.datetime]:
    t0 = time.monotonic()
    return lambda: START + dt.timedelta(seconds=time.monotonic() - t0)


def _usage(meter: MeteredClient) -> dict:
    return {"calls": meter.calls, "seconds": round(meter.seconds, 2), **meter.tokens}


# --------------------------------------------------------------------------- one call


def run_variant(variant: Variant, *, engine: Engine, rows: dict, rules: BusinessRules, agent_llm: LLMClient,
                sim_llm: LLMClient, audit_llm: LLMClient | None = None, run: int = 1) -> dict:
    """One simulated call on a freshly reseeded database. Never raises: errors are recorded."""
    reseed(engine, rows)
    factory = sessionmaker(engine, expire_on_commit=False)
    meters = {"agent": MeteredClient(agent_llm), "judge": MeteredClient(agent_llm),
              "simulator": MeteredClient(sim_llm), "audit": MeteredClient(audit_llm) if audit_llm else None}
    code = LANGUAGE_CODES[variant.language]
    switches = variant.scenario.switches_language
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
        conv = Conversation.start(factory, meters["agent"], LLMMeaningJudge(meters["judge"]), rules,
                                  retailer_id=variant.retailer, mode="sim", clock=clock)
        sim = RetailerSimulator(meters["simulator"], variant, shop=shop, city=city)
        said = conv.opening()
        transcript += [{"who": "agent", "source": x.source, "text": x.text} for x in said]
        ended_by = None
        for _ in range(variant.scenario.max_turns):
            if conv.state.stage == "ENDED":
                ended_by = "agent"
                break
            line = sim.reply(" ".join(x.text for x in said))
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
        rec.audit = checks.audit_confirmations(rec, meters["audit"])
        rec.claims_review = checks.audit_claims(rec, meters["audit"])
        hard = checks.hard_checks(rec)
        scen = checks.scenario_checks(rec, variant.expect, language=code, switches=switches,
                                      switch_turns=rules.conversation.language_switch_turns)
        out.update(
            session_id=str(conv.session_id), outcome=rec.outcome, ended_by=ended_by,
            passed=all(c.ok for c in hard + scen),
            hard=[vars(c) for c in hard], checks=[vars(c) for c in scen],
            sim_flags=checks.simulator_flags(rec, language=code, switches=switches),
            metrics=checks.metrics(rec, variant.expect),
            orders=[{"value": str(o["value"]), "items": {i["sku"]: i["qty"] for i in o["items"]},
                     "confirmation_text": o["confirmation_text"]} for o in rec.orders],
            tools=[{"name": e["payload"]["name"], "args": e["payload"]["args"],
                    "result": {k: v for k, v in e["payload"]["result"].items() if k in ("ok", "error", "message")}}
                   for e in rec.of("tool")],
            events=rec.events)  # full events, so a later evaluator can re-score this run exactly
    except Exception as e:  # noqa: BLE001 - one broken run must not stop the suite
        out.update(passed=False, error=f"{type(e).__name__}: {e}", traceback=traceback.format_exc(limit=6))
    out.update(transcript=transcript, duration_s=round(time.monotonic() - started, 1),
               llm={k: _usage(v) if v else {"calls": 0, "seconds": 0.0, "prompt_tokens": 0, "completion_tokens": 0,
                                             "cached_tokens": 0} for k, v in meters.items()})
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


def plan(scenario_ids: list[str] | None, languages: list[str], catalogue: list | None = None) -> list[Variant]:
    pool = catalogue or SCENARIOS
    by_id = {s.id: s for s in pool} if catalogue else BY_ID
    chosen = [by_id[i] for i in scenario_ids] if scenario_ids else pool
    return [sc.variant(lang) for sc in chosen for lang in languages if lang in sc.languages]


# --------------------------------------------------------------------------- cost and reproducibility


def load_pricing(path: Path = PRICING_PATH) -> dict:
    return yaml.safe_load(path.read_text())


def cost_inr(usage: dict, price: dict) -> float:
    """Rupees for one usage block: uncached input, cached input and output at their own rates."""
    cached = usage.get("cached_tokens", 0)
    fresh = max(usage.get("prompt_tokens", 0) - cached, 0)
    return (fresh * price["input"] + cached * price["cached_input"] + usage.get("completion_tokens", 0)
            * price["output"]) / 1e6


def run_cost(result: dict, price: dict) -> float:
    return sum(cost_inr(u, price) for u in result.get("llm", {}).values())


def _sha(text: str | bytes) -> str:
    return hashlib.sha256(text.encode() if isinstance(text, str) else text).hexdigest()[:12]


def _git(*args: str) -> str:
    try:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def git_state() -> dict:
    dirty = _git("status", "--porcelain", "--untracked-files=no")
    return {"commit": _git("rev-parse", "HEAD"), "branch": _git("rev-parse", "--abbrev-ref", "HEAD"),
            "dirty": bool(dirty), "dirty_files": dirty.splitlines()}


def manifest(name: str, args: dict, rules: BusinessRules, pricing: dict, model: str, n_planned: int,
             catalogue: str) -> dict:
    files = ["src/salesagent/agent/prompts.py", "src/salesagent/agent/tools.py", "src/salesagent/agent/templates.py",
             "src/salesagent/agent/conversation.py", "src/salesagent/agent/guards.py",
             "src/salesagent/agent/confirmation.py", "src/salesagent/eval/view.py",
             "config/languages.yaml", "config/product_aliases.yaml", "config/business_rules.yaml",
             "src/salesagent/eval/personas.py", "src/salesagent/eval/simulator.py", "src/salesagent/eval/checks.py"]
    return {
        "name": name,
        "started_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "business_clock_start": START.isoformat(),
        "git": git_state(),
        "models": {"agent": model, "confirmation_judge": model, "audit": model, "simulator": model},
        "prompt_version": prompts.PROMPT_VERSION,
        "evaluator_version": EVALUATOR_VERSION,
        "hashes": {
            "agent_rules_text": _sha(prompts.RULES),
            "judge_prompt": _sha(LLMMeaningJudge.PROMPT),
            "audit_prompt": _sha(checks.AUDIT_PROMPT),
            "simulator_prompt": _sha(simulator.PROMPT),
            **{f: _sha((ROOT / f).read_bytes()) for f in files},
        },
        "catalogue": catalogue,
        "business_rules": rules.model_dump(mode="json"),
        "args": args,
        "runs_planned": n_planned,
        "pricing": pricing,
        "python": sys.version.split()[0],
        "packages": {p: importlib.metadata.version(p) for p in ("openai", "sqlalchemy", "pydantic")},
    }


def summarise(results: list[dict], pricing: dict) -> dict:
    usage = {c: {"calls": 0, "prompt_tokens": 0, "cached_tokens": 0, "completion_tokens": 0, "seconds": 0.0}
             for c in COMPONENTS}
    for r in results:
        for c, u in r.get("llm", {}).items():
            for k in usage[c]:
                usage[c][k] += u.get(k, 0)
    costs = {}
    for table, price in pricing["tables"].items():
        per = {c: round(cost_inr(usage[c], price), 2) for c in COMPONENTS}
        costs[table] = {**per, "total": round(sum(per.values()), 2)}
    return {"usage": usage, "cost_inr": costs}


# --------------------------------------------------------------------------- suite


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--name", required=True, help="run folder name under docs/eval/runs/ (must be new)")
    ap.add_argument("--scenarios", help="comma-separated ids (default: all in the catalogue)")
    ap.add_argument("--variants", help="comma-separated keys such as CS01/te,S6/hi (overrides the rest)")
    ap.add_argument("--languages", default="hi,en", help="comma-separated: hi,en,te (default hi,en)")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--budget-inr", type=float, help="stop before estimated spend (guard price) exceeds this")
    ap.add_argument("--catalogue", choices=["main", "holdout", "holdout2"], default="main")
    ap.add_argument("--allow-dirty", action="store_true", help="run with uncommitted changes (recorded)")
    args = ap.parse_args(argv)

    cfg = settings()
    if cfg.sarvam_api_key is None:
        print("SARVAM_API_KEY is not set in .env", file=sys.stderr)
        return 2
    git = git_state()
    if git["dirty"] and not args.allow_dirty:
        print("Uncommitted changes; commit first so the run is reproducible (or pass --allow-dirty).",
              file=sys.stderr)
        return 2
    catalogue = None
    if args.catalogue == "holdout":
        from salesagent.eval.holdout import HOLDOUT
        catalogue = HOLDOUT
    elif args.catalogue == "holdout2":
        from salesagent.eval.holdout2 import HOLDOUT2
        catalogue = HOLDOUT2
    variants = plan(args.scenarios.split(",") if args.scenarios else None, args.languages.split(","), catalogue)
    if args.variants:
        keys = args.variants.split(",")
        variants = [v for v in plan(None, ["hi", "en", "te"], catalogue) if v.key in keys]
    if not variants:
        print("Nothing to run.", file=sys.stderr)
        return 2
    out_dir = RUNS_DIR / args.name
    if out_dir.exists():
        print(f"{out_dir} exists; results are never overwritten. Choose a new --name.", file=sys.stderr)
        return 2
    out_dir.mkdir(parents=True)

    # 5 retries (2-32 s backoff): the baseline lost one call to a 429 after 3 (E5).
    llm = OpenAICompatibleClient(api_key=cfg.sarvam_api_key.get_secret_value(), model=cfg.llm_model, max_retries=5)
    engine = create_engine(cfg.eval_database_url, pool_pre_ping=True)
    rows = to_rows(read_workbook(cfg.resolved_workbook_path()))
    rules = business_rules()
    pricing = load_pricing()
    guard = pricing["tables"][pricing["guard"]]
    total = len(variants) * args.runs
    man = manifest(args.name, vars(args), rules, pricing, cfg.llm_model, total, args.catalogue)
    man["budget_inr"] = args.budget_inr
    (out_dir / "manifest.json").write_text(json.dumps(man, indent=2, ensure_ascii=False))

    results: list[dict] = []
    spent = worst = 0.0
    stopped = None
    with (out_dir / "results.jsonl").open("w") as f:
        pre = preflight(engine, rows, rules)
        f.write(json.dumps(pre, ensure_ascii=False, default=str) + "\n")
        print(f"preflight: {'ok' if pre['passed'] else 'FAILED'}")
        done = 0
        for run in range(1, args.runs + 1):
            for v in variants:
                if args.budget_inr is not None and spent + max(worst, 0.5) > args.budget_inr:
                    stopped = f"budget: spent ≈ ₹{spent:.2f} of ₹{args.budget_inr} (guard prices) after {done} calls"
                    break
                result = run_variant(v, engine=engine, rows=rows, rules=rules, agent_llm=llm, sim_llm=llm,
                                     audit_llm=llm, run=run)
                cost = run_cost(result, guard)
                result["cost_inr_guard"] = round(cost, 4)
                spent += cost
                worst = max(worst, cost)
                results.append(result)
                f.write(json.dumps(result, ensure_ascii=False, default=str) + "\n")
                f.flush()
                done += 1
                failed = [c["name"] for c in result.get("hard", []) + result.get("checks", []) if not c["ok"]]
                print(f"[{done}/{total}] {v.key} run {run}: {'PASS' if result['passed'] else 'FAIL'} "
                      f"({result['duration_s']}s, ₹{cost:.2f}, total ₹{spent:.2f}) {result['error'] or ''} "
                      f"{'; '.join(failed)}", flush=True)
            if stopped:
                break

    man.update(finished_at=dt.datetime.now(dt.UTC).isoformat(timespec="seconds"), runs_done=len(results),
               passed=sum(1 for r in results if r["passed"]), stopped_early=stopped, **summarise(results, pricing))
    (out_dir / "manifest.json").write_text(json.dumps(man, indent=2, ensure_ascii=False))
    from salesagent.eval.report import write_report
    write_report(out_dir)
    for name in ("manifest.json", "results.jsonl"):
        os.chmod(out_dir / name, 0o444)  # preserved as run; triage and reports live in other files
    print(f"\n{man['passed']}/{len(results)} passed. {stopped or ''}\nRun folder: {out_dir}")
    engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main())
