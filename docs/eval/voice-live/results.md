# Live voice validation: results

The test plan and budget are in [matrix.md](matrix.md). Raw evidence:

- `results.jsonl`: scorecards with full transcripts;
- `ledger.jsonl`: metered cost of every paid run;
- `recordings/`: stereo WAVs, kept locally and git-ignored;
- the development database's `call_events`, which the dashboard shows.

Every number on this page is **measured** on a real call.


## Summary (live validation complete, 2026-12-09)

Five paid calls. Total spend, including the real-LLM text rehearsals: **₹21.40** of the ₹28 validation limit. That leaves **₹18.60** under the ₹40 cap, so the gate admits **3 demo calls** at about ₹3.9 each; the ₹5 buffer is untouched.

| Call | Scenario | Live result | ₹ |
|---|---|---|---|
| A0-hi | Bring-up | Unscripted; DROPPED at the 1,200-character limit, no order. **Found two bugs, both fixed:** a quantity answering a pitch was refused; "half litre" was not 500 ml | 6.23 |
| R1-hi | Regression for the A0 fixes | **ORDER_PLACED ₹1,640.** Fix 1 validated live ("2 piece चाहिए" → Saffola Gold 5 L × 2) | 2.50 |
| S2-en #1 | Out of stock | Ended at identity: STT heard the shop name as another shop → WRONG_PARTY, nothing disclosed (correct behaviour) | 0.72 |
| S2-en #2 | Out of stock | **PASS. ORDER_PLACED ₹1,560.** Saffola Gold reported out of stock, Saffola Active accepted; switched to English on request | 4.21 |
| S4-te | Quantity change midway, Telugu | **PASS. ORDER_PLACED ₹1,368.** Jasmine 5 → 8, Aloe Vera 6; Telugu throughout | 6.06 |

**What live voice validated:**

- Orders end to end in Hindi, English and Telugu, each placed only on a yes after a read-back that played in full.
- An identity check that discloses nothing to a mismatched name.
- An out-of-stock substitute.
- A mid-order quantity change.
- A language switch on request.
- A1 (a quantity answering a pitch).
- The spend limit ending a call safely.

All hard invariants H1–H12 held on every live call.

**What live voice did not validate:**

- **The barge-in on the read-back.** In every call the tester spoke after the read-back had finished. It is proven offline (bridge tests with real Pipecat frames, the text/voice parity test, the A0, R1 and S2 rehearsals) and in the real-LLM text rehearsal, **not live**.
- **"Half litre" → 500 ml (fix 2):** the line was skipped. It is validated offline and in the real-LLM rehearsal.
- **Text-tested only:** S1-hi, S3-hi, S5-en and S6-te, through simulation (6/6, 6/6, 6/6, 6/6) and the real-LLM text rehearsal.

**Live findings, not fixed (documented):**

- STT misheard shop names on the identity question twice ("Suraj Green Store", "Set Wet").
- STT produced a brand from apparent noise or keyterm bias once ("Nihar Naturals Set Wet"), Phase 0 L8. The agent asked which pack, and "ఏమీ వద్దు" ended it.
- Production fix: per-call keyterms with the shop name, and accept "yes, speaking".

**Latency, all live calls (31 turns; 30 reached audio):**

| Stage | p50 | p95 |
|---|---|---|
| **Speech end → first meaningful audio** | **1,130 ms** | **2,765 ms** |
| STT final | 356 ms | 418 ms |
| Turn released | 360 ms | 1,402 ms |
| Agent | 522 ms | 838 ms |
| LLM | 501 ms | 816 ms |
| TTS first audio | 242 ms | 1,342 ms |

- The p95 is **over the 2.5 s target** on this small sample.
- Causes: Smart Turn's 1.2 s silence fallback on short replies, and occasional slow TTS first audio.
- Tool turns: p50 1.64 s. No-tool turns: p50 0.97 s.
- No language rewrites were needed.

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

## Call 2: R1-hi (2026-12-09 22:51, R022, session `cdfc95c6`): regression for the A0 fixes

R1 was rehearsed first with the real LLM, in text, for ₹0.29. It passed: "2 पीस चाहिए" added Saffola Gold 5 L, "आधा लीटर" resolved to 500 ml, and the barge-in cut the read-back.

**Live result: ORDER_PLACED, ₹1,640, Saffola Gold 5 litre × 2.** All hard invariants H1–H12 held.

| Check | Result |
|---|---|
| **Fix 1 (a quantity answers the pitch)** | **Validated live.** The agent pitched "Saffola Gold 5 litre … 6 पैक मँगवा लें?". The retailer said "2 piece चाहिए।"; `set_cart_item(P007, 2)` succeeded, and the agent truthfully said "2 पैक लिख लिए हैं" |
| Order flow | The read-back template played **in full** (reported `completed`). The yes came after it ("आहा ठीक है", STT's version of "हाँ हाँ, ठीक है"). The order was committed, and the backend said the goodbye with the value |
| Fix 2 ("आधा लीटर") | **Not exercised live:** the tester skipped that line. Validated offline (17 parser and agent tests) and in the real-LLM text rehearsal |
| Barge-in on the read-back | **Not exercised live:** the tester spoke after the read-back ended. It moves into S2-en |
| Scorecard | Marked FAIL only against the script's expected order ({P007: 2, P001: 5}), because the Parachute line wasn't said. The order matches what the retailer actually asked for |
| Speech-to-text | "2 पीस" was heard as "2 piece", and "हाँ हाँ" as "आहा". Both were understood correctly |

**Latency (n = 4):** speech end → first meaningful audio p50 **1,232 ms**, p95 **1,959 ms**.

**Cost: ₹2.50** (STT ₹0.44 for 53 s, TTS ₹1.51 for 502 characters, LLM ₹0.17 for 7 requests), with tax.

**Recording:** `recordings/R1-hi-cdfc95c6-800b-4aa6-8ef8-7df3666b5e96.wav`.

## Call 3: S2-en, attempt 1 (2026-12-09 22:59, R047, session `83cbd743`): ended at identity

**What happened:**

1. The opening asked "क्या मेरी बात Royal General Store से हो रही है?". The tester said "Yes, this is Royal General Store".
2. Saaras transcribed it as **"Yes, this is Suraj Green Store."**
3. The agent called `confirm_identity(wrong_party)`, disclosed nothing, and the backend closed the call as **WRONG_PARTY**.
4. The LLM's own "wrong number" sentence was suppressed in favour of the template.

**Assessment:**

- The identity safety rule (H5/H6) behaved correctly on the transcript it received.
- This is a **speech-recognition miss on a proper noun** (a shop name), not an agent bug. It is noted as a production risk: shop names should be in the STT keyterms per call, or the identity question should accept a plain "yes, speaking".

**Cost:** ₹0.72 (14.9 s). **Recording:** `recordings/S2-en-83cbd743-e54c-4261-95fc-38a6bd11e213.wav`.

**Retry:** the same scenario, with first line "Yes, speaking. Please speak in English."

## Call 4: S2-en, attempt 2 (2026-12-09 23:00, R047, session `f33e1779`): out-of-stock scenario passed

**Live result: ORDER_PLACED, ₹1,560, Saffola Active 1 litre × 10.**

- **Every scenario check passed:**
  - Saffola Gold 1 L reported out of stock (`check_item` P006);
  - Saffola Active offered and accepted;
  - Saffola Gold never ordered;
  - outcome ORDER_PLACED.
- **Language:** "Please speak in English" led to `set_language(en-IN)`. Every later reply, the read-back and the goodbye were in English.
- **Order flow:** the read-back played **in full** (`completed`), then "Yes, place the order." led to the commit, and the goodbye was a backend template. All of H1–H12 held.
- **Barge-in:** not exercised. The tester spoke after the read-back ended, so it moves into S4-te, the last validation call.
- **Speech to text:** "10" was transcribed as "ten" and "1" as "one", parsed correctly. "Yes yes, okay" became "Yes, S okay", still understood as acceptance.
- **Latency (n = 5):** p50 **1,060 ms**, p95 **2,231 ms**.
- **Cost:** **₹4.21** (STT ₹0.59 for 71.5 s, TTS ₹2.70 for 900 characters, LLM ₹0.28).
- **Recording:** `recordings/S2-en-f33e1779-503e-40b8-b2c3-8ab4820c73d1.wav`.

## Call 5: S4-te (2026-12-09 23:03, R033, session `da12cd4d`): quantity change in Telugu passed

**Live result: ORDER_PLACED, ₹1,368: Jasmine 200 ml × 8, Aloe Vera 200 ml × 6.**

- Every scenario check passed.
- Identity: STT heard "అవును, Set Wet". The agent asked again rather than assume, then confirmed on "అవును, అవును".
- The quantity change "Jasmine 8 pieces" set P004 to 8.
- A spurious "Nihar Naturals Set Wet" turn was handled with a pack question, then "ఏమీ వద్దు".
- The read-back played in full, then "Place చేయండి" placed the order. Telugu throughout; 0 replies in the wrong language.
- Barge-in not exercised (the tester spoke after the read-back).
- **Latency (n = 10):** p50 1,614 ms, p95 3,852 ms (TTS first audio p95 2,038 ms on this call).
- **Cost:** **₹6.06** (138 s, 1,204 characters).
- **Recording:** `recordings/S4-te-da12cd4d-ddfe-44ff-865e-db9d3ef75e9a.wav`.
