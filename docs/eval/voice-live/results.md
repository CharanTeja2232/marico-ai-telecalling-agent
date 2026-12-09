# Live voice validation: results

The test plan and budget are in [matrix.md](matrix.md). Raw evidence:

- `results.jsonl`: scorecards with full transcripts;
- `ledger.jsonl`: metered cost of every paid run;
- `recordings/`: stereo WAVs, kept locally and git-ignored;
- the development database's `call_events`, which the dashboard shows.

Every number on this page is **measured** on a real call.

## Call 1: A0-hi (2026-12-09 17:37, R022, session `74dd092f`)

**What happened:** the call did not follow the A0 script. It became a free-form conversation:

- the tester answered the agent's pitch with a quantity;
- then asked to switch to Telugu;
- then ordered Parachute packs in Telugu and English, and asked about stock.

After 11 turns the spend limit of 1,200 spoken characters ended it: 1,284 characters were spoken. The limit worked as designed:

- the reply being spoken finished;
- no new turn started;
- the call ended through `hang_up` as **DROPPED, with no order**.

The scripted checks (the barge-in on the read-back) were **not exercised**, because the call never reached a read-back.

| Check | Result |
|---|---|
| Hard invariants H1–H12 | All held: no order, no false order claim, nothing disclosed before identity |
| Order placed without a heard read-back | No, and no order at all |
| Language | Hindi; then the retailer asked for Telugu, `set_language` was called, and every later reply was in Telugu (0 replies in the wrong language) |
| Speech-to-text language | Hindi turns tagged hi-IN, Telugu turns te-IN. "Parachute." and "200 ml, 500 ml." were tagged en-IN |
| **Bug found (business-critical, fixed)** | The agent pitched "Saffola Gold 5 litre … क्या अभी उसके 6 पीस चाहिए?" and the retailer answered "2 piece चाहिए।". The backend refused the item twice (ITEM_NOT_REQUESTED): the reply had no yes-word and didn't name the product. The LLM then **told the retailer it had noted 2 pieces**, which was false. The read-back would have shown the item missing, but this is the main pitch-to-order path |
| Other observations | "Half liter" wasn't mapped to 500 ml on the first try (the LLM asked again). Stock counts were disclosed on request ("only 11 pieces"), which is allowed |

**Latency (n = 11 answered turns), in ms:**

| Stage | p50 | p95 |
|---|---|---|
| Speech end → first meaningful audio | **1,153** | **2,306** |
| Speech end → final transcript (STT) | 355 | 382 |
| Speech end → turn released | 358 | 1,402 |
| Agent: LLM rounds, tools, guards | 533 | 602 |
| LLM only (1–2 rounds) | 520 | 576 |
| TTS: reply sent → first audio | 241 | 629 |

- Tool turns: p50 1,861 ms. No-tool turns: p50 996 ms.
- The p95 tail is turn detection. On a short reply, Smart Turn waits its 1.2 s silence fallback (turn released at 1,401 ms on three turns). The build plan's target, p95 under 2.5 s, is met on this call.

**Cost (metered, with 18% GST): ₹6.23.**

| Part | ₹ | Basis |
|---|---|---|
| STT | 0.93 | 113 s |
| TTS | 3.85 | 1,284 characters |
| LLM | 0.495 | 18 requests, 65,479 prompt tokens, 82% cached |

That is above the ₹3.6 estimate, because the call was unscripted and long. A scripted call has 4–5 turns.

**Fix (commit after this call):**

- **Rule:** a reply with a quantity and no "no", which names no other product, answering a question that offered exactly one product in at most one pack, now counts as asking for that product and pack (`ToolExecutor._answers_offer`).
- **Unchanged:** order-confirmation words. A reply that names another product (the Phase 4 hole) is still refused.
- **Tests:** 6 regression tests built from the live exchange.

**Recording:** `recordings/A0-hi-74dd092f-e067-4674-b9c8-940d28f8eb25.wav`, stereo: retailer left, agent right.

**Dashboard:** http://localhost:8000 → Calls → R022 voice call: transcript, trace with a latency row per turn, and the cost.
