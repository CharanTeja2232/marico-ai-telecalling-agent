# Progress

Last updated: 2026-12-09 (final audit; project frozen for submission)

## Current phase

**All phases (0–8) complete. Submission-ready with disclosed limitations:** [submission/FINAL_AUDIT.md](submission/FINAL_AUDIT.md).

- **Phase 6 (voice):** 5 paid calls plus text rehearsals, ₹21.40 of the ₹40 cap. 3 orders placed live (R1 Hindi, S2-en English, S4-te Telugu). Results: [eval/voice-live/results.md](eval/voice-live/results.md).
- **Phase 7:** the FastAPI dashboard (ADR-019).
- **Phase 8:** deliverables B–E in [delivery/](delivery/README.md), plus the submission decks: `submission/solution-presentation.pdf` (5 slides) and `submission/scalability.pdf` (3 slides).
- **Final suite:** 542 passed. Clean clone, install and full suite verified (see the audit, §8).
- **Final audit (2026-12-09):**
  - live call cost reconciled: ₹4.75 speech + LLM against ₹3.32 modelled, so cost is now stated as ₹4.5–5.7 a call;
  - study materials corrected to 80 workers.
- **2026-12-14:** decks revised for a 20-minute interview. The layout is simpler, there are 30–34% fewer words, and the figures are unchanged. Slide-wise notes are in `submission/speaker-notes.md`. No application code changed.
- **Open, by the user's decision only:** 1–2 paid calls would close the live gaps (read-back barge-in, "half litre"). 3 demo calls remain admissible under the reserve.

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

- **Phase 3: recommendations, briefs, scheduler** (2026-12-08):
  - `recommend/rules.py`: pure functions:
    - days of cover and the due rule, with a zero-average fallback to purchase frequency
    - suggested quantity: covers until the next order; capped at 1.5× the biggest recent order; minus reported shelf stock; at least MOQ; at most live stock; "unavailable" when stock is below MOQ
    - trade-up
    - cross-sell: trusts the workbook flag only when history agrees, else uses category adjacency from config
  - `recommend/brief.py`: per-retailer JSON brief (shape in build-plan §4) with a reason on every suggestion, stored in `call_briefs`. CLI: `python -m salesagent.recommend.brief R022` or `--all --store`.
  - `recommend/scheduler.py`: day plan.
    - Hard stops (DNC, suppression) are skipped.
    - Languages without a voice, or not enabled, go to the human queue.
    - AI callbacks keep their agreed time; human callbacks go to the human queue.
    - Retailers with nothing due are skipped.
    - The rest are ordered by window, then by value of due items.
  - `languages.py` is shared by the scheduler and the quality report.
  - Day plan for 2026-11-20: 38 AI calls (Hindi and Telugu: 4 / 15 / 8 / 11 across the four windows), 59 for people (54 language not enabled, 5 Assamese with no voice), 3 skipped (DNC).
  - Finding: pitched baskets often far exceed the workbook's "typical order value" (R022: 6.6×). The brief reports `pitch_vs_typical`; the agent should offer, not press (build-plan §4).
  - Tests: **111 passing**; lint clean. Every Phase 3 acceptance check has a test:
    - thresholds and enabled languages come from config (proved by modifying the YAML)
    - reasons on all suggestions; none above stock; at most 3 pitched
    - golden R022 / R064 / R001 / Guwahati
    - the four §9 edge cases
    - 100 briefs stored
  - Also tested: callbacks in the day plan, suppressed contacts skipped.
- **Phase 3 review** (2026-12-08): 6 bugs, each reproduced against the test database before fixing.
  - **High:**
    - T1: trade-up compared pack sizes across units ("1 litre" stored as 1 vs "500 ml" as 500), so 18 of 100 real briefs offered a *smaller* pack and real trade-ups were missed. Packs are now compared in ml/g.
    - T2: orders taken by the agent didn't feed back, so the same items were re-pitched and the retailer re-planned the same day. Briefs now treat committed orders as the latest purchase (`placed_through_agent`), and the scheduler skips `ORDERED_TODAY`.
    - T6: `started_at` and `confirmed_at` used the database's wall clock while `ended_at` used business time, so a call "ended before it started". `start_session` and `commit_order` now take business `now`.
  - **Medium:**
    - T3: `max_attempts_per_day` was configured but unused. The scheduler now counts today's attempts; callbacks the retailer asked for are exempt.
    - T4: a do-not-call didn't cancel booked callbacks. A confirmed DNC now cancels them, and the scheduler drops DNC retailers from the human queue too. Callback status is a constrained set.
  - **Low:** T5: an unknown retailer crashed; now `UNKNOWN_RETAILER`, and the CLI exits with code 2.
  - Evidence:
    - The independent repro script went from 6 BUG to all ok.
    - The two regression tests that don't depend on the new signatures fail on the old code.
    - The others call the new `now=` signatures, so on the old code they error rather than fail. That is recorded here rather than claimed as proof.
  - **Suite: 119 passing.** Day plan unchanged: 38 AI calls, 59 for people, 3 skipped.

- **Phase 4: agent core in text mode** (2026-12-08):
  - `src/salesagent/agent/`, framework-free (no Pipecat imports):
    - `stages.py`, `state.py` (saved to `call_sessions.state` every turn, optimistic version)
    - `tools.py`: 10 tools over the domain services; one DB transaction per call; refusals as codes
    - `prompts.py`: rebuilt every LLM call; VERIFY sees only the shop; the order note has server totals
    - `templates.py` + `config/languages.yaml`: opening, read-back, closing, unit words, confirmation words for hi/en/te
    - `confirmation.py`: words + content + a tool-less meaning classifier
    - `numbers.py`: digits and number words, with ambiguous words like "दो" counted only before a unit
    - `language.py`: session policy; short and brand-only turns don't vote
    - `llm.py`: provider adapter with retry and backoff
    - `conversation.py`: the turn loop, with events and state saved per turn
    - `cli.py`: a terminal retailer, live or scripted
  - **New safeguard (consent to each item):** a new line needs the retailer's own words. Added after a real-LLM run added Oats nobody asked for. Product spellings are in `config/product_aliases.yaml`.
  - Fixed during the phase:
    - unit spelling variants ("5 litre pack") were wrongly refused
    - order validation now runs before reconfirmation, so the agent never asks "50, really?" and then says only 11 are in stock
    - `end_call` records the outcome the domain recorded
    - YAML `yes`/`no` were parsed as booleans, now quoted and checked
  - **Acceptance:**
    - Deterministic tests with a scripted fake LLM (all pass):
      - stage gating
      - no account data before identity
      - a change after the read-back invalidates it
      - confirm refused without a completed read-back, with a stale version, when it comes in the same LLM response as the read-back, or when any one check disagrees (including "हाँ लेकिन 20")
      - an unusual quantity is accepted only after the retailer restates it
      - no second order from a second confirm
      - L1: re-read in CONFIRM, and no `ORDER_PLACED` without an order
      - L4: brand-only turns don't switch language
      - L5: "place करो" and "Play చేసేసేయండి" accepted
      - L7: totals in the order note
      - unverified DNC suppresses the contact
      - wrong party ends with nothing disclosed
      - events persisted
    - Real Sarvam LLM: scripted calls placed correct orders, Hindi R022 ₹3,632 and English R023 ₹2,168 (with an explicit switch to English), twice each.
    - L3 (one tool call per product) and L9 (case wording) are prompt rules; Phase 5 measures them.
  - Known behaviour to measure in Phase 5: the agent sometimes re-suggests an item the retailer ignored, despite the prompt rule. The consent guard has not yet been triggered by the real model; it is proven by deterministic tests.
  - **Suite: 181 passing**; lint clean.
- **Phase 4 review** (2026-12-08): 7 bugs, each reproduced before fixing, plus an 8th found while verifying the fixes.
  - **High:**
    - P1: the meaning check searched the model's text for a verdict, so "Not CONFIRM. This is a CHANGE." counted as CONFIRM. It now requires exactly one verdict word and fails closed; a classifier error is UNCLEAR.
    - P2: confirmation words came from the session language plus English only, so "yes yes, नहीं रुको" passed in an English session. All configured languages now count, and a negation in any of them blocks.
    - P3: a non-domain error inside a tool crashed the turn (dead air, state unsaved). It is now `INTERNAL_ERROR`, logged, and the turn completes.
  - **Medium:**
    - P4: booking a callback mid-order moved the call to CLOSE and stranded the order. Now CLOSE happens only with an empty cart.
    - P5: a tool-call loop ended in silence. A fallback line ("could you say that again?") is now said in the session language.
  - **Low:**
    - P6: "2.5" was truncated to 2 and passed the number check. Decimals are now kept.
    - P7: blank turns called the LLM. They are now ignored.
  - **Found while verifying (P8):** a real-LLM run sent the pack size as the unit (`unit: "500 ml"` for "3 pieces of Parachute 500 ml") and the line was refused. The pack size in the unit field now means units; other measures still ask.
  - Evidence:
    - Against the old code, the 13 new bug cases fail and the 5 control cases pass.
    - The independent repro script went from 12 BUG lines to all ok.
    - Real Sarvam LLM: Hindi ₹3,632 and English ₹2,168, twice each after the fixes.
  - Limitation noted: a *scripted* retailer can't object to a wrong read-back (it confirmed an incomplete order in the P8 run). The Phase 5 LLM-played retailer will react to what it hears.
  - **Suite: 203 passing.**

## In progress

- **Deadline mode (user, 2026-12-09; submission 10 December):** finish the live voice calls within ₹40, Phase 7, Phase 8, the cross-check and the README. Fix only business-critical bugs and submission blockers. The interview study guide is written in parallel by a separate session (`docs/interview/CORE_STUDY_GUIDE.md`).
  - **Phase 7 done (minimal, ADR-019):** `salesagent.api.main`, FastAPI and one static page at http://localhost:8000.
    - Shows the day plan, call briefs, a live transcript (template vs LLM), stage and language, tool and voice trace, cart, order with its OMS payload, cases and callbacks, and spend.
    - A text-call fallback, metered into the spend ledger and gate.
  - **Phase 8 docs done:** `docs/delivery/` holds:
    - B: architecture and scaling. About 4,000 lines at the 17–19h peak for 5 lakh outlets a day, and about ₹4.5 per connected call at list prices.
    - C: business logic.
    - D: impact, assumption-labelled.
    - E: roadmap.
    - A cross-check of every requirement in the brief, and the demo walkthrough.
    - The README is rewritten for submission.
  - **Live voice:** reduced to A0, then S2-en, S4-te and S3-hi as the gate permits, with ₹12 kept for the demo.
    - Call 1 (A0) ran 2026-12-09: unscripted, it ended DROPPED at the character limit with no order. It cost ₹6.23, with latency p50 1.15 s and p95 2.31 s. It found a business-critical bug, now fixed (`_answers_offer`).
    - **Live validation complete:** R1 ORDER_PLACED (fix 1 validated live); S2-en passed after an STT identity miss; S4-te passed in Telugu. ₹21.40 spent, 3 demo calls admissible.
    - Barge-in: offline only. S1, S3, S5, S6: text-tested. See [eval/voice-live/results.md](eval/voice-live/results.md).


- **Phase 6: voice** (2026-12-09):
  - **Pre-work, approved by the user:**
    - The pitch guard tracks offers across sentences (`_guard_offers`). 9 regression tests use the exact sentences of the four A10 calls, plus negatives.
    - The HX5 fix has a replay regression test. It is not presented as an unseen test.
    - The measured Phase 5 run folders were verified unchanged.
    - ADR-018 is recorded and the architecture diagrams are updated.
  - **Bridge, `voice/bridge.py`:**
    - Jobs run one at a time in a worker thread: turns, playback reports and the hang-up. Turns that queue up are merged.
    - A reply waits while the retailer is talking.
    - Each Say gets its own `TTSSpeakFrame`. The opening and the closing cannot be interrupted, and the pipeline ends after the closing has played.
    - Echo of the bot's own words (L2) is dropped, and so are duplicate turns and repeated final transcripts. Whatever they cut off is said again, once.
    - A disconnect drops unanswered turns, then hangs up.
  - **Core:**
    - `Say.readback` tags the read-back.
    - `readback_played(key, completed)` changes only the read-back it names.
    - `hang_up()` logs open requests and ends the call as DROPPED.
    - Every turn records where its time went.
  - **Pipeline and report:**
    - `voice/pipeline.py`: SmallWebRTC, Saaras v4 codemix with keyterms, the user aggregator for VAD and Smart Turn (`stop_secs` 1.2 s), the bridge, Bulbul v3. There is no Pipecat LLM service.
    - `voice/report.py`: p50 and p95 per stage, from per-turn `latency` events.
  - **Parity, controlled:** 7 scripts are identical in text and voice (words, tools, database). A barge-in on the read-back blocks the order until it is heard in full.
  - **Suite: 489 passing** (453 before the ₹40 re-plan). Bridge tests use real Pipecat frames with a fake TTS and output that play silence in real time; they were stable across 3 reruns.
  - **Paid validation re-planned to a ₹40 cap** (₹45 left, ₹5 buffer). The plan is 8 calls: bring-up, S1–S6 two per language, and a reserve; planned spend is about ₹25.
    - `voice/meter.py`: a pessimistic meter (STT for the whole connection, every TTS character, highest LLM price), a gate that refuses any call that could cross ₹40, per-call limits of 150 s and 1,200 characters (the reply in progress finishes; then hang-up), and a ledger with dashboard reconciliation.
    - `voice/live_matrix.py` holds the scripts. `voice/scorecard.py` scores each call from the database with no LLM: H1–H12, scenario checks, voice checks, STT word error rate and numbers, STT language, interruptions, latency, cost.
    - Offline rehearsal: all 7 scripts pass through the core and the voice pipeline. The A0 barge-in is proven, and so is the early-yes race.
    - Recorded transcripts: 13 Phase 5 real-LLM calls of S1–S6 replay identically in text and voice.
  - **After approval (2026-12-09):**
    - **Worst case re-audited to ₹10.53 per call.** It now covers what is in flight (the reply finishing plus one replay; largest Phase 5 reply 374 characters), TTS resends, LLM retries, per-second rounding and 18% GST. The meter applies GST too.
    - The audit found and fixed one gap: a turn queued before a limit tripped would still have run. Now it doesn't (tested).
    - **Replay discrepancies documented** ([eval/voice-live/replay-notes.md](eval/voice-live/replay-notes.md)). S1/en and S4/hi drifted by one turn: the output guard's correction round didn't recur on already-cleaned text. The replay now puts back the removed text, and all 13 reproduce their recorded outcome. The Phase 5 files are unchanged.
    - **Real-LLM text rehearsal, ₹1.39:** 7/7 pass.
      - S4-te first failed on the script, not on safety: the LLM asked "shall I read it out?" first, and the lines ran out after the read-back.
      - Fix: an optional confirmation line, plus scorecard alignment of turns to script lines by content. The re-run passed.
      - No business-critical failure.
    - **The real entry point (`run_bot`) runs end to end offline** with fakes for Sarvam and the LLM: gate, opening, hang-up, ledger row, and the gate refusing a call over the cap.
  - **Not measured yet (needs paid runs):**
    - all latency figures;
    - turn-stop tuning;
    - echo with speakers;
    - STT language lock and keyterms (L4, L8);
    - the live test of the six scenarios.

    The filler (item 4) is deferred until latency is measured.

- **Phase 5 exit** (2026-12-09, user-approved A14 and DNC-edge fixes; final verification within the ₹67 cycle cap):
  - Fresh holdout HX1–HX6, sealed before the fixes (`376086b`).
  - A14 request ledger (ADR-017): requests are noticed with strict hi/en/te phrase pairs; no closing path ends the call while one is open; on a second attempt the backend logs it itself.
  - DNC context: permanent opt-outs are honoured at once; a soft decline about calling declines only the callback; a bare "again" is explicit unless it answers our offer; anything else is clarified once.
  - 37 new deterministic tests. **Suite: 406 passing.**
  - Fresh holdout: 13/14, 0 hard violations. Its one miss (a DNC edge in HX5/te) was fixed afterwards and is not re-run as unseen.
  - Final full suite (`c007df0`, prompt 5.2): 157/165 (stopped 3 calls early by the budget guard). **96.3% on valid calls**, 0 hard violations, 0 false consequential acknowledgements.
  - Residuals: 4 pushy-pitching calls (the guard works per sentence; a fix is proposed); 2 failed language rewrites (D4 fallback).
  - Spend: ₹66.43 of ₹67 at the highest published price.

- **Phase 5 improvement cycle** (2026-12-09, approved fixes F1–F10, E1–E6, M1–M2; decisions D1–D4; ₹67 cap):
  - Agent (ADR-016):
    - the backend says every consequential outcome from templates: order placed (the call ends), callback with its time, person, complaint, do-not-call;
    - LLM text with failed or template-speaking tools is not spoken;
    - read-back forced on attempts to commit or close without one;
    - an output guard for unbacked claims;
    - callbacks go to the AI;
    - a decline gate with one callback offer;
    - contextual confirmation and a loop breaker;
    - PACK/QUANTITY_NOT_STATED, which accept clarification answers;
    - D1 do-not-call clarification;
    - D3 pitch cap and decline tracking, enforced on output;
    - D4 one language rewrite with measured latency.

    Prompt 5.1. 30 agent regression tests replay the failing transcripts, plus evaluator unit tests. **Suite: 355 passing.**
  - Evaluator v2:
    - deterministic hard invariants, including the new H12;
    - advisory 3-vote audits;
    - D3 pitching;
    - backend read-backs recognised;
    - raw events saved;
    - `rescore` for saved runs.

    Simulator: language schedules; answers questions before hanging up.
  - Results, everything scored by the final evaluator:
    - Baseline re-scored: 68/168 (44% on valid calls), 20 hard violations.
    - Full run: 153/168 (**96% on valid calls**; Hindi 93%, English 89%, Telugu 89% raw), 1 hard violation (fixed after the run, verified in R4).
    - Sealed holdout: 31/34 (91%), 0 hard violations.
  - Spend: ₹39.26 at the highest published price (₹9.42–16.32 at the docs prices), under the ₹67 cap.
  - Counts reconciled: false order claims 14 → 15 → 17; the "4 harness" were harness-only calls, while harness defects touched 12.
  - Open for review:
    - A14 (the holdout found it): a complaint plus a person request in one turn loses the person request. A fix is proposed, not applied, to keep the holdout clean.
    - A D1 edge: "no need to call again" said in reply to our callback offer.

- **Phase 5: scenario harness** (2026-12-08; history). Details and pilot findings: [eval/README.md](eval/README.md). Design: ADR-015.
  - Built in `src/salesagent/eval/`:
    - 25 scenarios (CS01–CS19, S1–S6), each with a workbook retailer, a persona and database expectations;
    - an LLM-played retailer that hears only the agent's spoken words;
    - 9 hard invariants;
    - scenario checks and metrics;
    - a runner that reseeds a separate `salesagent_eval` database before each call;
    - a markdown report.
  - LLM usage metering: `LLMResponse.usage` and `MeteredClient` count calls, tokens (including cached) and time.
  - Harness tests with scripted LLMs show a correct agent passes, and that guessed units, unended calls, invented prices and pre-identity disclosure are caught.
  - **Bug found and fixed:** the danda "।" hid a sentence-final number from `numbers_in`. Regression test added.
  - Pilot: 12 real calls.
    - Cost per simulated call: about 12 LLM calls and 24k prompt tokens, 86% cached; ₹0.05–0.17. Full suite of 168 calls: ≈ ₹8–29, about 10 minutes.
    - Simulator and metric problems found and fixed.
    - Agent problems recorded, to fix after the baseline:
      - **critical:** told the retailer "order confirmed" when `confirm_order` was never called; the database guard held;
      - no callback offer on "not today";
      - three pitches in a row;
      - Hindi text after a switch to English;
      - an order UUID read aloud.
  - **Suite: 272 passing**; lint clean.
- **Phase 5 baseline** (2026-12-09, at the user's request: harness additions first, then the full suite):
  - Harness additions:
    - H10: an explicit yes, re-verified by an independent audit;
    - H11: no verbal "order placed" before it is;
    - language and pitching checks;
    - simulator flags and triage categories;
    - run manifest (commit, model, prompt version, hashes, config, tokens, cost per component);
    - write-once read-only run folders;
    - budget guard at the highest published price;
    - compare mode;
    - `PROMPT_VERSION`.

    A **sealed holdout set** (8 scenarios) was committed before triage (`d006d59`). Suite: 316 tests passing; lint clean.
  - Baseline: 168 calls at commit `7aa227b`.
    - Raw pass 70/168 (42%). Agent pass on valid calls 70/154 (45%): Hindi 74%, English 19%, Telugu 33%.
    - Cost ₹25.86 at the highest published price (₹5.81–10.92 at the docs prices), under the ₹67 cap. One rate-limited call was re-run in a supplement and passed.
  - Triage of the 98 failures: agent 84, simulator 10, harness 4.
    - Top agent causes:
      - A2, Hindi in English sessions: 50 calls (40 fail on this alone);
      - A1, the agent said the order was placed before it was: 14 calls, 3 of them with no order at all (**critical**);
      - A3, human-assigned callbacks: 14;
      - A4, no callback offer on "not today": 4;
      - A9, a real Telugu yes refused 10 times, losing the order (**critical**).
    - Data-side invariants (stock, prices, read-back, disclosure, do-not-call) held in all 168 calls.
    - The H10 audit proved unreliable (NO 5/10 on an identical clear yes), so its 5 violations are harness faults.
  - Proposed: 10 agent fixes (backend-controlled order outcome, language check and retry, callback assignee out of the LLM, decline gate, pack and quantity guards, confirmation-loop breaker, decline tracking, consent-guard friction), 6 harness fixes and 2 simulator fixes, plus decisions D1–D4.

## Blockers

None. After a reboot: `colima start`, then `docker compose up -d`.

## Repository

Git repository initialised on 2026-12-08 (branch `main`, no remote). The challenge inputs (PDF, workbook, CSV) are deliberately left untracked until the user decides whether they belong in version control.

## Assumptions not yet verified

- Sarvam rate limits and concurrency for this account (one 429 seen in Phase 0; none in 12 sequential Phase 5 pilot calls).
- Sarvam's LLM price for this account: published figures disagree (₹4–15 per 1M input tokens), so Phase 5 cost estimates give a range.
- Whether the one-word "Parachute" transcripts come from echo or from keyterm biasing (Phase 6).
- That the formal WAV pronunciation comparison would not change the choice of Bulbul v3. The user's live impression was good.

## Next steps

1. Live call A0-hi (bring-up): the user speaks, I score it, and the user reads the dashboard balance. A0's results go to the user before the other calls.
2. S1–S6, then R1 only for a business-critical regression.
3. Write up the live results honestly, with the sample's limits, and close Phase 6.
