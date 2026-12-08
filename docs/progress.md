# Progress

Last updated: 2026-12-08

## Current phase

**Phase 0 complete (GO). Phase 1, data foundation, is next** and needs Docker. Acceptance criteria: [build-plan §11](build-plan.md#phase-1-data-foundation).

## Done

- Read and analysed the challenge brief and workbook. The data quirks that shape the design are captured in the build plan and in ADR-008 and ADR-013.
- Design approved: [build-plan.md](build-plan.md) v1.1 and ADR-001 to ADR-014 in [decisions.md](decisions.md).
- Project docs, git repository (`main`, no remote).
- **Phase 0** ([full report](spikes/phase0-report.md)):
  - LLM: `sarvam-105b-conversations`.
    - 96.3% strict and 99.1% with server guards on 36 multilingual cases × 3.
    - Full response 0.25 s p50.
  - Speech: Saaras v4 streaming and Bulbul v3 streaming.
    - First TTS audio 0.4–0.6 s live.
    - Language detection is unreliable on short utterances.
  - Live voice test, 6 calls by the user:
    - Meaningful response p50 1.14 s without a tool call, 1.19 s with one.
    - p95 3.9 s, caused by Pipecat's 3 s Smart Turn fallback.
  - Verified live: identity gate, stock and reconfirmation guards, verbatim read-back with completion and interruption detection, confirmation gate, language switch, callbacks.
  - Found and carried forward: 10 issues (report §4.4), including two critical ones:
    - an unconfirmed order reported as placed, through `end_call`;
    - the bot hearing its own voice and adding an item.

    Each has an acceptance check in Phase 4 or 6.
  - Spike-level fixes already made:
    - unit guard on the retailer's words
    - prompt revisions
    - SKU-code filter
    - template opening and closing (ADR-014)
    - per-pack units
    - typed turns recorded
    - no filler at call close
    - latency-probe double count fixed

## In progress

- Nothing.

## Not started

- Phase 1.

## Blockers

| Blocker | Needed for | Owner |
|---|---|---|
| Docker not installed | Phase 1 (Postgres) | User |

## Repository

Git repository initialised on 2026-12-08 (branch `main`, no remote). The challenge inputs (PDF, workbook, CSV) are deliberately left untracked until the user decides whether they belong in version control.

## Assumptions not yet verified

- Sarvam rate limits and concurrency for this account (one 429 seen in Phase 0).
- Whether the one-word "Parachute" transcripts come from echo or from keyterm biasing (Phase 6).
- That the formal WAV pronunciation comparison would not change the choice of Bulbul v3. The user's live impression was good.

## Next steps

1. User: install Docker (Docker Desktop, or another runtime).
2. Phase 1:
   - `pyproject.toml`, config loader, SQLAlchemy models, Postgres in Docker Compose.
   - Workbook ingestion with a data-quality report; reseed command.
   - Acceptance checks per the build plan.
