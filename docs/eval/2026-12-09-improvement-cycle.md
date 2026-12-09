# Improvement cycle, 2026-12-09: changes, trade-offs, costs and before/after results

This follows the reviewed baseline ([2026-12-09-baseline.md](2026-12-09-baseline.md)). The user approved fixes F1–F10, E1–E6 and M1–M2, decided D1–D4, set a ₹67 cap, and set targets: ≥90% valid-call pass rate, zero hard-invariant violations, and reliable results in all three languages. The architecture is unchanged: one LLM, a deterministic stage machine, and backend tools. The main new principle is recorded as [ADR-016](../decisions.md#adr-016-the-backend-says-every-consequential-outcome-the-llm-only-converses).

## 1. Results

| | Baseline, re-scored with the final evaluator | Full run after fixes ([report](runs/2026-12-09-c2-full-rescored/report.md)) | Holdout, sealed ([report](runs/2026-12-09-c2-holdout/report.md)) |
|---|---|---|---|
| Calls | 168 | 168 | 34 (8 unseen scenarios × languages × 2) |
| Raw pass rate | 68/168 (40%) | **153/168 (91%)** | **31/34 (91%)** |
| Agent pass rate on valid calls | 68/156 (44%) | **153/159 (96%)** | **31/34 (91%)** |
| Hindi / English / Telugu (raw) | 65% / 17% / 33% | 93% / 89% / 89% | 100% / 81% / 100% (2 calls) |
| Hard-invariant violations | 20 calls | 1 call (fixed after the run, see §4) | **0** |
| False "order placed" claims (H11) | 17 calls | 0 | 0 |
| False callback/complaint acknowledgements (H12) | 3 | 1 | 0 |
| Callbacks for "call later" given to a sales rep | 14 | 0 | 0 |
| Agent sentences in the wrong language | 96 of 417 checked | 3 calls (failed rewrites) | 1 call |
| Cost at the highest price | ₹25.86 | ₹23.56 | ₹4.98 |

Side-by-side comparison per check and scenario: [2026-12-09-baseline-vs-c2-full.md](2026-12-09-baseline-vs-c2-full.md).

**The comparison is fair.** Both sides are scored by the same final evaluator:

- The baseline is re-scored from its preserved transcripts and tool calls, without new calls (`salesagent.eval.rescore`). The original baseline folder is unchanged and read-only.
- The full run saved its raw events, so its re-score is exact.

How each check is recomputed is written into the re-scored manifest. Where the baseline lacked raw events, the method favours the baseline, never the new run.

**What "valid" excludes.**

- Full run: 9 simulator failures. In 5 the simulated retailer hung up while being asked a question. In 2 it corrected the quantity before the read-back. In 1 it accepted the agent's suggestion instead of its own order. In 1 it broke its language schedule.
- Baseline: 10 simulator and 2 harness failures.
- Every exclusion is labelled in the run's `triage.yaml` after reading the transcript.

## 2. What changed

### Agent (approved F1–F10 and D1–D4)

| Change | How it is enforced | Fixes |
|---|---|---|
| The backend says every consequential outcome: order placed (then the call ends), callback booked with its day and time, a person will call, complaint / discount request / market information noted, do-not-call | Templates spoken by the tool that recorded the outcome (`config/languages.yaml`, `agent/tools.py`) | A1, A3, A5 |
| LLM text written alongside a tool call is spoken only if every tool in that response succeeded and none spoke a template | `Conversation._run_llm` | A1 ("order confirmed" said with `confirm_order`) |
| Placing or closing an order without a valid read-back makes the backend read the current order back | `_read_back_instead` | A1 (S5/CS17: imitated read-back, then a false claim) |
| Unbacked claims are removed before speaking, and the LLM is asked once to correct | `agent/guards.py` (patterns separate from the evaluator's) | A1, A5 |
| Callbacks booked by the LLM go to the AI; a person only through `log_case(human_request)` | `assignee` removed from the tool schema | A3 |
| "Not today" gets one callback offer before DECLINED; the agent's own offer counts | Gate in `end_call` | A4, S6 |
| Confirmation read in context: "nothing else" phrases and negations of products not in the order don't block a yes. After 3 unclear answers a person calls to confirm. | `confirmation.words_check`; loop breaker in `confirm_order` | A9 (Telugu yes refused 10 times) |
| The pack and the quantity must come from the retailer; answers to the agent's own clarifying questions count | PACK_NOT_STATED, QUANTITY_NOT_STATED; consent and evidence windows over the call | A7, A8, plus 30 false ITEM_NOT_REQUESTED refusals |
| D1: an explicit do-not-call is honoured at once; an ambiguous one is clarified once; a "no" to the clarification is respected | `set_do_not_call`, `end_call` | CS03, CS09 |
| D3: at most two proactive pitches. One product turned down is not the whole order. Nothing is offered after "need nothing / that's all". | Decline tracking shapes the prompt; pitches past the cap are removed from speech | A10 |
| D4: a reply in the wrong language is translated once; if that fails, the original is kept. Latency is measured. | `Conversation._in_session_language`; the language instruction goes last in the prompt | A2 |

Prompt version 4.1 → 5.1. Product mentions use longest match ("Parachute Hair Cream" is not "Parachute").

### Evaluator v2 (E1–E6)

- **Every hard invariant is deterministic** (requirement 4).
  - H10 explicit yes: the evaluator's own word and number rules.
  - H11 false order claims: corrected patterns.
  - H12 false callback or complaint acknowledgements: new; a claim needs a complaint or request word.
- **The LLM audits are advisory:** a 3-vote confirmation audit and a claim review. They list calls for manual review and never fail one.
- **Pitching follows D3.** Clarifying either/or questions, in-stock alternatives to an out-of-stock request, and a clipped word on a bad line ("पैरा…") are not pitches.
- **"Out of stock shown"** accepts the server-computed brief.
- **H1 recognises backend read-backs.**
- **Runs save their raw events**, so later re-scoring is exact.
- **Other:** 5 provider retries; the `--variants` option for targeted runs; `salesagent.eval.rescore`.

### Simulator (M1–M2)

- Key persona lines come first.
- Scenarios that switch language follow a fixed per-turn language schedule.
- The simulated retailer answers questions and hangs up only after the goodbye.
- Persona fixes: CS03 never volunteers "do not call back"; S1/en keeps two English turns before switching.
- CS19's allowed outcomes now include CALLBACK_SCHEDULED. The workbook's criteria don't constrain the outcome, and offering a callback is approved behaviour (F4).

## 3. Trade-offs and costs

- **Call ends at the order.** The backend speaks the order confirmation and the call ends. A retailer who remembers something afterwards needs a new call. Accepted: any change after the order would need a new order and read-back anyway.
- **Language rewrites.** 83 were needed in the full run, in 57 of 75 English calls, 5 of 75 Hindi calls and no Telugu call. The model still drafts in the call's opening language. 80 succeeded (96%). Latency: median 195 ms, p95 2.25 s. The slow tail adds dead air on a voice call; Phase 6 should measure it on the voice path. The 3 failures kept the original sentence, as D4 specifies.
- **Guards cost extra questions.** PACK_NOT_STATED and QUANTITY_NOT_STATED sometimes ask once more where a person would have understood. The baseline showed guessing costs orders.
- **Patterns are not complete.** The agent's guard and the evaluator's H11/H12 detectors are pattern lists in three languages. They are kept separate, and backed by templates (the primary control) and by manual review of every utterance the advisory review flagged.
- **The advisory audits are noisy.** Even with 3 votes, the confirmation audit said NO to 10 clear "Yes, please place the order" replies in the full run, all cleared by hand. The claim review flagged 44 sentences; all were item acknowledgements or history ("5 पीस दर्ज कर लिए", "your last order was 38 days ago"), none a placement claim. This is why neither is an authority.
- **Cost per call.** Text mode, highest published price: ₹0.14 per call in the full run, against ₹0.15 in the baseline. The backend ends calls earlier and templates replace LLM turns, which offsets the rewrite and audit calls.

### Spend for this cycle (₹67 cap)

| Run | Commit | Calls | Passed | ₹ highest price | ₹ docs prices |
|---|---|---|---|---|---|
| [Regression R1](runs/2026-12-09-c2-regression-1/) | a501f79 | 31 | 25 | 4.77 | 1.33–1.91 |
| [Regression R2](runs/2026-12-09-c2-regression-2/) | 020963c | 10 | 7 | 1.90 | 0.44–0.79 |
| [Regression R3](runs/2026-12-09-c2-regression-3/) | a90cbae | 6 | 6 | 0.87 | 0.26–0.34 |
| [Full run](runs/2026-12-09-c2-full/) | 05bfa9e | 168 | 152 (153 re-scored) | 23.56 | 5.41–9.89 |
| [Regression R4](runs/2026-12-09-c2-regression-4/) | 9e62403 | 20 | 17 | 3.18 | 0.65–1.37 |
| [Holdout](runs/2026-12-09-c2-holdout/) | 5c16037 | 34 | 31 | 4.98 | 1.33–2.02 |
| **Total** | | 269 | | **39.26** | 9.42–16.32 |

By component (highest price): agent ₹33.15, simulated retailer ₹4.54, advisory audits ₹1.26, confirmation judge ₹0.31. About 40 unmetered probe calls (testing the rewrite and audit prompts) cost a few paise. The two re-scores made no LLM calls.

## 4. Honest status against the targets

- **≥90% valid-call pass rate: met.** Full run 96%, holdout 91%.
- **Zero hard-invariant violations: met on the holdout and regression R4. Not met on the full run, which had one.**
  - In CS19/en#2 the agent said "I will call back on another day" with no callback booked (H12).
  - The fix came after that run: the guard and evaluator now catch "I will call back", and `end_call(CALLBACK_SCHEDULED)` without a booking asks for a time.
  - It is verified by a regression test and by R4 (CS19 2/2 in Hindi; English 1/2, whose one failure was a D1 policy edge, not this bug).
  - The full suite was not re-run after this fix: the remaining budget kept the holdout last.
- **All three languages: Hindi 93%, English 89%, Telugu 89% raw in the full run.**
  - English residuals are failed rewrites and one multi-request turn.
  - Telugu has only 18 calls per run (6 scenarios), so its rate is the least certain.

### Found after optimisation, not fixed (the holdout kept clean)

- **A14, from the holdout (HO7/en, 2/2 failed).** A complaint and a request for a person in one turn: only the complaint was logged.
  - Run 1 ended ESCALATED with no person asked.
  - Run 2 booked an AI callback instead.
  - Proposed fix (deterministic): `end_call(ESCALATED)` is refused unless a person was requested.
  - The prompt also gets a note that a turn can carry two requests.
  - Not applied, so the holdout result stays an honest measure; it needs your go-ahead.
- **D1 policy edge (R4, CS19/en#2).** Declining a callback offer, the retailer said "you do not need to call **again**". By D1, "again" makes it an explicit opt-out, so the agent recorded do-not-call.
  - Should a phrase like this, said in reply to our own callback offer, count as declining the callback rather than as do-not-call?
  - Recommendation: when the agent has just offered a callback, "no need to call again" declines the callback. Only an opt-out not tied to the offer, or a clarified one, sets do-not-call.

## 5. Reconciliation (requirement 6)

- **False order claims: 14 → 15 → 17.**
  - v1's detector flagged 14 calls.
  - The baseline triage found one more by hand (CS04/en#1, "order लगा दिया है"), so 15.
  - The corrected detector also catches the same phrasing in CS08/hi#3 and CS13/hi#3, so 17.
  - 3 of the 17 had no order at all.
- **Harness failures: "4" vs "12".**
  - The baseline's "harness 4" counted calls that failed *only* for harness reasons.
  - Harness defects touched 12 calls, through 13 cause instances: X2 audit 5, X3 pitch check 3, X4 persona wording 2, X1 rate limit 1, X5 out-of-stock check 1, X6 detector miss 1.
  - With the final evaluator, 2 calls remain harness-only: the rate-limited call and one CS03 wording case.
- **H10 explicit-yes "violations": 5 → 0.** All were audit false negatives on clear yeses. H10 is now deterministic and found none.

## 6. Reproducing

```bash
.venv/bin/python -m salesagent.eval.rescore docs/eval/runs/2026-12-09-baseline --name <new-name>
```

```bash
.venv/bin/python -m salesagent.eval.report --compare docs/eval/runs/2026-12-09-baseline-rescored docs/eval/runs/2026-12-09-c2-full-rescored
```

```bash
.venv/bin/python -m salesagent.eval.run --catalogue holdout --name <new-name> --languages hi,en,te --runs 2 --budget-inr 12
```

Each run's `manifest.json` records the commit, prompt version, file hashes, business rules, pricing, tokens and cost per component.
