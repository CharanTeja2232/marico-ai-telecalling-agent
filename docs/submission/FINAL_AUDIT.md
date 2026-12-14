# Final submission-readiness audit

**Date:** 2026-12-09. **Repository:** https://github.com/CharanTeja2232/marico-ai-telecalling-agent (public; `main`).

**Scope:**

- the challenge brief (`Marico_Candidate_Challenge`, Parts A–G) and the submission guidelines;
- the code in `src/`, the tests in `tests/`, the evaluation artifacts in `docs/eval/`, and the live voice ledger and results;
- both slide PDFs, the README and the study materials.

No paid API calls were made during the audit.

**Status words used throughout:**

| Word | Meaning |
|---|---|
| **Live-validated** | Shown in a real voice call |
| **Simulation-tested** | Passed the LLM-played-retailer suite (165 calls) |
| **Offline-tested** | Deterministic tests with fakes or a scripted LLM |
| **Mocked** | Stands in for a production system |
| **Proposed** | Designed, not built |

## 1. Executive summary

**Verdict: READY WITH LIMITATIONS.** No P0 blockers remain. Approved by the user on 2026-12-09; development is frozen at this version.

**What the prototype is.** A working AI voice agent. It:

- calls a retailer in Hindi, English or Telugu and confirms identity before disclosing anything;
- recommends due products from purchase history, with live stock and billing prices;
- understands colloquial quantities and packs;
- reads the order back and places it only on an explicit yes, writing a structured order to an idempotent OMS outbox;
- handles callbacks, complaints, escalation and do-not-call.

**The evidence:**

- **Automated tests:** 542 passing.
- **Simulation:** 96.3% of valid calls pass (157/163), with 0 hard-invariant violations; the baseline was 44% with 20 violations.
- **Fresh holdout:** 13/14.
- **Live voice:** 3 orders placed in Hindi, English and Telugu, over 5 paid calls.

**The limitations, disclosed in the slides and docs:**

- a small live sample;
- the read-back barge-in and the "half litre" fix were not exercised live;
- 4 of the 6 surprise scenarios are simulation- and text-tested only;
- live p95 latency of 2.77 s is above the 2.5 s target;
- the OMS and telephony are mocked or simulated.

**Fixed during the audit (P1):**

- the cost projection was optimistic against the live calls; it is now a range;
- the study materials had a stale worker count;
- two dependencies were undeclared;
- test counts were inconsistent across documents.

## 2. Final test results

| Check | Result |
|---|---|
| Full suite, development environment | **542 passed, 0 failed** (4 min 11 s), 2026-12-09 |
| Clean environment: fresh clone from GitHub, `pip install -e ".[dev,voice]"`, `.env.example`, ingest, full suite | **542 passed, 0 failed** (4 min 13 s); see §8 |
| Lint (`ruff check src tests`) | Clean |
| Live-call fix 1 (a quantity answers a pitch) | 6 regression tests in `tests/integration/test_agent_fixes.py` (`test_a_quantity_in_reply_to_a_single_product_offer_adds_it` plus 5 ambiguity cases). **Live-validated in R1** |
| Live-call fix 2 ("half litre" is 500 ml) | 29 tests in `tests/unit/test_packs.py`, all passing: half liter / half a litre / 0.5 L / .5 ltr / 1/2 / ½ / आधा / aadha / adha / అర / ara, scale equivalence, no bare-fraction packs. Plus the agent-level regressions in `test_agent_fixes.py` (re-run in the audit: 40 offer, pack, quantity and half-litre tests, all passing) and the real-LLM R1 text rehearsal (passed, ₹0.29). **Not exercised live** |

## 3. Evaluation evidence, recomputed from the artifacts

| Claim | Recomputed from | Result |
|---|---|---|
| Baseline 44% of valid calls, 20 hard violations | `docs/eval/runs/2026-12-09-baseline-rescored/results.jsonl` | 68/156 valid = 43.6%; 20 ✓ |
| Final 96.3% of valid calls, 0 hard violations | `runs/2026-12-09-final-full` | 165 run of 168 planned (budget guard), 157 passed, 163 valid → 96.3%; 0 ✓ |
| Fresh holdout 13/14 | `runs/2026-12-09-final-holdout2` | 14 calls, 13 passed, 0 hard violations ✓ |
| Surprise scenarios, simulated | `final-full` per scenario | S1 6/6, S2 6/6, S3 6/6, S4 5/6, S5 6/6, S6 6/6 ✓ |
| Live outcomes | `docs/eval/voice-live/results.jsonl`, `ledger.jsonl` | R1 ₹1,640 (P007 × 2); S2-en ₹1,560 (P008 × 10); S4-te ₹1,368 (P004 × 8, P005 × 6); A0 DROPPED at the character limit; S2-en #1 WRONG_PARTY ✓ |
| Live latency | 31 turns, 30 reached audio | Speech end → first meaningful audio p50 1,130 ms, p95 2,765 ms ✓ |
| Live spend | `ledger.jsonl` | ₹21.40 total = 5 calls ₹19.72 + text rehearsals ₹1.68 ✓; 3 demo calls still admissible |
| Capacity and cost | `scripts/capacity.py` | ~3,100 peak lines / 4,000 design; 80 workers (assumed 50 each); ~250 LLM requests/s; ~8 orders/s; ₹4.50 per call simulation-based, **₹5.66 live-calibrated**; ₹18.8–23.5 lakh a day ✓ |

**Reproducibility:**

- The simulated and live numbers recompute exactly from committed artifacts.
- Re-running the simulated suite or a live call needs Sarvam credit, and LLM and STT outputs vary run to run.
- The run folders record commit, model, prompt version and cost.

## 4. Requirement traceability matrix

Key to the "Blocks?" column: **No** = not a blocker.

### 4.1 Agent abilities (brief Part B, 1–12)

| # | Requirement | Status | Where (file / function) | Evidence | Remaining gap | Blocks? |
|---|---|---|---|---|---|---|
| 1 | Initiate an outbound conversation | Implemented; live-validated (browser) | `recommend/scheduler.plan_day`; `templates.opening`; `voice/pipeline.run_bot` | 5 live calls; scheduler tests | No automated dialer: a call is launched per retailer from the CLI. Telephony proposed | No (P2) |
| 2 | Identify the retailer, establish context | Live-validated | `tools._confirm_identity`; VERIFY stage; `recommend/brief.build_brief` | H5/H6; `test_wrong_person_ends_without_disclosure`; live S2-en #1 (wrong party, nothing disclosed) | STT misheard shop names twice (P2) | No |
| 3 | Communicate in the preferred language | Live-validated (hi, en, te) | `agent/language.next_language`; `tools._set_language`; `pipeline.tts_language_frame` | L checks; live switch to English and Telugu | 3 languages enabled; others routed to people | No |
| 4 | Understand current stock and replenishment needs | Simulation-tested | `rules.due_reason`; `check_item.reported_shelf_stock` | `test_recommend_rules.py`; briefs tests | — | No |
| 5 | Recommend from purchase history | Live-validated (pitches in R1, S4) | `brief.build_brief` → `pitch` | Recommend tests; live R1 pitch accepted | — | No |
| 6 | Questions on products, pricing, pack sizes | Simulation-tested; live (stock and price answered in A0) | `tools._check_item`; billing prices only | H4 (spoken prices from tools) | — | No |
| 7 | Quantities, including colloquial | Offline- and simulation-tested; live (fix 1) | `agent/numbers.numbers_in`; `catalog.pack_mentions`; `check_unit`; `_answers_offer` | dozen, boxes and number-word tests; 29 pack tests | ".5" read as 5 in the quantity parser (P2) | No |
| 8 | Cross-sell and upsell | Simulation-tested | `rules.cross_sell`, `trade_up`; `Conversation._guard_offers` | 4 rules tests; pitch-cap tests; P checks | — | No |
| 9 | Capture and summarise the order | Live-validated | cart; `tools._request_readback` (template) | 3 live read-backs | — | No |
| 10 | Explicit confirmation before finalising | Live-validated | `tools._confirm_order`, `confirmation.judge_reply`; `readback_played` | H1/H10; 3 live orders after a fully played read-back | **Barge-in voiding a read-back: offline only** (P1, disclosed) | No |
| 11 | Structured order record for the OMS | Implemented; OMS **mocked** | `domain/orders.commit_order` (oms_payload); `domain/oms.process_outbox`; `api/oms_mock` | `test_oms_db.py`; idempotency tests; dashboard shows the order JSON | Outbox worker not run as a standing process, so OMS status stays PENDING in the demo (P2, disclosed) | No |
| 12 | Recognise limits and escalate | Simulation-tested | `agent/requests.py` (ledger); `_hand_over_unconfirmed`; cases and callbacks | A14 and F8 tests; HO7 | — | No |

### 4.2 Functional capabilities (brief §4)

| Capability | Status | Evidence | Gap |
|---|---|---|---|
| Voice interaction | Live-validated (browser WebRTC) | 5 live calls | Telephony proposed |
| Retailer identification | Live | above | — |
| Language adaptation | Live | above | — |
| Personalisation | Live | Briefs; pitches with reasons | — |
| Product discovery | Simulation | `check_item`; SKU enum | — |
| Recommendations | Live | above | — |
| Inventory awareness | Live (S2-en out of stock → substitute) | H2; briefs exclude out-of-stock items | — |
| Order capture | Live | above | — |
| Order validation | Offline and simulation | MOQ, stock, units, reconfirmation tests | — |
| Order confirmation | Live | above | Barge-in offline only |
| Structured output | Implemented; mock OMS | above | — |
| Exception handling | Simulation (callbacks, complaints, escalation, DNC); live (wrong party, limit stop) | 14 callback, 14 case, 16 DNC tests | — |

### 4.3 Data-use principles (brief Part C)

| Principle | Status | Evidence |
|---|---|---|
| Retailer → distributor mapping for stock checks | Implemented | `inventory.available(distributor_id)`; brief |
| Never accept more than available stock | Implemented; H2 at 0 violations | `carts.validate_quantity`; commit re-checks under row locks |
| Billing price for order value | Implemented; H3 | `orders.commit_order` agreed-price re-check |
| Synthetic data, contact identifiers | Workbook included; identity by `contact_id` | `db/ingest.py`; `data-quality.md` |

### 4.4 Surprise scenarios (brief §6)

| Scenario | Simulated (6 calls) | Real-LLM text rehearsal | Live voice |
|---|---|---|---|
| S1 Hindi → English | 6/6 | Pass | Not run (language switch shown live in S2-en) |
| S2 Out of stock | 6/6 | Pass | **Pass** (English) |
| S3 Complaint about the previous order | 6/6 | Pass | Not run |
| S4 Quantity change midway | 5/6 | Pass (after the script fix) | **Pass** (Telugu) |
| S5 "10 boxes" instead of pieces | 6/6 | Pass | Not run |
| S6 Refuses, agrees to a callback | 6/6 | Pass | Not run |

### 4.5 Deliverables and submission guidelines

| Item | Status | File |
|---|---|---|
| A. Working prototype | Done | repository; README; `docs/delivery/demo.md` |
| B. Architecture + roadmap to 5 lakh | Done | `docs/delivery/B-architecture-and-scaling.md`; `docs/architecture.md` |
| C. Business logic | Done | `docs/delivery/C-business-logic.md` |
| D. Business impact | Done (assumption-labelled; cost range after the live reconciliation) | `docs/delivery/D-business-impact.md` |
| E. Future roadmap | Done | `docs/delivery/E-production-roadmap.md` |
| Solution presentation, ≤ 5 slides | Done: 5 slides | `docs/submission/solution-presentation.pdf` |
| Scalability approach, 2–3 slides | Done: 3 slides | `docs/submission/scalability.pdf` |
| GitHub repository | Done: public, in sync | https://github.com/CharanTeja2232/marico-ai-telecalling-agent |

## 5. Implementation audit (Phases 0–8)

**Checked and in order:**

- **Agent architecture:** one tool-calling LLM plus a deterministic stage machine.
- **Tool calling:** 10 typed tools, gated by stage.
- **Recommendation engine:** explainable rules.
- **Multilingual handling:** language policy, set_language, the D4 rewrite.
- **Inventory and pricing:** live checks and the commit re-check.
- **Transactions:** one transaction per order, with row locks.
- **Idempotency:** session id plus cart version; the outbox is keyed.
- **Concurrency:** optimistic `state_version`.
- **Confirmation:** words, meaning and content checks.
- **Exceptions:** callbacks, escalation (ledger, F8) and DNC with suppression review.
- **Voice:** the bridge runs one job queue; read-back completion comes from real playback; echo and duplicates are filtered; hang-up is handled.
- **Spend:** the meter and gate.
- **Dashboard:** in place.

**Scans:**

- No TODOs, stubs or `NotImplementedError` in `src/`.
- No generated files tracked.
- No uncommitted changes.

**Hidden dependencies:**

- `openai` and `uvicorn` were imported but undeclared; they are now in `pyproject.toml` (fixed).
- Runtime also needs Docker or Colima (Postgres), Python 3.12, and Chrome to rebuild the slide PDFs (optional).

**Unsafe assumptions, labelled in the documents:**

- capacity per worker;
- telephony cost;
- conversion rate;
- call length.

**Not exercised end to end:**

- the dashboard's "Start text call" (it would spend LLM credit; its endpoints are smoke-tested);
- the outbox worker against the mock OMS outside tests.

## 6. Known limitations (disclosed)

1. **Small live sample:** 5 calls and 31 turns. p95 is indicative only.
2. **Not live-validated:**
   - the read-back barge-in;
   - "half litre";
   - S1, S3, S5 and S6;
   - echo with speakers;
   - STT language lock and keyterm tuning.
3. **Live p95 of 2.77 s is above the 2.5 s target.** The causes are the Smart Turn 1.2 s fallback and occasional slow TTS first audio.
4. **STT errors seen live:**
   - shop names misheard twice;
   - one brand hallucinated.

   The identity safety check held each time.
5. **Mocked or simulated:**
   - the distributor OMS (the outbox runs only in tests);
   - the DMS, which is a static workbook;
   - telephony, done as browser calls;
   - the retailers in evaluation, played by an LLM.
6. **Languages:** 3 enabled; 54 of 100 workbook retailers go to people.
7. **Commercial figures** are estimates with assumed telephony, conversion and worker capacity. Live calls cost more than simulation: **₹4.5–5.7 per call**.
8. **The simulated pass rate** measures agent logic against scripted personas, not real retailer behaviour.

## 7. Findings

| ID | Priority | Finding | Status |
|---|---|---|---|
| — | **P0** | None | — |
| F1 | P1 | The commercial projection (₹4.5 a call) was optimistic. Live speech plus LLM averaged ₹4.75 without telephony, about ₹5.7 all-in, because the live calls spoke 71% more TTS characters | **Fixed:** a range of ₹4.5–5.7 a call, ₹19–23.5 lakh a day, break-even 14–17%, in `capacity.py`, B, D, slide S3 and the study materials |
| F2 | P1 | Study guide and revision sheet said ~70 voice workers; the correct figure is 80 for 4,000 lines at an assumed 50 each | **Fixed;** PDFs rebuilt |
| F3 | P1 | `openai` and `uvicorn` imported but undeclared (they came only via the voice extra) | **Fixed** in `pyproject.toml` |
| F4 | P1 | Test counts inconsistent across the README, slides and guide (496 / 500+) | **Fixed:** 542 everywhere |
| F18 | P1 | The demo guide said the live calls stay on the dashboard, but `--reseed` drops call history and the database has been reseeded since. It also invited a live barge-in without noting it is offline-proven only. The cost line was a single ₹4.5 figure | **Fixed** in `docs/delivery/demo.md` at freeze: the fallback is the WAVs plus the committed `results.md`, `results.jsonl` and `ledger.jsonl`; barge-in labelled not yet live; cost range |
| F5 | P1 (disclosed) | The read-back barge-in is not live-validated | Proven offline (bridge tests, parity, rehearsals); stated on slide 5 and in the results. Needs one paid call to close |
| F6 | P1 (disclosed) | The "half litre" fix is not live-validated | 29 + 7 offline tests and a real-LLM rehearsal; disclosed |
| F7 | P1 (disclosed) | S1, S3, S5 and S6 have no live voice run | Simulation 6/6 each plus text rehearsal; disclosed |
| F8 | P1 (disclosed) | Live p95 2.77 s is above the 2.5 s target | Disclosed with its causes; tuning is future work |
| F9 | P2 | STT mishears shop names on identity | Per-call keyterms; accept "yes, speaking" |
| F10 | P2 | STT hallucinated a brand (keyterm bias, L8) | Keyterm A/B; noise gating |
| F11 | P2 | The quantity parser reads ".5" as 5 | Known gap noted in the commit and tests |
| F12 | P2 | The outbox worker isn't run as a process in the demo; OMS status stays PENDING | Add a worker process in the pilot |
| F13 | P2 | No automated dialer; calls launched per retailer | Dialer and queue in the production roadmap |
| F14 | P2 | The dashboard text call is not exercised end to end in tests | Smoke-tested endpoints only |
| F15 | P2 | Capacity and worker throughput unverified | Load test before the pilot |
| F16 | P2 | Echo with speakers, STT language lock (L4), filler | Measure in the pilot |
| F17 | P2 | Live recordings are local only (git-ignored for size) | Keep them as the demo fallback; share separately if needed |

## 8. Clean-environment verification

**Method:**

1. A fresh `git clone` of the public repository into an empty folder.
2. A new Python 3.12 virtual environment, then `pip install -e ".[dev,voice]"` exactly as the README says.
3. `cp .env.example .env`, with no API key.
4. Workbook ingestion.
5. The full test suite, against the docker-compose Postgres.

**Result:** passed.

- Clone at commit `0c16965`.
- `pip install` exit 0; workbook ingest exit 0, no API key needed.
- **542 passed, 0 failed** (4 min 13 s), identical to the development environment.

**Prerequisites:** Python 3.12, and Docker or Colima for Postgres on port 5433, per the README.

## 9. Exact submission files

| Submission item | Path |
|---|---|
| Solution presentation, 5 slides | `docs/submission/solution-presentation.pdf` (local: `/Users/charan/Downloads/mereko/docs/submission/solution-presentation.pdf`) |
| Scalability approach, 3 slides | `docs/submission/scalability.pdf` (local: `/Users/charan/Downloads/mereko/docs/submission/scalability.pdf`) |
| GitHub repository | https://github.com/CharanTeja2232/marico-ai-telecalling-agent |

**Supporting documents:**

- `README.md`;
- `docs/delivery/` (deliverables B–E, the cross-check, the demo walkthrough);
- `docs/eval/` (evaluation, including `voice-live/results.md`).

**Personal study materials,** not submission items: `docs/interview/CORE_STUDY_GUIDE.pdf` (32 pages) and `QUICK_REVISION.pdf` (4 pages).

**Visual inspection:**

- All 8 slides were rendered and inspected on 2026-12-09, and again on 2026-12-14 after the interview layout revision: 30–34% fewer words, the same figures, speaker notes in `docs/submission/speaker-notes.md`.
- No clipping or overflow; Devanagari and Telugu render.
- Proposed items are labelled "proposed" or "next" and the mock is labelled "mock".
- Slide S3 was re-inspected after the cost-range change.

## 10. Verdict

**READY WITH LIMITATIONS.**

- Every brief requirement and submission item is met by a working, tested implementation.
- There are no P0 blockers, and the P1 corrections are fixed.
- The remaining P1 items are honestly disclosed limitations of a small, budget-capped live sample. Closing them needs about 1–2 paid calls (the barge-in and half-litre lines). That is the user's decision, with 3 demo calls still within the budget.
