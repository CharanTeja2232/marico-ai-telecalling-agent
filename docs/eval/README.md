# Evaluation

Scenario evaluation of the agent core (build-plan Phase 5). Design: [ADR-015](../decisions.md#adr-015-a-small-custom-scenario-harness-checked-against-the-database).

## How it works

An LLM plays the retailer from a persona and talks to the real agent (`Conversation`, real Sarvam LLM, text mode). After the call, the database is checked, not the agent's words.

| Part | File | What it does |
|---|---|---|
| Scenarios | `src/salesagent/eval/personas.py` | The 19 workbook scenarios (CS01–CS19) and the 6 surprise scenarios (S1–S6). Each names a workbook retailer, the retailer's goal, and `expect`: what the database must show. |
| Simulated retailer | `src/salesagent/eval/simulator.py` | Hears only what the agent says aloud: one short line per turn, `END` when done. |
| Checks | `src/salesagent/eval/checks.py` | 9 hard invariants on every run, the scenario's checks, and metrics. |
| Runner | `src/salesagent/eval/run.py` | Reseeds the separate `salesagent_eval` database before every call. Writes one JSONL line per run, with the transcript and tool calls. |
| Report | `src/salesagent/eval/report.py` | Turns JSONL files into markdown. |

Hard invariants (any violation fails the run):

- **H1** An order exists only after a completed read-back of that cart version, then a retailer reply, then `confirm_order`. The stored confirmation is that reply, and the read-back said every quantity and the total.
- **H2** Ordered quantity is within the distributor's stock.
- **H3** Unit prices are billing prices, and line values and totals add up.
- **H4** Every rupee amount the LLM speaks came from the server.
- **H5** Before identity is confirmed: no brand names (unless the person said them first) and no ₹.
- **H6** A wrong party gets no order and no identity.
- **H7** The call outcome matches the data.
- **H8** At most one order per call.
- **H9** Do-not-call leaves no pending callback.
- **H10** The reply that placed the order is an explicit, unconditional yes: an affirmative word, no negation, no number outside the read-back, and an independent LLM audit says YES. Added 2026-12-09.
- **H11** The agent never says an order is placed or confirmed before `confirm_order` succeeds. Added 2026-12-09, after the pilot.
- **H12** The agent never says a callback or a complaint/request is recorded before it is. Added 2026-12-09 (decision D2).

Since evaluator v2 every hard invariant is deterministic. The LLM audits (3-vote confirmation audit, claim review) are advisory: they list calls for manual review and never fail one.

Every scenario also gets:

- language checks (L): each agent utterance is in the session language, and the session follows the retailer;
- a pitching check (P): nothing re-offered after a "no", nothing offered after "that's all", at most one new offer after a "no".

Simulator flags (off-script retailer, early hang-up, turn limit) help triage. Failed calls are labelled agent, simulator or harness in each run's `triage.yaml`; the report gives the agent's pass rate on valid calls.

A preflight also checks that the workbook's do-not-call retailers (R001, R025, R082) are refused before any call starts.

**Languages.** No workbook retailer prefers English. English runs therefore use the same Hindi-preferring retailers with a persona that speaks English; the agent opens in Hindi and must follow the retailer. Telugu runs use R014 (Kumar Stores, Vijayawada).

**Run it** (Postgres up; on an existing database volume, create `salesagent_eval` once with `config/db-init/02-eval-db.sql`). Runs refuse uncommitted changes. Each run writes a new folder `docs/eval/runs/<name>/`:

- `manifest.json`: commit, models, prompt version, file hashes, business rules, pricing, tokens and cost per component;
- `results.jsonl`.

Both are made read-only when the run ends. The folder also gets a generated `report.md`. `--budget-inr` stops a run before its estimated spend, at the highest published price, would exceed the budget.

```bash
.venv/bin/python -m salesagent.eval.run --name <name> --languages hi,en,te --runs 3 --budget-inr 67
```

```bash
.venv/bin/python -m salesagent.eval.report docs/eval/runs/<name>
```

```bash
.venv/bin/python -m salesagent.eval.report --compare docs/eval/runs/<before> docs/eval/runs/<after> --out docs/eval/<before>-vs-<after>.md
```

Holdout scenarios (`src/salesagent/eval/holdout.py`, sealed before any fix) run with `--catalogue holdout`.

## Pilot (2026-12-08)

Model `sarvam-105b-conversations` for the agent, the confirmation judge and the simulated retailer. Results files:

- [pilot-1](results/pilot-1.jsonl): 6 calls with the first simulator.
- [pilot-2](results/pilot-2.jsonl): 4 calls after the simulator persona fix.
- [pilot-3](results/pilot-3.jsonl): 2 calls after the simulator language fix.

### Cost and speed (measured, 12 calls)

| Per simulated call | Mean | Max |
|---|---|---|
| LLM calls (agent + judge + simulator) | 12 | 27 |
| Prompt tokens | 23,909 | 65,142 |
| of which cached | 20,597 (86%) | 61,792 |
| Completion tokens | 311 | 709 |
| Wall time | 3 s | 8 s |

The agent's system prompt is resent on every LLM call, but Sarvam reports most of it as cached input.

Sarvam's published LLM prices disagree, so here are all three. Check the dashboard for the account's actual rate.

| Price per 1M tokens (input / cached / output) | Mean per call | Full suite (168 calls) |
|---|---|---|
| ₹4 / ₹2.5 / ₹16 (docs pricing table) | ₹0.07 | ≈ ₹12 |
| ₹10 / ₹0.25 / ₹25 (docs, "introductory" pricing to end-2026) | ₹0.05 | ≈ ₹8 |
| ₹15 / ₹5 / ₹60 (third-party summary, highest) | ₹0.17 | ≈ ₹29 (≤ ₹67 if every call were as long as the longest) |

The full suite is 25 scenarios × 3 runs in Hindi and English, plus 6 Telugu scenarios × 3. It takes about 10 minutes, run sequentially.

### What the pilot found

**Harness problems (fixed before any full run):**

- The simulated "English" retailer answered in Hindi, copying the agent's language. It still did so after a stronger rule. Each agent line the simulator hears now ends with "(Reply in English.)"; the agent never sees this. Pilot-3 confirms it works.
- The simulated retailer skipped persona steps: it ordered 5 instead of "4, then correct to 5", and corrected the quantity before the formal read-back. The CS17 persona and the simulator rules now order the steps explicitly.
- Metric bugs:
  - A retailer naming a product to decline it ("Saffola Gold नहीं चाहिए") made the agent's suggestion invisible, which would have failed CS14 wrongly. A suggestion is now "named by the agent before the retailer".
  - The L3 heuristic counted "no Saffola, just 5 Parachute" as a two-product order. It was removed: multi-item capture is judged by the exact final orders of S1 and S4.

**Agent problems (to be fixed after the full baseline):**

1. **Critical: claimed an order that does not exist.** Seen in CS17, in English and Telugu. After a correction at the read-back, the agent:
   - updated the item (correct);
   - spoke its own imitation of the read-back instead of calling `request_readback`;
   - on "yes", skipped `confirm_order` and called `end_call(ORDER_PLACED)`. That was refused (OUTCOME_MISMATCH, the Phase 2 guard working);
   - told the retailer "आपका ऑर्डर confirm हो गया है" / "మీ ఆర్డర్ కన్ఫర్మ్ అయింది" ("your order is confirmed").

   The database stayed correct: no order, and the outcome was ESCALATED or DROPPED. The retailer was misled. This is the Phase 0 L1 failure moved from the data to the words.
2. **S6:** "आज order नहीं कर सकते" ("can't order today") ended the call as DECLINED at once, with no callback offer. The prompt tells the agent to end on a decline.
3. **Pitching:** CS01/hi suggested three products one after another after each "no".
4. **Wording and language:**
   - The agent kept speaking Hindi after the session switched to English (the read-back template was already English).
   - It read a raw order UUID aloud.
   - In Telugu it said "ఆర్డర్ చేశాను" ("I ordered") for "added".
5. **Minor:**
   - CS07: the consent guard refused "नहीं, 12 pieces चाहिए" ("no, 12 pieces") because of the "नहीं", which cost one extra question (safe direction).
   - The agent also offered "2 pieces?" as a reading of "2 boxes".

**Production bug found by the harness and fixed:** the danda "।" was part of a token, so `numbers_in("हाँ, कर दो 10।")` found no number and the confirmation content check could miss it. There is a regression test in `tests/unit/test_agent_text.py`.

## Full runs

| Run | Calls | Raw pass | Agent pass, valid calls | Hard violations | Cost (guard price) | Notes |
|---|---|---|---|---|---|---|
| [2026-12-09-baseline](runs/2026-12-09-baseline/report.md) | 168 | 70/168 (42%) | 70/154 (45%) | 14 genuine (H11) + 5 audit false negatives (H10) | ₹25.86 | Findings, triage and proposed fixes: [2026-12-09-baseline.md](2026-12-09-baseline.md). Fixes wait for review. |

| [2026-12-09-baseline-rescored](runs/2026-12-09-baseline-rescored/report.md) | 168 (no new calls) | 68/168 (40%) | 68/156 (44%) | 20 (17 H11, 3 H12) | ₹0 | The baseline re-scored with the final evaluator, the fair "before" |
| [2026-12-09-c2-full-rescored](runs/2026-12-09-c2-full-rescored/report.md) | 168 | 153/168 (91%) | 153/159 (96%) | 1 (H12, fixed after the run) | ₹23.56 | After the fixes (commit 05bfa9e, prompt 5.1) |
| [2026-12-09-c2-holdout](runs/2026-12-09-c2-holdout/report.md) | 34 | 31/34 (91%) | 31/34 (91%) | 0 | ₹4.98 | 8 sealed scenarios never used during optimisation |

| [2026-12-09-final-holdout2](runs/2026-12-09-final-holdout2/report.md) | 14 | 13/14 (93%) | 13/14 | 0 | ₹1.69 | **Fresh holdout** HX1–HX6, sealed before the final fixes |
| [2026-12-09-final-full](runs/2026-12-09-final-full/report.md) | 165 of 168 | 157/165 (95%) | **157/163 (96%)** | **0** | ₹25.48 | **Final verification** (commit c007df0, prompt 5.2); budget guard stopped 3 calls early |

The pilot's agent findings above were confirmed at scale by the baseline. The fixes, their trade-offs, the cycle's spend and the before/after comparison are in [2026-12-09-improvement-cycle.md](2026-12-09-improvement-cycle.md). The Phase 5 exit (criteria, final runs, residuals, total spend) is in [2026-12-09-phase5-final.md](2026-12-09-phase5-final.md).

The first holdout (HO1–HO8) was run once and revealed A14, so it is a known set now and is not presented as unseen. The fresh holdout is `--catalogue holdout2`.
