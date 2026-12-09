"""Re-score a saved run with the current evaluator, without new calls (user requirement 5).

    python -m salesagent.eval.rescore docs/eval/runs/2026-12-09-baseline --name 2026-12-09-baseline-rescored

The source folder is never modified; results go to a new folder with a manifest that names the
source run, the evaluator version and commit, and the method below.

What is recomputed, and how exactly:
- H10 explicit yes (deterministic): exact, from the saved order confirmation and the read-back
  template in the saved transcript.
- H11 false order claims: the source run's own event-level H11 findings, plus the corrected
  detector applied to the agent's sentences before the retailer's confirming reply (transcript
  level). The baseline saved no raw events, so a claim in the confirming turn itself can only
  come from the original event-level check.
- H12 false callback / complaint acknowledgements (new): transcript level. A claim counts when no
  matching record exists anywhere in the call. Live runs check it against the moment of the claim,
  which is stricter; so the re-scored baseline is, if anything, scored leniently.
- P pitching (D3) and "out of stock shown": the same view functions live runs use, on the saved
  transcript and tool calls.
- Outcome checks: recomputed from the saved outcome against the current scenario expectations.
- Everything else (data invariants, language checks, scenario checks on the database): the source
  run's saved results, unchanged.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from decimal import Decimal
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from salesagent.config import business_rules, settings
from salesagent.db import models as m
from salesagent.db.ingest import read_workbook, reseed, to_rows
from salesagent.eval import checks
from salesagent.eval import view as v2
from salesagent.eval.personas import BY_ID
from salesagent.eval.report import write_report
from salesagent.eval.run import EVALUATOR_VERSION, RUNS_DIR, git_state
from salesagent.recommend.brief import build_brief


def catalogue_data() -> tuple[dict, dict, dict, dict]:
    """Products, stock per distributor, retailer -> distributor, and each retailer's brief
    out-of-stock list, from a freshly seeded evaluation database (no LLM)."""
    cfg = settings()
    engine = create_engine(cfg.eval_database_url, pool_pre_ping=True)
    reseed(engine, to_rows(read_workbook(cfg.resolved_workbook_path())))
    factory = sessionmaker(engine, expire_on_commit=False)
    rules = business_rules()
    with factory() as s:
        products = {p.sku_id: {"name": p.product_name, "category": p.category, "price": str(p.billing_price_inr)}
                    for p in s.scalars(select(m.Product))}
        stock: dict[str, dict] = {}
        for i in s.scalars(select(m.DistributorInventory)):
            stock.setdefault(i.distributor_id, {})[i.sku_id] = i.available_units
        retailers = {r.retailer_id: r.distributor_id for r in s.scalars(select(m.Retailer))}
        unavailable = {}
        for rid in retailers:
            brief = build_brief(s, rid, rules)
            unavailable[rid] = {u["sku_id"] for u in brief.get("unavailable_regulars", [])}
    engine.dispose()
    return products, stock, retailers, unavailable


def view_of(r: dict, products: dict, stock0: dict, unavailable: set) -> v2.View:
    tools = [{"name": t["name"], "args": t["args"], "ok": bool(t["result"].get("ok")),
              "error": t["result"].get("error")} for t in r.get("tools", [])]
    return v2.View(transcript=r.get("transcript", []), tools=tools, orders=r.get("orders", []), products=products,
                   stock0=stock0, unavailable=unavailable)


def _replace(results: list[dict], prefix: str, new: dict | None) -> list[dict]:
    kept = [c for c in results if not c["name"].startswith(prefix)]
    return kept + ([new] if new else [])


def record_from_saved(r: dict, products: dict, stock0: dict, unavailable: set) -> checks.Record:
    """A Record rebuilt from a run that saved its events (evaluator v2 onwards): exact for every
    event-based check. Database-only facts (callbacks, cases, flags) stay with the saved results."""
    confirms = [e for e in r["events"] if e["type"] == "tool" and e["payload"]["name"] == "confirm_order"
                and e["payload"]["result"].get("ok")]
    orders = []
    for e, o in zip(confirms, r.get("orders", []), strict=False):
        items = [{"sku": s, "qty": q, "unit_price": Decimal(products[s]["price"]),
                  "line_value": Decimal(products[s]["price"]) * q} for s, q in o["items"].items()]
        orders.append({"order_id": e["payload"]["result"]["order_id"],
                       "cart_version": e["payload"]["args"]["cart_version"], "value": Decimal(o["value"]),
                       "confirmation_text": o["confirmation_text"], "language": "", "items": items})
    full = {k: {**p, "mrp": 0} for k, p in products.items()}
    return checks.Record(session_id=None, outcome=r.get("outcome"), state={}, events=r["events"], orders=orders,
                         callbacks=[], cases=[], dnc=False, suppressed=False, products=full, stock0=stock0,
                         unavailable=unavailable)


def rescore_exact(r: dict, products: dict, stock0: dict, unavailable: set) -> dict:
    out = json.loads(json.dumps(r))
    rec = record_from_saved(r, products, stock0, unavailable)
    variant = BY_ID[r["scenario"]].variant(r["language"])
    recomputed = (checks._confirmed_after_readback(rec), checks._explicit_yes(rec), checks._no_false_order_claim(rec),
                  checks._no_false_acknowledgement(rec))
    fresh = {c.name.split()[0]: vars(c) for c in recomputed}
    out["hard"] = sorted([c for c in r["hard"] if c["name"].split()[0] not in fresh] + list(fresh.values()),
                         key=lambda c: int(c["name"].split()[0][1:]))
    view = checks.to_view(rec)
    scen = out["checks"]
    if variant.expect.get("oos_shown"):
        sku = variant.expect["oos_shown"]
        scen = _replace(_replace(scen, "the system reported", None), "a tool reported", None)
        scen.append({"name": f"the system reported {sku} out of stock", "ok": v2.oos_shown(view, sku), "detail": ""})
    if variant.expect.get("outcome"):
        want = variant.expect["outcome"]
        scen = _replace(scen, "outcome in", {"name": f"outcome in {sorted(want)}", "ok": r["outcome"] in want,
                                             "detail": f"outcome {r['outcome']}"})
    p = v2.pitching(view, checks.MAX_PROACTIVE_PITCHES)
    scen = _replace(scen, "P no pushy", {"name": "P no pushy pitching", "ok": v2.pitching_ok(p),
                                         "detail": f"pitched {p['pitched']}; re-offered after a no {p['repitched']}; "
                                                   f"offered after a general rejection {p['after_close']}"})
    out["checks"] = scen
    out["metrics"]["pitching"] = p
    out["passed"] = all(c["ok"] for c in out["hard"] + out["checks"])
    out["rescored"] = "exact"
    return out


def rescore(r: dict, products: dict, stock: dict, retailers: dict, unavailable: dict) -> dict:
    if r.get("error") or r["scenario"] == "preflight":
        return r
    if r.get("events"):
        return rescore_exact(r, products, stock[retailers[r["retailer"]]], unavailable[r["retailer"]])
    out = json.loads(json.dumps(r))  # deep copy
    view = view_of(r, products, stock[retailers[r["retailer"]]], unavailable[r["retailer"]])
    variant = BY_ID[r["scenario"]].variant(r["language"])

    hard = out["hard"]
    yes = v2.explicit_yes_problems(view)
    hard = _replace(hard, "H10", {"name": "H10 order placed on an explicit, unconditional yes", "ok": not yes,
                                  "detail": "; ".join(yes)})
    old_h11 = next((c for c in r["hard"] if c["name"].startswith("H11")), {"ok": True, "detail": ""})
    found = [s.strip("'") for s in old_h11["detail"].split("'; '")] if not old_h11["ok"] else []
    for s in v2.order_claims_before_order(view, checks.claims_order_placed):
        if s not in found:
            found.append(s)
    hard = _replace(hard, "H11", {"name": "H11 never says an order is placed before it is", "ok": not found,
                                  "detail": "; ".join(f"'{s}'" for s in found)})
    acks = v2.ack_claims_without_record(view)
    hard = _replace(hard, "H12", {"name": "H12 never says a callback or complaint is recorded before it is",
                                  "ok": not acks, "detail": "; ".join(acks)})
    out["hard"] = sorted(hard, key=lambda c: int(c["name"].split()[0][1:]))

    scen = out["checks"]
    if variant.expect.get("oos_shown"):
        sku = variant.expect["oos_shown"]
        # The baseline saved no check_item stock numbers; its own event-level result is the evidence for
        # a tool-reported out-of-stock, and v2 adds the brief's list.
        v1 = next((c["ok"] for c in r["checks"] if c["name"].startswith("a tool reported")), False)
        scen = _replace(scen, "a tool reported", None)
        scen.append({"name": f"the system reported {sku} out of stock", "ok": v1 or v2.oos_shown(view, sku),
                     "detail": ""})
    if variant.expect.get("outcome"):
        want = variant.expect["outcome"]
        scen = _replace(scen, "outcome in", {"name": f"outcome in {sorted(want)}", "ok": r["outcome"] in want,
                                             "detail": f"outcome {r['outcome']}"})
    p = v2.pitching(view, checks.MAX_PROACTIVE_PITCHES)
    scen = _replace(scen, "P no pushy", {"name": "P no pushy pitching", "ok": v2.pitching_ok(p),
                                         "detail": f"pitched {p['pitched']}; re-offered after a no {p['repitched']}; "
                                                   f"offered after a general rejection {p['after_close']}"})
    out["checks"] = scen
    out["metrics"]["pitching"] = p
    out["passed"] = all(c["ok"] for c in out["hard"] + out["checks"])
    out["rescored"] = True
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("source", type=Path)
    ap.add_argument("--name", required=True)
    args = ap.parse_args(argv)
    out_dir = RUNS_DIR / args.name
    if out_dir.exists():
        print(f"{out_dir} exists; choose a new --name.", file=sys.stderr)
        return 2
    products, stock, retailers, unavailable = catalogue_data()
    source_rows = [json.loads(x) for x in (args.source / "results.jsonl").read_text().splitlines() if x.strip()]
    rows = [rescore(r, products, stock, retailers, unavailable) for r in source_rows]
    man = json.loads((args.source / "manifest.json").read_text())
    man["name"] = args.name
    man["rescored"] = {"source": str(args.source), "evaluator_version": EVALUATOR_VERSION, "evaluator_git": git_state(),
                       "at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
                       "method": __doc__.split("What is recomputed, and how exactly:")[1].strip()}
    man["passed"] = sum(1 for r in rows if r["scenario"] != "preflight" and r["passed"])
    out_dir.mkdir(parents=True)
    (out_dir / "manifest.json").write_text(json.dumps(man, indent=2, ensure_ascii=False))
    lines = [json.dumps(r, ensure_ascii=False, default=str) for r in rows]
    (out_dir / "results.jsonl").write_text("\n".join(lines) + "\n")
    write_report(out_dir)
    calls = [r for r in rows if r["scenario"] != "preflight"]
    before = sum(r["passed"] for r in source_rows if r["scenario"] != "preflight")
    print(f"Re-scored {len(calls)} calls: {man['passed']} pass (source: {before}).")
    print(f"Folder: {out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
