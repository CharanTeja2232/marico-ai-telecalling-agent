"""What a live voice call costs, and whether the next one may start (the ₹40 cap, config/voice_budget.yaml).

The meter is deliberately pessimistic, so billing delays on Sarvam's side can't hide an overrun:

- STT is counted for the whole connection (Pipecat streams the microphone throughout, and Sarvam
  bills streamed audio per second), not just the retailer's speech.
- TTS is counted for every character sent to Bulbul, including speech that was cut off.
- The LLM (agent and judge) is priced at the highest published rate, as in Phase 5.

`gate()` allows a call only if the spend so far plus the worst case for one more call stays within
the cap. The spend so far is the larger of the meter's ledger and what the dashboard balance shows.
"""

from __future__ import annotations

import datetime as dt
import json
import time
from dataclasses import dataclass
from pathlib import Path

import yaml

from salesagent.agent.llm import MeteredClient
from salesagent.eval.run import cost_inr

ROOT = Path(__file__).resolve().parents[3]


@dataclass
class Prices:
    stt_per_min: float
    tts_per_1k_chars: float
    llm: dict  # input / cached_input / output, ₹ per 1M tokens


@dataclass
class Budget:
    credits_at_start_inr: float
    cap_inr: float
    max_call_s: float
    max_tts_chars: int
    in_flight_chars: int
    in_flight_s: float
    tts_retry_margin: float
    llm_worst_case_inr: float
    tax_multiplier: float
    ledger: Path
    demo_reserve_inr: float = 0.0


def load_prices(path: Path = ROOT / "config" / "eval_pricing.yaml") -> Prices:
    cfg = yaml.safe_load(path.read_text())
    speech = cfg["speech"]
    return Prices(speech["stt_inr_per_min"], speech["tts_inr_per_1k_chars"], cfg["tables"][cfg["guard"]])


def load_budget(path: Path = ROOT / "config" / "voice_budget.yaml") -> Budget:
    cfg = yaml.safe_load(path.read_text())
    ledger = Path(cfg.pop("ledger"))
    return Budget(**cfg, ledger=ledger if ledger.is_absolute() else ROOT / ledger)


def worst_case_call(prices: Prices, budget: Budget) -> float:
    """The most one call can cost, with tax. A limit ends the call, but what is already in flight still
    runs: the reply being spoken finishes (never cut mid-sentence), one replay of cut speech, the end
    timeout and teardown; TTS may re-send on a reconnect; LLM requests may be retried; STT is billed
    per second, rounded up (+1 s)."""
    stt = (budget.max_call_s + budget.in_flight_s + 1) / 60 * prices.stt_per_min
    tts = (budget.max_tts_chars + budget.in_flight_chars) / 1000 * prices.tts_per_1k_chars \
        * (1 + budget.tts_retry_margin)
    return round((stt + tts + budget.llm_worst_case_inr) * budget.tax_multiplier, 2)


class CallMeter:
    def __init__(self, prices: Prices, budget: Budget, llm: MeteredClient | None = None,
                 clock=time.monotonic):
        self.prices, self.budget, self.llm, self._clock = prices, budget, llm, clock
        self.started: float | None = None
        self.stopped: float | None = None
        self.tts_chars = 0

    def start(self) -> None:
        if self.started is None:
            self.started = self._clock()

    def stop(self) -> None:
        if self.started is not None and self.stopped is None:
            self.stopped = self._clock()

    def tts(self, text: str) -> None:
        self.tts_chars += len(text)

    def seconds(self) -> float:
        if self.started is None:
            return 0.0
        return (self.stopped or self._clock()) - self.started

    def over_limit(self) -> str | None:
        if self.seconds() >= self.budget.max_call_s:
            return f"call longer than {self.budget.max_call_s:.0f} s"
        if self.tts_chars >= self.budget.max_tts_chars:
            return f"more than {self.budget.max_tts_chars} characters spoken"
        return None

    def usage(self) -> dict:
        u = dict(self.llm.tokens) if self.llm else {}
        return {"calls": self.llm.calls if self.llm else 0, **u}

    def cost(self) -> dict:
        """Parts before tax; the total with tax (what the gate counts)."""
        stt = (self.seconds() + 1) / 60 * self.prices.stt_per_min if self.started is not None else 0.0
        tts = self.tts_chars / 1000 * self.prices.tts_per_1k_chars
        llm = cost_inr(self.usage(), self.prices.llm) if self.llm else 0.0
        return {"stt_inr": round(stt, 2), "tts_inr": round(tts, 2), "llm_inr": round(llm, 3),
                "tax_multiplier": self.budget.tax_multiplier,
                "total_inr": round((stt + tts + llm) * self.budget.tax_multiplier, 2)}


# --------------------------------------------------------------------------- the ledger and the gate


def read_ledger(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def append_ledger(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def spent(rows: list[dict], budget: Budget) -> dict:
    """Metered spend, and spend implied by the latest dashboard reading the user reported. The gate
    uses the larger: the dashboard may lag (billing delays), the meter may over-count."""
    metered = round(sum(r["cost"]["total_inr"] for r in rows if "cost" in r), 2)  # calls and text rehearsals
    readings = [r for r in rows if r.get("type") == "dashboard"]
    dashboard = round(budget.credits_at_start_inr - readings[-1]["balance_inr"], 2) if readings else None
    return {"metered_inr": metered, "dashboard_inr": dashboard, "used_inr": max(metered, dashboard or 0.0)}


def limit(budget: Budget, demo: bool) -> float:
    """What a call may push total spend up to: validation stops short of the protected demo reserve."""
    return budget.cap_inr if demo else round(budget.cap_inr - budget.demo_reserve_inr, 2)


def demo_calls_admitted(left: float, worst: float, per_call: float) -> int:
    """How many calls in a row the gate admits with `left` under the cap, each needing `worst` free to
    start and actually costing `per_call`."""
    n = 0
    while left >= worst and per_call > 0 and n < 100:
        left, n = left - per_call, n + 1
    return n


def gate(prices: Prices, budget: Budget, demo: bool = False) -> tuple[bool, str]:
    rows = read_ledger(budget.ledger)
    s = spent(rows, budget)
    worst = worst_case_call(prices, budget)
    left = round(limit(budget, demo) - s["used_inr"], 2)
    dash = f"₹{s['dashboard_inr']:.2f}" if s["dashboard_inr"] is not None else "not read yet"
    calls = [r["cost"]["total_inr"] for r in rows if r.get("type") == "call"]
    per_call = round(sum(calls) / len(calls), 2) if calls else 3.6  # 3.6: the matrix's pre-call estimate
    demo_left = round(budget.cap_inr - s["used_inr"], 2)
    msg = (f"Spent ₹{s['used_inr']:.2f} of the ₹{budget.cap_inr:.0f} cap (meter ₹{s['metered_inr']:.2f}, "
           f"dashboard {dash}). This {'demo' if demo else 'validation'} call may use up to "
           f"₹{limit(budget, demo):.2f}: ₹{left:.2f} left; one call costs at most ₹{worst:.2f}. "
           f"Demo reserve ₹{budget.demo_reserve_inr:.0f}: guaranteed "
           f"{demo_calls_admitted(budget.demo_reserve_inr, worst, per_call)} demo call(s) even if validation used all "
           f"of its ₹{limit(budget, False):.0f}; with today's ₹{demo_left:.2f} under the cap, "
           f"{demo_calls_admitted(demo_left, worst, per_call)} (at ~₹{per_call:.2f} a call).")
    return worst <= left, msg


def call_row(*, label: str, session_id: str, retailer: str, meter: CallMeter, outcome: str | None,
             budget: Budget) -> dict:
    rows = read_ledger(budget.ledger)
    n = sum(1 for r in rows if r.get("type") == "call") + 1
    row = {"type": "call", "n": n, "label": label, "session_id": session_id, "retailer": retailer,
           "at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"), "seconds": round(meter.seconds(), 1),
           "tts_chars": meter.tts_chars, "llm": meter.usage(), "outcome": outcome, "cost": meter.cost()}
    row["cumulative_metered_inr"] = round(spent(rows, budget)["metered_inr"] + row["cost"]["total_inr"], 2)
    return row
