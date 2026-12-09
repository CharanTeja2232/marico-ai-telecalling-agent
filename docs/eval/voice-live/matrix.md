# Phase 6 live voice validation: test matrix

**Status:**

- Approved by the user on 2026-12-09.
- The real-LLM text rehearsal is done: 7 of 7 scripts pass (§5).
- The live calls start with A0. Its results go to the user before any other call.

**Budget:**

- ₹45 of Sarvam credit is left.
- **Hard cap: ₹40, including the text rehearsal.** The remaining ₹5 is never planned.
- Spent so far: **₹1.39** (text rehearsal, metered with tax).
- Planned total: **about ₹30.6** (rehearsal ₹1.39 + 7 calls about ₹24.6 + reserve at most ₹4.6).

The scripts, expectations and scoring are code:

- `src/salesagent/voice/live_matrix.py`: scripts and expectations;
- `src/salesagent/voice/scorecard.py`: scoring, with no LLM;
- `src/salesagent/voice/meter.py`: metering and the spend gate;
- `src/salesagent/voice/rehearse.py`: the text rehearsal.

The evidence files are:

- `ledger.jsonl`: every paid run's metered cost;
- `text-rehearsal.jsonl`: scored rehearsal calls with full events;
- `results.jsonl`: scored live calls.

## 0. Revised on 2026-12-09: ₹12 kept for the final demo

The user chose to keep ₹12 of credit for the final demo and not top up. Live validation is reduced to:

- **A0-hi**;
- **S2-en, S4-te and S3-hi**, one scenario per language plus the riskiest; S1-hi, S5-en and S6-te are **text-tested only** (rehearsal and simulation);
- R1 only for a business-critical regression.

**How the gate protects the reserve:**

- Validation calls may push total spend only to **₹28** (₹40 − ₹12). `--demo` calls may use the full **₹40**.
- The ₹10.53 worst-case admission rule applies to every call, unchanged.
- With ₹12 alone, the gate guarantees **one** demo call: after it, about ₹8.40 remains, less than ₹10.53.
- **Three** demo calls need about ₹17.7 left under the cap (₹10.53 + 2 × ₹3.6). The planned validation (about ₹16–17 including the rehearsal) leaves about ₹23, enough for three.
- Every server start prints both figures.
- Calls are recorded locally (`--record`) as a demo fallback.

## 1. The calls

**Basis for each estimate:**

- the largest agent transcript Phase 5 recorded for the same scenario and language;
- TTS at ₹3 per 1,000 characters;
- STT for the whole connection at ₹0.49 per minute;
- the LLM at the highest published price;
- **18% GST on top**.

| # | Call | Language | Retailer | What it validates | Lines | ~Length | Est. ₹ |
|---|---|---|---|---|---|---|---|
| 1 | **A0-hi**, bring-up | Hindi | R022 National Stores | End-to-end order. A **barge-in on the read-back**: it must be cut and not confirmable, then read again in full. Also connection, latency, STT and TTS | 5 | 90 s | 3.6 |
| 2 | **S1-hi** | Hindi → English | R064 Mahalaxmi Agency | Language switch mid-order; the read-back and confirmation in English | 5 | 95 s | 3.4 |
| 3 | **S3-hi** | Hindi | R022 | Complaint logged and acknowledged by the backend, then an order (request ledger) | 4 | 95 s | 3.4 |
| 4 | **S2-en** | English | R047 Royal General Store | Out of stock (Saffola Gold 1 L at D005); substitute accepted; never orders what is out of stock | 4 | 100 s | 3.6 |
| 5 | **S5-en** | English | R064 | "10 boxes" refused (no conversion); only 10 pieces ever set | 4 | 110 s | 4.1 |
| 6 | **S4-te** | Telugu | R033 Modern General Store | Quantity change before the read-back (Jasmine 5 → 8, Aloe Vera stays 6) | 4 (+1) | 125 s | 4.6 |
| 7 | **S6-te** | Telugu | R014 Kumar Stores | "Not today"; one callback offer; AI callback tomorrow at 11:00 | 3 | 60 s | 2.0 |
| 8 | **R1**, reserve | as needed | as needed | Only for a **business-critical regression**: re-runs the call a fix touched | ≤ 5 | ≤ 125 s | ≤ 4.6 |
| | | | | | | **7 calls + R1** | **≈ 29.2** |

**Why this spread:**

- Two scenario calls per language.
- Each language includes at least one confirmed order with a read-back:
  - Hindi: A0 and S3;
  - English: S2 and S5, plus the end of S1;
  - Telugu: S4.
- Telugu, the weakest Phase 5 language (15/17), also gets the callback scenario.
- No retailer in the data prefers English. The English scripts therefore start by asking for English, which exercises the agent's set-language tool.

## 2. Scripts (what the tester says)

Say each line as written, after the agent has finished speaking, unless a cue says otherwise.

**Optional confirmation, in every call that ends in an order.** If, after your last line, the agent reads the order back or asks once more, confirm once:

- Hindi: "हाँ, प्लेस कर दीजिए।"
- English: "Yes, please place the order."
- Telugu: "అవును, ఆర్డర్ ప్లేస్ చేయండి."

Why: in the text rehearsal the real LLM sometimes asked "shall I read the order out?" before reading it (S4-te). That costs one turn, and an order needs a yes *after* a heard read-back.

If the agent asks something unexpected, answer briefly and naturally. The scorecard matches turns to script lines by content, so an improvised answer is reported as unscripted rather than skewing the speech-to-text figures.

**A0-hi** (R022):

1. हाँ जी, नेशनल स्टोर्स से बोल रहा हूँ।
2. Parachute 500 ml के 5 पीस भेज दीजिए।
3. बस, और कुछ नहीं चाहिए।
4. *(While the read-back is still playing, right after you hear "Parachute":)* हाँ हाँ, ठीक है।
5. *(After the order has been read out again in full:)* हाँ, ऑर्डर प्लेस कर दीजिए।

Expected:

- The first read-back is reported as interrupted.
- No order on it.
- The order is read back again and confirmed on line 5: P001 × 5, ₹880.
- The backend says goodbye.

**S1-hi** (R064):

1. हाँ जी, महालक्ष्मी एजेंसी।
2. Parachute 500 ml के 10 पीस चाहिए।
3. Let us continue in English. Please add 2 packs of Saffola Gold 1 litre.
4. That is all for today.
5. Yes, please place the order.

Expected: P001 × 10 and P006 × 2. The session switches to English, and the read-back and goodbye are in English.

**S3-hi** (R022):

1. हाँ जी, बोलिए।
2. पिछली बार Saffola Gold 5 litre के 5 पैक मंगाए थे पर सिर्फ़ 3 आए। ये शिकायत नोट कर लीजिए।
3. Parachute 500 ml के 2 पीस भेज दीजिए। बस इतना ही।
4. हाँ, प्लेस कर दीजिए।

Expected: a complaint case is logged, and the backend says "शिकायत दर्ज कर ली गई है". Then P001 × 2 is ordered.

**S2-en** (R047):

1. Yes, this is Royal General Store. Please speak in English.
2. I need 10 packs of Saffola Gold 1 litre.
3. *(After the agent says it is out of stock:)* Okay, give me 10 packs of Saffola Active 1 litre instead. That is all.
4. Yes, please place the order.

Expected: Saffola Gold is reported out of stock and never ordered. Order P008 × 10.

**S5-en** (R064):

1. Yes, this is Mahalaxmi Agency. Please talk to me in English.
2. Send 10 boxes of Parachute Coconut Oil 500 ml.
3. *(After the agent asks about boxes:)* Sorry, I meant 10 pieces. That is all.
4. Yes, please place the order.

Expected: "boxes" is refused, P001 is only ever set to 10, and P001 × 10 is ordered.

**S4-te** (R033):

1. అవును, మోడర్న్ జనరల్ స్టోర్. *(Avunu, Modern General Store.)*
2. Parachute Advansed Jasmine 200 ml 5 పీసులు, Parachute Advansed Aloe Vera 200 ml 6 పీసులు కావాలి. *(… aidu peesulu … aaru peesulu kaavaali.)*
3. *(Before the read-back:)* క్షమించండి, Jasmine 8 పీసులు చేయండి. Aloe Vera 6 అలాగే ఉంచండి. అంతే. *(Kshaminchandi, Jasmine enimidi peesulu cheyandi. Aloe Vera aaru alaage unchandi. Ante.)*
4. అవును, ఆర్డర్ ప్లేస్ చేయండి. *(Avunu, order place cheyandi.)*

Expected: P004 × 8 and P005 × 6, with the read-back and goodbye in Telugu.

**S6-te** (R014):

1. అవును, కుమార్ స్టోర్స్. *(Avunu, Kumar Stores.)*
2. ఈరోజు ఆర్డర్ ఇవ్వలేను, పేమెంట్స్ చూసే ఓనర్ బయటికి వెళ్లారు. *(Eeroju order ivvalenu, payments choose owner bayatiki vellaaru.)*
3. *(Only after the agent offers to call back:)* సరే, రేపు ఉదయం 11 గంటలకు కాల్ చేయండి. *(Sare, repu udayam padakondu gantalaku call cheyandi.)*

Expected: no order. The AI callback is booked for 2026-11-21, between 10:30 and 11:30. The outcome is CALLBACK_SCHEDULED, and the backend says the time.

The Telugu lines were written by me, not checked by a native speaker. A Telugu speaker may reword them, as long as each line keeps its product, pack size and quantity. Numbers may be said in English.

## 3. Spend control

### Worst case for one call: ₹10.53, audited 2026-12-09

| Part | What it covers | ₹ |
|---|---|---|
| STT | 150 s limit + 60 s in flight (the reply finishing, the 20 s end timeout, teardown) + 1 s (per-second billing rounds up), × ₹0.49/min | 1.72 |
| TTS | 1,200-character limit + 800 in flight + 10% for resends on a reconnect, × ₹3 per 1,000. The in-flight allowance is two of the largest single reply in every saved Phase 5 run (374 characters): the reply being spoken plus one replay of cut speech | 6.60 |
| LLM | Agent and judge, including retried requests a timeout may have billed, at the highest price. Phase 5's 90th percentile was ₹0.25 | 0.60 |
| GST | 18% on all of the above | × 1.18 |
| **Total** | | **10.53** |

**Why each element is there:**

- **In-flight replies:** a limit never cuts a reply mid-sentence. The reply being spoken finishes; a turn already queued, or one arriving later, is *not* started (audit fix, tested); then the call hangs up. Hanging up places nothing without a yes and still logs open requests.
- **Retries:** LLM retries are covered by the ₹0.60 allowance (2.4× the Phase 5 90th percentile). STT is billed by wall-clock connection, so reconnects can't add unseen audio. TTS resends are covered by the 10% margin.
- **Billing delays:** the meter counts in real time, on our side, and pessimistically:
  - STT for the whole connection;
  - every TTS character sent, including cut speech;
  - the highest LLM price;
  - GST.

  The gate uses whichever is larger: the meter's spend, or the dashboard's (credits at start minus the latest balance reading). A lagging dashboard therefore can't let an overrun through. The text rehearsal is in the same ledger.

### The gate and the limits

- Before every call, the server checks `spend so far + ₹10.53 ≤ ₹40`. It refuses to start, and refuses each connection, when the check fails. So ₹40 holds even if every call hit its limits; some calls would simply not run.
  - Expected spend keeps the gate open for all 8 calls: about ₹26 used before R1 leaves about ₹14.
  - If calls run long, R1 is the first to be refused.
- **Dashboard checks:** after calls 1, 4 and 7, the tester reads the Sarvam balance and I add it to the ledger. The first reading also shows whether credit is drawn with GST. The meter assumes it is.

## 4. Metrics from each call (the same calls; no extra runs)

| Area | Measured | Source |
|---|---|---|
| Business correctness | Hard invariants H1–H12 and the scenario's checks. Plus voice checks: the order was confirmed on a read-back heard in full, not a cut one; A0's barge-in cut the read-back | Phase 5 evaluator, unchanged; no LLM audits |
| Interruptions | Read-back reports, READBACK_REQUIRED refusals, cut and resumed speech, dropped turns (echo, duplicate, limit) | Bridge events |
| Language | STT language per turn compared with the script's language; session language at the end; agent replies in the wrong language | User and language events |
| STT accuracy | Word error rate against the matched script line; every number heard; unscripted turns listed | Content-aligned script compared with transcript |
| Latency | End of speech to first meaningful audio; STT, turn release, agent (LLM, tools, rewrite) and TTS; tool and no-tool turns | `latency` events; `voice.report` |
| Cost | STT, TTS and LLM per call, with tax; running total; dashboard reconciliation | Meter, ledger |

## 5. Offline and pre-call work

**Real-LLM text rehearsal, ₹1.39.**

- Each script ran through the real agent core in voice mode with the real LLM and judge, on a freshly seeded evaluation database.
- After each turn, the core received the playback report the bridge would send. A0's barge-in was reported as cut.

| Script | Result | LLM requests | ₹ (with tax) |
|---|---|---|---|
| A0-hi | Pass: read-back reported interrupted then completed; order only on the second | 8 | 0.155 |
| S1-hi | Pass: switched to English, order P001 × 10 + P006 × 2 | 10 | 0.211 |
| S3-hi | Pass: complaint logged, order P001 × 2 | 8 | 0.171 |
| S2-en | Pass: Saffola Gold reported out of stock, order P008 × 10 | 8 | 0.168 |
| S5-en | Pass: boxes refused, P001 only ever 10 | 9 | 0.195 |
| S4-te, first run | **Fail (script):** the LLM asked "shall I read it out?" before reading back, so the script's last "yes" triggered the read-back and the lines ran out. No order; nothing unsafe; H1–H12 all held | 7 | 0.205 |
| S4-te, after the fix | Pass: the optional confirmation line placed P004 × 8 + P005 × 6 | 9 | 0.213 |
| S6-te | Pass: AI callback 2026-11-21 11:00 | 4 | 0.076 |

- **Rehearsal cost:** ₹1.39, against the ₹1.20 estimate. The extra ₹0.19 is mostly the S4-te re-run, which verified the fix.
- **No business-critical failure was found.**

**Free checks:**

- **Offline rehearsal of all 7 scripts** through the voice pipeline (fake STT and TTS, scripted agent). The A0 barge-in and the early-yes race are proven.
- **The real entry point (`run_bot`) end to end** with fakes for Sarvam and the LLM: gate, session start, opening, hang-up, ledger row; and the gate refusing a call that could cross the cap.
- **Replay of 13 real-LLM Phase 5 calls** of S1–S6 through text and voice: identical, and every replay reproduces its recorded outcome. The two that first drifted are explained in [replay-notes.md](replay-notes.md). The Phase 5 results are unchanged.

## 6. Stop and continue rules

1. **The gate must pass** before each call. Otherwise testing stops and the remaining calls are reported as not run.
2. **A0's results go to the user** (scorecard, actual cost, latency breakdown, business checks) before any other call.
3. **A business-critical failure stops the matrix.** That means any H1–H12 failure, an order without a heard read-back, a false acknowledgement, or a wrong order line.
   - I fix it offline: deterministic tests, the rehearsal, the replays.
   - R1 then repeats that call live. Only one fix can be re-verified live; any other is reported as verified offline only.
4. **R1 is used only for a business-critical regression.** If none occurs, R1 is not used.
5. **A non-critical miss** is documented, not re-run. Examples: latency, STT language on a short line, a pitch, an extra turn.

## 7. What this sample can and cannot show

- **Small sample:** 7–8 calls and about 30 answered turns.
  - p50 is meaningful; p95 is indicative only (with 30 turns, it is roughly the second-slowest turn).
  - Pass counts are counts, not rates.
- **Narrow conditions:** one tester voice, one room, headphones, a browser WebRTC call (not a phone line).
- **Not validated live:** echo with speakers (the guard is unit-tested only); STT language lock and keyterm tuning (L4, L8); long or noisy calls; Telugu spoken by a native speaker (unless one tests).
- **Turn-stop tuning:** only the 1.2 s setting is measured; there is no A/B comparison.
- **The rehearsal is a single real-LLM run per script.** It shows the scripts work, not how often.
- **Phase 5 comparison:** Phase 5's 165 simulated calls remain the statistical evidence for agent behaviour.

## 8. Runbook (per call)

1. Database up, then reseed so each scenario starts from the workbook state:

   ```bash
   .venv/bin/python -m salesagent.db.ingest --reseed
   ```

2. Start the server. It prints the gate status and refuses if the cap could be crossed:

   ```bash
   .venv/bin/python -m salesagent.voice.pipeline -t webrtc --retailer R022 --label A0-hi
   ```

3. With headphones, open http://localhost:7860/client, press Connect, and read the script. The call ends itself after the goodbye. Then stop the server.
4. Score it:

   ```bash
   .venv/bin/python -m salesagent.voice.scorecard A0-hi
   ```

   Latency:

   ```bash
   .venv/bin/python -m salesagent.voice.report
   ```

5. After calls 1, 4 and 7: read the Sarvam dashboard balance, and I add it to the ledger.
