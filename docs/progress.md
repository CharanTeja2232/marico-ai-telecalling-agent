# Progress

Last updated: 2026-12-08

## Current phase

**Phase 2 complete. Phase 3, recommendations, briefs and scheduler, is next.** Acceptance criteria: [build-plan §11](build-plan.md#phase-3-recommendations-briefs-scheduler).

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

- **Phase 1: data foundation** (2026-12-08):
  - Environment: Colima 0.10.3 (Docker 29.5) via Homebrew. Postgres 17 in `docker-compose.yml` on host port 5433, with a separate `salesagent_test` database for tests.
  - `pyproject.toml` (package `salesagent`, extras `dev` and `voice`); `config.py`: `.env` settings plus `config/business_rules.yaml` validated as a Pydantic model.
  - `db/models.py`: the full §3 schema, both reference and application tables. Money is `NUMERIC(12,2)` / `Decimal`. Database constraints cover non-negative stock, prices, MOQ, unique contact, one history row per retailer and SKU, unique order idempotency key, line value = quantity × price, and status enums.
  - `db/ingest.py`: workbook schema check, then one-transaction load. It refuses if call data exists; `--reseed` resets a dev database.
  - `db/quality.py`: 13 findings recomputed from the data each run, written to [data-quality.md](data-quality.md). They match the manual analysis from day one.
  - Tests: **32 passing** (23 unit, 9 against Postgres). Database tests fail, not skip, when Postgres is down. `ruff` is clean with project-pinned rules.
  - Acceptance:
    - counts 100 / 20 / 1,000 / 200 / 100 / 19 ✓
    - foreign keys and unique constraints hold ✓
    - reseed restores the snapshot ✓
    - quality report lists the known quirks ✓
    - parsing unit tests ✓
    - extra: the load is all-or-nothing ✓, and thresholds come from config ✓

- **Phase 2: domain services** (2026-12-08):
  - `src/salesagent/domain/`: errors, clock, catalog, inventory, cart, orders, sessions, cases, oms. `src/salesagent/api/oms_mock.py` is a FastAPI mock OMS that requires an Idempotency-Key and de-duplicates.
  - Key mechanisms:
    - Order commit is one transaction: an advisory lock on the idempotency key; return the existing order on a retry; price re-check; order row inserted as the outbox; stock rows locked in SKU order and decremented, with movements.
    - Session state uses optimistic `state_version`, with one reload-and-retry.
    - The outbox worker uses `FOR UPDATE SKIP LOCKED`, the idempotency key and configured backoff, and opens a case on failure.
    - Partial unique indexes allow one pending callback per call and one pending suppression per contact.
  - Rule refinement found by a test: count words fit any pack; measure words only where 1:1 (build-plan §6).
  - Tests: **78 passing**, stable over 3 runs; lint clean. Every Phase 2 acceptance check has a test:
    - stock limit, box units, billing price, version bump
    - one order per cart version, sequential and with 4 concurrent threads
    - last-units race: exactly one wins
    - concurrent session writes: no lost write
    - DNC and suppression block calls
    - OMS fail ×2 → submitted once; 4xx → failed + case; exhausted → failed + case
    - MOQ and fractional quantities refused
  - Also covered:
    - Phase 0 L1 (`end_session` refuses ORDER_PLACED without an order) and L6 (one callback per call)
    - a price changed after the read-back is refused
    - a lost OMS response doesn't create a duplicate
    - two outbox workers never double-send
- **Phase 2 review** (2026-12-08): a critical self-review found 7 bugs, each reproduced against the test database before fixing.
  - **High:**
    - S2/S3: an OMS client exception or an unreadable response aborted the worker and left the order first in line, silently stalling all submissions. Both are now retryable attempts.
    - S1: a request for a person moved the callback time the retailer had chosen. It now keeps the time and assigns the callback to a human.
  - **Medium:**
    - S5: an ended call could be re-ended with a different outcome. Now a no-op, or `SESSION_ENDED`.
    - S6: a call that dropped after its order couldn't be recorded. It now ends as ORDER_PLACED with `dropped`.
    - S7: an order could be committed on an ended call. Now refused, while an idempotent retry still returns the order.
  - **Low:** S8: `inf` or `nan` quantities crashed. Now `INVALID_QUANTITY`.
  - 10 regression tests added. On the old code, 9 of them fail; the 10th is the previously untested connection-error path, which already worked.
  - **Suite: 88 passing.**
  - Known simplifications kept on purpose:
    - HTTP call made while holding the outbox row lock
    - idempotency relies on the cart version bumping
    - no limit on how far ahead a callback can be
    - `load_state` returns a shallow copy

## In progress

- Nothing.

## Not started

- Phase 3: recommendations, call briefs, scheduler.

## Blockers

None. After a reboot: `colima start`, then `docker compose up -d`.

## Repository

Git repository initialised on 2026-12-08 (branch `main`, no remote). The challenge inputs (PDF, workbook, CSV) are deliberately left untracked until the user decides whether they belong in version control.

## Assumptions not yet verified

- Sarvam rate limits and concurrency for this account (one 429 seen in Phase 0).
- Whether the one-word "Parachute" transcripts come from echo or from keyterm biasing (Phase 6).
- That the formal WAV pronunciation comparison would not change the choice of Bulbul v3. The user's live impression was good.

## Next steps

1. Phase 3: recommendation rules (including the edge cases in plan §9: zero averages, MOQ rounding, reported shelf stock), call briefs, and a scheduler with eligibility (DNC, suppression, calling window, language).
