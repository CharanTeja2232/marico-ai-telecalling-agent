# Marico AI Telecalling Agent

A prototype AI voice agent that phones General Trade (kirana) retailers in Hindi, English or Telugu. It:

- identifies the retailer before revealing anything about their account
- suggests products based on their purchase history
- checks the distributor's live stock and billing price
- captures an order only after reading it back in full and hearing an explicit yes

It also handles callbacks, complaints, requests for a human, and do-not-call requests.

Built for Marico's "AI-Powered General Trade Telecalling" challenge. All data is synthetic.

**Status:** Phase 6 (voice) in progress; Phases 0–5 are complete. See [docs/progress.md](docs/progress.md).

## Inputs

| File | What it is |
|---|---|
| `Marico_Candidate_Challenge (002).pdf` | Challenge brief, deliverables and evaluation weights |
| `Marico_Synthetic_Data.xlsx` | Synthetic workbook: 100 retailers, 20 SKUs, 1,000 purchase-history rows, 200 inventory rows, preferences, 19 call scenarios |
| `Marico_Synthetic_Data(Call_Scenarios).csv` | Export of the workbook's Call_Scenarios sheet |

## Stack

Python 3.12, Pipecat (voice pipeline), Sarvam (Saaras speech-to-text, Bulbul text-to-speech, Sarvam LLM), Postgres in Docker, FastAPI, React. The reasoning behind each choice is in [docs/decisions.md](docs/decisions.md); how the pieces fit is in [docs/architecture.md](docs/architecture.md).

## Setup

Requirements: macOS or Linux, Python 3.12, a Sarvam API key, and a Docker runtime. On macOS, Colima works: `brew install colima docker docker-compose`, then `colima start`.

```bash
python3.12 -m venv .venv
```

```bash
.venv/bin/pip install -e ".[dev,voice]"
```

```bash
cp .env.example .env
```

Then open `.env` and set `SARVAM_API_KEY`. Never commit `.env`.

Start Postgres (port 5433; creates `salesagent` and `salesagent_test`):

```bash
docker compose up -d
```

Load the workbook and regenerate the data-quality report:

```bash
.venv/bin/python -m salesagent.db.ingest --reseed --report docs/data-quality.md
```

Run the tests. The database tests fail rather than skip if Postgres is not running:

```bash
.venv/bin/python -m pytest
```

## Talk to the agent (text mode)

Play the retailer in the terminal. This uses the real Sarvam LLM and writes to the development database:

```bash
.venv/bin/python -m salesagent.agent.cli R022 -v
```

Replay a scripted call:

```bash
.venv/bin/python -m salesagent.agent.cli R022 --script scripts/calls/hi_order_r022.txt -v
```

## Talk to the agent (voice, in the browser)

The same agent core, with Pipecat, Saaras and Bulbul. This uses paid Sarvam speech APIs and writes to the development database. Use headphones. Start it, open http://localhost:7860/client and press Connect:

```bash
.venv/bin/python -m salesagent.voice.pipeline -t webrtc --retailer R022
```

Per-stage latency (p50 and p95) across voice calls:

```bash
.venv/bin/python -m salesagent.voice.report
```

## Phase 0 spike

Throwaway scripts that test the voice stack and models before the real build (details in [docs/spikes/phase0-report.md](docs/spikes/phase0-report.md)).

LLM tool-calling accuracy and latency (36 scripted utterances, 3 runs):

```bash
.venv/bin/python spikes/phase0/check_llm_tools.py
```

Text-to-speech samples and a speech-to-text round trip (WAV files go to `spikes/phase0/out/speech/`):

```bash
.venv/bin/python spikes/phase0/check_speech.py
```

Live voice bot in the browser. Start it, open http://localhost:7860/client and press Connect:

```bash
.venv/bin/python spikes/phase0/voice_bot.py -t webrtc
```

Latency summary from the live sessions:

```bash
.venv/bin/python spikes/phase0/latency.py
```

## Repository layout

```text
CLAUDE.md            working instructions for Claude Code
src/salesagent/      application code (Phase 1 so far: config, db models, ingestion, data quality)
config/              business_rules.yaml (thresholds), db-init/ (test database)
tests/               unit/ (no database) and integration/ (Postgres)
docs/                plan, decisions, architecture, progress, data quality, spike and eval reports
spikes/phase0/       Phase 0 throwaway code; outputs in spikes/phase0/out/ (git-ignored)
docker-compose.yml   local Postgres
.env.example         settings template
```

The planned application layout (`src/salesagent/`, `tests/`, `web/`, `config/`) is in [docs/build-plan.md §2](docs/build-plan.md#2-repository-structure).

## Documentation

| Document | Purpose |
|---|---|
| [docs/build-plan.md](docs/build-plan.md) | Living implementation plan: phases, acceptance criteria, schema, tool contracts, business rules |
| [docs/decisions.md](docs/decisions.md) | Architecture decision records |
| [docs/architecture.md](docs/architecture.md) | Architecture, call workflow and voice pipeline, with diagrams |
| [docs/progress.md](docs/progress.md) | Current phase, done, blockers, next steps |
| [docs/spikes/](docs/spikes/) | Experiment findings |
| [docs/eval/](docs/eval/) | Scenario evaluation results |
