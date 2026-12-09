"""Operator dashboard (Phase 7): read-only views of the development database, plus a text-mode call.

    .venv/bin/python -m salesagent.api.main          # http://localhost:8000

Deadline-driven (ADR-019): FastAPI and one static HTML page that polls these JSON endpoints, with no
React or build step. The page holds no business logic. Everything it shows comes from the same
tables the agent writes, so a voice call running in the voice server (`salesagent.voice.pipeline`)
appears here turn by turn: transcript, stage, language, tool trace, cart, the order and its OMS
record, cases, callbacks, latency and cost.

The text-mode call uses the real Sarvam LLM, so it costs credit. It is metered into the same ledger
and gate as the paid voice validation (config/voice_budget.yaml), and refused when it could cross the cap.
"""

from __future__ import annotations

import threading
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select

from salesagent.agent.confirmation import LLMMeaningJudge
from salesagent.agent.conversation import Conversation
from salesagent.agent.llm import MeteredClient, OpenAICompatibleClient
from salesagent.config import business_rules, settings
from salesagent.db import models as m
from salesagent.db.session import session_factory
from salesagent.domain.errors import DomainError
from salesagent.eval.run import cost_inr
from salesagent.recommend.brief import build_brief
from salesagent.recommend.scheduler import plan_day
from salesagent.voice.meter import append_ledger, load_budget, load_prices, read_ledger, spent

STATIC = Path(__file__).parent / "static"
app = FastAPI(title="Marico telecalling agent: operator dashboard")
_factory = None
_text_calls: dict[str, tuple[Conversation, MeteredClient, float]] = {}  # session -> (call, meter, ₹ recorded)
_lock = threading.Lock()


def factory():
    global _factory
    if _factory is None:
        _factory = session_factory()
    return _factory


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


# --------------------------------------------------------------------------- reference data


@app.get("/api/products")
def products():
    with factory()() as s:
        return [{"sku_id": p.sku_id, "name": p.product_name, "pack": p.pack_size_label, "unit": p.selling_unit,
                 "price_inr": p.billing_price_inr, "category": p.category}
                for p in s.scalars(select(m.Product).order_by(m.Product.sku_id))]


@app.get("/api/plan")
def day_plan():
    """Who the AI calls today, in which window and why; who goes to a person; who is skipped and why."""
    with factory()() as s:
        plan = plan_day(s, business_rules())
        names = {r.retailer_id: (r.name, r.city, r.segment) for r in s.scalars(select(m.Retailer))}
    def who(rid):
        name, city, segment = names[rid]
        return {"retailer_id": rid, "name": name, "city": city, "segment": segment}
    return jsonable_encoder({
        "day": plan.day,
        "calls": [{**who(c.retailer_id), "kind": c.kind, "window": f"{c.start:%H:%M}–{c.end:%H:%M}",
                   "priority_inr": c.priority_inr, "language": c.language} for c in plan.calls],
        "human_queue": [{**who(h["retailer_id"]), **h} for h in plan.human_queue],
        "skipped": [{**who(x["retailer_id"]), **x} for x in plan.skipped],
    })


@app.get("/api/retailers/{retailer_id}/brief")
def brief(retailer_id: str):
    with factory()() as s:
        try:
            return jsonable_encoder(build_brief(s, retailer_id, business_rules()))
        except DomainError as e:
            raise HTTPException(404, e.message) from e


# --------------------------------------------------------------------------- calls


@app.get("/api/sessions")
def sessions(limit: int = 40):
    with factory()() as s:
        rows = s.execute(select(m.CallSession, m.Retailer.name).join(m.Retailer)
                         .order_by(m.CallSession.started_at.desc()).limit(limit)).all()
        return jsonable_encoder([{"session_id": c.session_id, "retailer_id": c.retailer_id, "name": name,
                                  "mode": c.mode, "stage": c.stage, "outcome": c.outcome,
                                  "language": c.state.get("language", c.language), "started_at": c.started_at}
                                 for c, name in rows])


@app.get("/api/sessions/{session_id}")
def session(session_id: uuid.UUID, since: int = 0):
    """One call: state, events after `since` (for polling), the order with its OMS record, cases, callbacks."""
    with factory()() as s:
        call = s.get(m.CallSession, session_id)
        if call is None:
            raise HTTPException(404, "no such call")
        events = [{"seq": e.seq, "type": e.type, "payload": e.payload, "ts": e.ts}
                  for e in s.scalars(select(m.CallEvent).where(m.CallEvent.session_id == session_id,
                                                               m.CallEvent.seq > since).order_by(m.CallEvent.seq))]
        orders = []
        for o in s.scalars(select(m.Order).where(m.Order.session_id == session_id)):
            items = s.scalars(select(m.OrderItem).where(m.OrderItem.order_id == o.order_id)
                              .order_by(m.OrderItem.line_no)).all()
            orders.append({"order_id": o.order_id, "value_inr": o.order_value_inr, "status": o.status,
                           "confirmation_text": o.confirmation_text, "oms_status": o.oms_status,
                           "oms_reference": o.oms_reference, "oms_payload": o.oms_payload,
                           "items": [{"sku_id": i.sku_id, "quantity": i.quantity, "unit": i.selling_unit,
                                      "unit_price_inr": i.unit_price_inr, "line_value_inr": i.line_value_inr}
                                     for i in items]})
        cases = [{"type": c.type, "summary": c.summary, "needs_human": c.needs_human, "status": c.status}
                 for c in s.scalars(select(m.Case).where(m.Case.session_id == session_id))]
        callbacks = [{"due_at": c.due_at, "assignee": c.assignee, "reason": c.reason, "status": c.status}
                     for c in s.scalars(select(m.Callback).where(m.Callback.session_id == session_id))]
        retailer = s.get(m.Retailer, call.retailer_id)
        state = call.state or {}
        return jsonable_encoder({
            "session_id": call.session_id, "retailer_id": call.retailer_id, "name": retailer.name,
            "distributor_id": retailer.distributor_id, "mode": call.mode, "stage": call.stage,
            "outcome": call.outcome, "language": state.get("language", call.language),
            "cart": state.get("cart", {}), "readback": state.get("readback"),
            "open_requests": state.get("open_requests", {}), "events": events, "orders": orders,
            "cases": cases, "callbacks": callbacks,
        })


# --------------------------------------------------------------------------- text-mode call (paid LLM)


class Line(BaseModel):
    text: str


def _gate(extra: float = 0.0) -> None:
    budget = load_budget()
    worst = budget.llm_worst_case_inr * budget.tax_multiplier
    used = spent(read_ledger(budget.ledger), budget)["used_inr"]
    if used + worst + extra > budget.cap_inr:  # dashboard text calls are the demo fallback: may use the reserve
        raise HTTPException(402, f"Spend cap: ₹{used:.2f} of ₹{budget.cap_inr:.0f} used; a text call could "
                                 f"cost up to ₹{worst:.2f}.")


def _record_spend(session_id: str) -> None:
    conv, meter, recorded = _text_calls[session_id]
    prices, budget = load_prices(), load_budget()
    total = round(cost_inr({"calls": meter.calls, **meter.tokens}, prices.llm) * budget.tax_multiplier, 3)
    if total > recorded:
        append_ledger(budget.ledger, {"type": "text_call", "label": "dashboard", "session_id": session_id,
                                      "cost": {"llm_inr": round(total - recorded, 3),
                                               "tax_multiplier": budget.tax_multiplier,
                                               "total_inr": round(total - recorded, 3)}})
        _text_calls[session_id] = (conv, meter, total)


@app.post("/api/text-calls/{retailer_id}")
def start_text_call(retailer_id: str):
    cfg = settings()
    if cfg.sarvam_api_key is None:
        raise HTTPException(400, "SARVAM_API_KEY is not set in .env")
    _gate()
    llm = MeteredClient(OpenAICompatibleClient(api_key=cfg.sarvam_api_key.get_secret_value(), model=cfg.llm_model))
    try:
        conv = Conversation.start(factory(), llm, LLMMeaningJudge(llm), business_rules(), retailer_id=retailer_id)
    except DomainError as e:
        raise HTTPException(409, f"Not calling {retailer_id}: {e.message} {e.hints}") from e
    with _lock:
        _text_calls[str(conv.session_id)] = (conv, llm, 0.0)
    conv.opening()
    return {"session_id": str(conv.session_id)}


@app.post("/api/text-calls/{session_id}/turn")
def text_turn(session_id: str, line: Line):
    if session_id not in _text_calls:
        raise HTTPException(404, "no such text call in this server (it may have restarted)")
    _gate()
    conv = _text_calls[session_id][0]
    with _lock:
        says = conv.handle(line.text)
        _record_spend(session_id)
    return {"says": [{"text": x.text, "source": x.source} for x in says], "stage": conv.state.stage}


@app.get("/api/spend")
def spend():
    budget = load_budget()
    rows = read_ledger(budget.ledger)
    return {**spent(rows, budget), "cap_inr": budget.cap_inr, "credits_at_start_inr": budget.credits_at_start_inr,
            "calls": sum(1 for r in rows if r.get("type") == "call")}


def main() -> None:
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)


if __name__ == "__main__":
    main()
