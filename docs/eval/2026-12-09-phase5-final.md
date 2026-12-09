# Phase 5 final evaluation and exit, 2026-12-09

This closes Phase 5. It follows [the baseline](2026-12-09-baseline.md) and [the improvement cycle](2026-12-09-improvement-cycle.md). The final changes came from the user's approval of the A14 and DNC-edge fixes ([ADR-017](../decisions.md#adr-017-a-ledger-of-the-retailers-requests-a-call-cannot-end-with-one-unhandled)).

## Exit criteria

| Criterion | Result | Met |
|---|---|---|
| ≥ 90% valid-call pass rate | Final full suite: **157/163 = 96.3%** (raw 157/165 = 95.2%). Fresh holdout: **13/14 = 93%** | Yes |
| Zero detected hard-invariant violations on the final verification runs | Full suite 0 in 165 calls; fresh holdout 0 in 14 | Yes |
| No false consequential acknowledgements | H11 (order) and H12 (callback / complaint) found 0 in both runs. The agent's guard removed 12 unbacked claims before they were spoken. All 35 sentences the advisory LLM review flagged were read: item acknowledgements, history and "let's start your order", none a claimed outcome | Yes |
| All deterministic tests pass | **406 passed**; lint clean | Yes |
| Fresh holdout performance reported | Below | Yes |
| Final results and decisions documented | This file; ADR-016, ADR-017; reports and triage per run | Yes |

## Final verification runs

| Run | Code | Calls | Passed | Valid-call pass | Hard violations | ₹ highest price (docs prices) |
|---|---|---|---|---|---|---|
| [Full suite](runs/2026-12-09-final-full/report.md) | `c007df0`, prompt 5.2 | 165 of 168* | 157 (95.2%) | 157/163 (96.3%) | 0 | 25.48 (5.94–10.67) |
| [Fresh holdout HX1–HX6](runs/2026-12-09-final-holdout2/report.md) | `2c314d3`, prompt 5.2 | 14 | 13 (93%) | 13/14 | 0 | 1.69 |

\* The budget guard stopped the full suite 3 calls early, rather than risk exceeding the ₹67 cap: S6 run 3 in Hindi, English and Telugu. S6 passed in all 6 of its earlier runs in this suite. Completing those 3 calls would cost about ₹0.25 of the ₹0.57 left. They are not run, so as not to exceed the cap without asking.

**By language, full suite:** Hindi 71/74 (96%), English 71/74 (96%), Telugu 15/17 (88%). Telugu has the fewest calls, so its rate is the least certain.

**Against the baseline, the same final evaluator on both:** valid-call pass 44% → 96%; hard violations 20 → 0; English 17% → 96%. Per check and scenario: [2026-12-09-baseline-vs-final.md](2026-12-09-baseline-vs-final.md).

**Holdouts:**

- **The fresh holdout (HX1–HX6)** was committed in `376086b`, before the A14 and DNC-edge fixes were written, and is unchanged since.
  - It confirmed A14 in all three languages: a complaint and a person request in one turn were both handled before the call ended (HX4: 3/3).
  - It found one more DNC-edge miss (HX5/te). Before any callback offer, the retailer said "no need to call again, I'm happy with your normal calls", and it was recorded as do-not-call.
  - That was fixed after the measurement (`c007df0`: a soft decline about calling is not an opt-out, offered or not). HX5/te has not been re-run or presented as unseen; the fix is covered by deterministic tests.
- **The first holdout (HO1–HO8, 31/34)** was run once and revealed A14. It is a known set now and is not used as an unseen test. Its results are preserved in [runs/2026-12-09-c2-holdout](runs/2026-12-09-c2-holdout/report.md).

## Failures in the final full suite (8)

- **Simulator (2):**
  - CS17/te#2: the retailer corrected the quantity before the read-back.
  - CS07/te#3: the retailer insisted that "2 boxes of 12 each = 12 pieces" until the turn limit. The agent correctly refused every conversion.
- **Agent, language (2):** CS05/hi#2 and CS11/en#2. One translation rewrite failed, and the original sentence was kept, as D4 specifies. In the full suite, 94 of 96 rewrites succeeded (median 181 ms, p95 2.26 s).
- **Agent, pitching (4):** CS07/en#1, CS11/hi#2, CS14/hi#3 (five products, each after a "no"), S4/en#3.
  - Why: the D3 output guard checks the *question sentence* only. An offer whose product is named in the preceding statement ("Parachute 200 ml खत्म है… क्या आप 12 पीस लेंगे?") gets through.
  - Proposed fix, not applied: check offers per utterance, as the evaluator already does.
  - This is the main quality gap left. It affects conversation quality, not orders.

## What changed in this final step

- **A14, multi-intent handling (ADR-017).**
  - A ledger of the retailer's requests: a complaint, and a person to call. It is noticed with strict multilingual phrase pairs and shown to the LLM every round.
  - No closing path can end the call while a request is open. Outcomes are acknowledged without a goodbye until then.
  - `end_call` names what's open; on a second attempt the backend logs it itself.
  - A do-not-call still ends at once, logging an open complaint first.
  - ESCALATED needs a person request.
- **DNC context.**
  - Permanent opt-outs ("never", "कभी", "ఇంకెప్పుడూ") are honoured at once.
  - A soft decline *about calling* ("no need to call again", "कॉल करने की ज़रूरत नहीं", "కాల్ చేయాల్సిన అవసరం లేదు"), or a soft "no" to our own callback offer, declines only that callback.
  - A bare "again" is explicit unless it answers our offer. Anything else is clarified once.
- **Tests.** 37 new deterministic tests: both holdout failures, request orderings, order plus complaint, DNC plus complaint, backend fulfilment, paraphrases in Hindi, English and Telugu, and negatives.

## Spend for the whole cycle (₹67 cap)

| | ₹ highest price |
|---|---|
| Improvement cycle runs (regressions R1–R4, full run, first holdout) | 39.26 |
| Fresh holdout | 1.69 |
| Final full suite | 25.48 |
| **Total** | **66.43 of 67** |

At Sarvam's docs prices the total is about ₹17–28. The re-scores made no calls. About 40 probe calls cost a few paise.

## Open items handed on (not Phase 5 blockers)

1. **Pitch guard per utterance** (A10 residual above): small and deterministic. It needs your go-ahead, because Phase 5 is closed on the measured version.
2. **The language rewrite p95 of 2.26 s** matters for voice latency. It is measured again in Phase 6 (plan, item 9).
3. **Templates on the first turn follow the session language,** so an English speaker can hear one Hindi confirmation before the policy switches (HX4/en). Phase 6, item 9.

## After the exit (before Phase 6), approved by the user

Phase 5 was closed on the measured version above; nothing in this section changes those numbers.

- **Pitch guard across sentences (A10):** fixed in `conversation._guard_offers`.
  - A question now offers the product named just before it, unless it is a generic "anything else?".
  - A re-offer of a declined product, an offer after a general rejection, and a new product past the cap are removed.
  - Acknowledgements ("Saffola Gold नहीं लेते"), generic questions and either/or clarifications are kept.
  - Verified by 9 regression tests built from the exact agent sentences of CS07/en#1, CS11/hi#2, CS14/hi#3 and S4/en#3, plus negatives.
- **HX5 fix:** verified by a replay of the saved HX5/te call (same retailer, lines and tool calls) and by the hi/en/te paraphrase tests. This is a regression test of a known case; the fresh holdout result remains 13/14 as measured.
- **Suite:** 416 passing.
