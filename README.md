# Marico AI Telecalling Agent

A working prototype of an AI voice agent that phones General Trade (kirana) retailers in Hindi, English or Telugu, and works like a good sales representative:

- It confirms it is speaking to the right shop before revealing anything about the account.
- It recommends what is **due** from the retailer's purchase history, in a quantity that lasts until their next usual order, and checks the distributor's **live stock** first.
- It answers questions on prices and pack sizes from the **billing price list**. Prices never come from the language model.
- It understands colloquial quantities, refuses "10 boxes" it can't convert, and handles changes mid-order.
- It reads the order back **word for word** and places it only on an **explicit yes**. In voice, the read-back must have been heard in full.
- It writes a structured order and sends it to the distributor's order system through an idempotent outbox.
- It handles "not today" with one callback offer, complaints, requests for a person, and do-not-call.

Built for Marico's *AI-Powered General Trade Telecalling* build challenge. All data is synthetic.

**Slides:** [solution presentation (5 slides)](docs/submission/solution-presentation.pdf) · [scalability approach (3 slides)](docs/submission/scalability.pdf). **Submission index:** [docs/delivery/README.md](docs/delivery/README.md) has deliverables A–E and a requirement-by-requirement cross-check. **Demo walkthrough:** [docs/delivery/demo.md](docs/delivery/demo.md).

## Results

| What | Result | Report |
|---|---|---|
| Simulated suite: 25 scenarios in Hindi, English and Telugu, 165 of 168 planned calls run (the budget guard stopped 3), an LLM-played retailer, checked against the database | Baseline **44%** of valid calls, 20 hard-invariant violations. Final **96.3%** (157/163), **0** hard violations, 0 false acknowledgements | [docs/eval/](docs/eval/README.md) |
| Fresh holdout (unseen scenarios) | **13/14**, 0 hard violations | [phase5-final](docs/eval/2026-12-09-phase5-final.md) |
| Text/voice parity | 7 scripted calls and 13 replayed real-LLM calls: identical words, tool calls and database results | [replay-notes](docs/eval/voice-live/replay-notes.md) |
| Live voice validation, 5 paid calls under a hard ₹40 budget (₹21.40 spent) | Orders placed live in Hindi, English and Telugu; out-of-stock (S2) and quantity-change (S4) passed. Speech end → first audio p50 1.13 s, p95 2.77 s over 31 turns. Two bugs found and fixed. Barge-in proven offline, not live | [results](docs/eval/voice-live/results.md) |
| Automated tests | 542 passing (`pytest`, final run 2026-12-09) | |

## How it works

```mermaid
flowchart LR
    R((Retailer)) <-->|voice| P[Pipecat: VAD, turn-taking,<br/>Saaras STT, Bulbul TTS]
    P <--> B[Voice bridge: one turn at a time,<br/>read-back playback, barge-in, echo]
    B <--> C[Agent core: LLM + stage machine,<br/>tools, guards, templates, request ledger]
    C <--> D[(Postgres: retailers, stock, prices,<br/>carts, orders, events)]
    D -->|outbox, Idempotency-Key| O[Distributor OMS]
    D --> UI[Operator dashboard]
    S[Scheduler + call briefs] --> D
```

- One tool-calling LLM converses.
- A deterministic stage machine (VERIFY → ORDER ⇄ CONFIRM → CLOSE) decides which tools it may use.
- Backend templates say every consequential outcome.
- Every decision is explained in [docs/decisions.md](docs/decisions.md) (ADR-001 to ADR-019).
- Full diagrams are in [docs/architecture.md](docs/architecture.md).

## Setup

**Requirements:**

- macOS or Linux, with Python 3.12;
- a Docker runtime. On macOS, Colima works: `brew install colima docker docker-compose`, then `colima start`;
- a Sarvam API key. Only needed for live calls; the tests need no key.

Create a virtual environment:

```bash
python3.12 -m venv .venv
```

Install the package with its dev and voice extras:

```bash
.venv/bin/pip install -e ".[dev,voice]"
```

Create your settings file:

```bash
cp .env.example .env
```

Then set `SARVAM_API_KEY` in `.env`. Never commit `.env`.

Start Postgres on port 5433. This creates the `salesagent`, `salesagent_test` and `salesagent_eval` databases:

```bash
docker compose up -d
```

Load the workbook (`Marico_Synthetic_Data.xlsx`, synthetic challenge data, included in the repository root):

```bash
.venv/bin/python -m salesagent.db.ingest --reseed --report docs/data-quality.md
```

Run the tests. The database tests fail rather than skip if Postgres is down:

```bash
.venv/bin/python -m pytest
```

## Run it

**Dashboard** at http://localhost:8000. It shows the day plan, call briefs, live calls, orders with their OMS record, cases, callbacks, latency and cost:

```bash
.venv/bin/python -m salesagent.api.main
```

**Voice call in the browser.** This uses paid Sarvam speech APIs and is refused by the spend gate when `config/voice_budget.yaml`'s cap could be crossed. Start it, open http://localhost:7860/client with headphones, and press Connect:

```bash
.venv/bin/python -m salesagent.voice.pipeline -t webrtc --retailer R022 --label demo
```

**Text mode in the terminal.** This uses the real LLM, about ₹0.2 a call:

```bash
.venv/bin/python -m salesagent.agent.cli R022 -v
```

**Voice latency per stage**, p50 and p95:

```bash
.venv/bin/python -m salesagent.voice.report
```

**Score a live call:**

```bash
.venv/bin/python -m salesagent.voice.scorecard A0-hi
```

**Simulated evaluation suite.** This is paid; read [docs/eval/README.md](docs/eval/README.md) first:

```bash
.venv/bin/python -m salesagent.eval.run --help
```

## Repository layout

```text
src/salesagent/
  agent/       agent core: Conversation loop, tools, stage machine, prompts, templates, guards,
               confirmation checks, language policy, request ledger, LLM adapter, CLI
  domain/      catalog, inventory, cart, orders (transactional commit), sessions, cases, OMS outbox
  recommend/   due rules, quantities, cross-sell and upsell, call briefs, day scheduler
  voice/       Pipecat pipeline, bridge, spend meter, live matrix, scorecard, latency report
  api/         operator dashboard (FastAPI + one static page), mock OMS
  eval/        scenario harness: personas, LLM-played retailer, deterministic checks, runner, reports
  db/          models (Postgres), workbook ingestion, data-quality report
config/        business_rules.yaml, languages.yaml (templates, word lists), pricing, voice budget
tests/         unit/ (no database) and integration/ (Postgres)
docs/          delivery/ (deliverables A–E), architecture, decisions, build plan, progress,
               eval/ (reports and run evidence), spikes/, interview/ (study guide)
spikes/phase0/ throwaway Phase 0 experiments
```

## Documentation

| Document | Purpose |
|---|---|
| [docs/delivery/](docs/delivery/README.md) | Submission: deliverables A–E, cross-check, demo walkthrough |
| [docs/architecture.md](docs/architecture.md) | Components, call lifecycle, voice turn, with diagrams |
| [docs/decisions.md](docs/decisions.md) | Architecture decision records |
| [docs/eval/](docs/eval/README.md) | Evaluation method, baseline, improvement cycle, final results, voice validation |
| [docs/build-plan.md](docs/build-plan.md) | Phases, acceptance criteria, schema, tool contracts, business rules |
| [docs/progress.md](docs/progress.md) | What is done, in progress and next |
| [docs/spikes/phase0-report.md](docs/spikes/phase0-report.md) | Model and voice-stack experiments |
| [docs/interview/CORE_STUDY_GUIDE.md](docs/interview/CORE_STUDY_GUIDE.md) | Study guide to the project, from first principles |
