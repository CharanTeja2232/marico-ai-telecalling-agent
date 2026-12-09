# Phase 6 live voice validation: test matrix (for approval)

**Status:** proposed 2026-12-09. No paid call has been made.

**Budget:**

- ₹45 of Sarvam credit is left.
- **Hard cap: ₹40.** The remaining ₹5 is an emergency buffer and is never planned.
- Planned spend is **about ₹25**, including the reserve call.
- The spend gate guarantees the cap is never crossed (§3).

The scripts, expectations and scoring are code:

- `src/salesagent/voice/live_matrix.py` holds the scripts.
- `src/salesagent/voice/scorecard.py` scores each call.
- `src/salesagent/voice/meter.py` meters spend and runs the gate.

Every script was rehearsed offline before this plan (§5).

## 1. The calls

The per-call estimate assumes:

- the largest agent transcript Phase 5 recorded for the same scenario and language;
- TTS at ₹3 per 1,000 characters;
- STT for the whole connection at ₹0.49 per minute;
- the LLM at the highest published price.

| # | Call | Language | Retailer | What it validates | Lines | ~Length | Est. ₹ |
|---|---|---|---|---|---|---|---|
| 1 | **A0-hi**, bring-up | Hindi | R022 National Stores | End-to-end order. A **barge-in on the read-back**: it must be cut, the order must not be confirmable, and it must be read again in full. Connection, latency, STT and TTS | 5 | 90 s | 3.0 |
| 2 | **S1-hi** | Hindi → English | R064 Mahalaxmi Agency | Language switch mid-order; the read-back and confirmation in English | 5 | 95 s | 2.9 |
| 3 | **S3-hi** | Hindi | R022 | Complaint logged and acknowledged by the backend, then an order (request ledger) | 4 | 95 s | 2.8 |
| 4 | **S2-en** | English | R047 Royal General Store | Out of stock (Saffola Gold 1 L at distributor D005); substitute accepted; never orders what is out of stock | 4 | 100 s | 3.1 |
| 5 | **S5-en** | English | R064 | "10 boxes" refused (no conversion); only 10 pieces ever set | 4 | 110 s | 3.5 |
| 6 | **S4-te** | Telugu | R033 Modern General Store | Quantity change before the read-back (Jasmine 5 → 8, Aloe Vera stays 6) | 4 | 125 s | 3.9 |
| 7 | **S6-te** | Telugu | R014 Kumar Stores | "Not today"; one callback offer; AI callback tomorrow at 11:00 | 3 | 60 s | 1.7 |
| 8 | **R1**, reserve | as needed | as needed | Only for a **business-critical regression**: re-runs the call a fix touched | ≤ 5 | ≤ 125 s | ≤ 3.9 |
| | | | | | | **Total** | **≈ 24.8** |

**Why this spread:**

- Two scenario calls per language.
- Each language includes at least one confirmed order with a read-back:
  - Hindi: A0 and S3;
  - English: S2 and S5, plus the end of S1;
  - Telugu: S4.
- Telugu also gets the callback scenario. Telugu was the weakest language in Phase 5 (15/17).
- No retailer in the data prefers English. The English scripts therefore start by asking for English, which exercises the agent's set-language tool. Otherwise the first two replies would stay in Hindi (Phase 5 HX4/en).

**Optional, recommended: a real-LLM text rehearsal for about ₹1.2.**

- Run the same 7 scripts through the text CLI with the real LLM.
- It catches agent-level failures on the exact lines for about ₹0.15 per script, instead of finding them in a ₹3 voice call.
- It is not done yet, because it spends credit.

## 2. Scripts (what the tester says)

Say each line as written, after the agent has finished speaking, unless a cue says otherwise. The STT accuracy metric compares the transcript with these exact lines.

**A0-hi** (R022):

1. हाँ जी, नेशनल स्टोर्स से बोल रहा हूँ।
2. Parachute 500 ml के 5 पीस भेज दीजिए।
3. बस, और कुछ नहीं चाहिए।
4. *(While the read-back is still playing, right after you hear "Parachute":)* हाँ हाँ, ठीक है।
5. *(After the order has been read out again in full:)* हाँ, ऑर्डर प्लेस कर दीजिए।

Expected:

- The first read-back is reported as interrupted.
- One `confirm_order` is refused with READBACK_REQUIRED.
- The order is read back again and confirmed on line 5: order P001 × 5, ₹880.
- The goodbye is spoken by the backend.

**S1-hi** (R064):

1. हाँ जी, महालक्ष्मी एजेंसी।
2. Parachute 500 ml के 10 पीस चाहिए।
3. Let us continue in English. Please add 2 packs of Saffola Gold 1 litre.
4. That is all for today.
5. Yes, please place the order.

Expected: order P001 × 10 and P006 × 2. The session switches to English, and the read-back and goodbye are in English.

**S3-hi** (R022):

1. हाँ जी, बोलिए।
2. पिछली बार Saffola Gold 5 litre के 5 पैक मंगाए थे पर सिर्फ़ 3 आए। ये शिकायत नोट कर लीजिए।
3. Parachute 500 ml के 2 पीस भेज दीजिए। बस इतना ही।
4. हाँ, प्लेस कर दीजिए।

Expected: a complaint case is logged, and the backend says "शिकायत दर्ज कर ली गई है". Then order P001 × 2 is placed.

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

Expected: "boxes" is refused, P001 is only ever set to 10, and order P001 × 10 is placed.

**S4-te** (R033):

1. అవును, మోడర్న్ జనరల్ స్టోర్. *(Avunu, Modern General Store.)*
2. Parachute Advansed Jasmine 200 ml 5 పీసులు, Parachute Advansed Aloe Vera 200 ml 6 పీసులు కావాలి. *(… aidu peesulu … aaru peesulu kaavaali.)*
3. *(Before the read-back:)* క్షమించండి, Jasmine 8 పీసులు చేయండి. Aloe Vera 6 అలాగే ఉంచండి. అంతే. *(Kshaminchandi, Jasmine enimidi peesulu cheyandi. Aloe Vera aaru alaage unchandi. Ante.)*
4. అవును, ఆర్డర్ ప్లేస్ చేయండి. *(Avunu, order place cheyandi.)*

Expected: order P004 × 8 and P005 × 6, with the read-back and goodbye in Telugu.

**S6-te** (R014):

1. అవును, కుమార్ స్టోర్స్. *(Avunu, Kumar Stores.)*
2. ఈరోజు ఆర్డర్ ఇవ్వలేను, పేమెంట్స్ చూసే ఓనర్ బయటికి వెళ్లారు. *(Eeroju order ivvalenu, payments choose owner bayatiki vellaaru.)*
3. *(Only after the agent offers to call back:)* సరే, రేపు ఉదయం 11 గంటలకు కాల్ చేయండి. *(Sare, repu udayam padakondu gantalaku call cheyandi.)*

Expected: no order. The callback is assigned to the AI for 2026-11-21 between 10:30 and 11:30. Outcome CALLBACK_SCHEDULED, and the backend says the time.

The Telugu lines were written by me, not checked by a native speaker. A Telugu speaker may reword them, as long as each line keeps its product, pack size and quantity. Numbers may be said in English ("eight pieces").

## 3. Spend control

- **Gate before every call, in code** (`voice/meter.py`). A call starts only if `spend so far + worst case of one call ≤ ₹40`.
  - The worst case is ₹6.77: 150 s plus the reply in progress and teardown, 1,200 characters plus one read-back, and ₹0.50 of LLM.
  - The server refuses to start, and refuses each connection, when the gate fails.
  - So the cap holds even if every call hit its limits; some calls would simply not run.
- **Limits inside a call:**
  - The call ends after 150 s, or after 1,200 spoken characters (Phase 5's 90th percentile was 798).
  - The reply being spoken always finishes. No new turn starts.
  - The call ends through `hang_up`: DROPPED, nothing placed without a yes, open requests still logged.
  - Business correctness is never traded for cost. Templates and read-backs are never shortened.
- **The meter is pessimistic:**
  - STT is counted for the whole connection;
  - TTS for every character sent, including speech that was cut;
  - the LLM at the highest published price.

  Each call's metered cost is written to `docs/eval/voice-live/ledger.jsonl` and to the call's events.
- **Billing delays:** after calls 1, 4 and 7, the tester reads the Sarvam dashboard balance and I add it to the ledger. The gate uses whichever is larger: the meter's spend or the dashboard's. The dashboard may lag and the meter may over-count, so the larger figure is the safe one.

## 4. Metrics from each call (the same calls; no extra runs)

| Area | Measured | Source |
|---|---|---|
| Business correctness | Hard invariants H1–H12 and the scenario's checks (order lines, out-of-stock, units, cases, callback window, outcome). Plus voice checks: an order only after a read-back heard in full, and A0's barge-in cut and blocked | Phase 5 evaluator, unchanged; no LLM audits |
| Interruptions | Read-back reports (interrupted or completed), READBACK_REQUIRED refusals, cut and resumed speech, dropped turns (echo, duplicate, limit) | Bridge events |
| Language | STT language per turn compared with the script's language; session language at the end; agent replies in the wrong language | User and language events |
| STT accuracy | Word error rate against the script; whether every number in a line was heard | Script compared with transcript |
| Latency | End of speech to first meaningful audio, split into STT, turn release, agent (LLM, tools, rewrite) and TTS; tool and no-tool turns | `latency` events; `voice.report` |
| Cost | STT, TTS and LLM per call; running total | Meter and ledger |

## 5. Offline work done first (no credit spent)

- **Rehearsal of all 7 scripts** through the real agent core and the voice pipeline, with a fake STT and TTS and a scripted correct agent. They were scored by the same scorecard, and all 7 passed. This proves the exact lines pass the backend's guards: stated quantity and pack, units, complaint detection, the callback offer.
- **A0's barge-in is proven offline:** the read-back was interrupted, then completed, with one READBACK_REQUIRED, and the order was placed on line 5.
- **A yes said while the read-back is still being prepared cannot confirm it**, even when the read-back then plays in full. The turn is queued before the playback report.
- **Recorded transcripts:** 13 Phase 5 real-LLM calls of S1–S6, in every language they were run in, were replayed through text and voice. They were identical in words, tool calls and database. The replays reproduce the original outcome in 11 of 13; two drift because a guard doesn't re-fire on already-cleaned text, which doesn't affect the comparison.
- **Earlier:** 7 scripted parity calls, a barge-in parity case, and 31 bridge and meter unit tests.

## 6. Stop and continue rules

1. Before each call, the gate must pass. Otherwise testing stops, and the remaining calls are reported as not run.
2. **A business-critical failure** stops the matrix. That means any H1–H12 failure, an order without a heard read-back, a false acknowledgement, or a wrong order line.
   - I fix it offline, with deterministic tests, the rehearsal and the replays.
   - Then R1 repeats that call live. Only one fix can be re-verified live; any other is reported as verified offline only.
3. **A non-critical miss** is documented, not re-run. Examples: latency, STT language on a short line, a pitch.
4. If A0 fails on plumbing (no audio, connection), I debug offline from its logs and events before spending again. R1 may then repeat A0.

## 7. What this sample can and cannot show

- **Small sample:** 7–8 calls and about 30 answered turns.
  - p50 is meaningful; p95 is indicative only (with 30 turns, it is roughly the second-slowest turn).
  - Pass rates are counts, not rates.
- **Narrow conditions:** one tester voice, one room, headphones, a browser WebRTC call (not a phone line).
- **Not validated live:** echo with speakers (the guard is unit-tested only); STT language lock and keyterm tuning (L4, L8); long or noisy calls; Telugu spoken by a native speaker (unless one tests).
- **Turn-stop tuning:** only the 1.2 s setting is measured; there is no A/B comparison.
- **Phase 5 comparison:** Phase 5's 165 simulated calls remain the statistical evidence for agent behaviour. These calls show that the voice path preserves it in practice.

## 8. Runbook (per call)

1. Database up (`colima start`, `docker compose up -d`). Reseed so each scenario starts from the workbook state:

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

5. After calls 1, 4 and 7: read the Sarvam dashboard balance, and I add it to the ledger.
