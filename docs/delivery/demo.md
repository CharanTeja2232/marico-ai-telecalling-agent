# Demo walkthrough (about 15 minutes)

The demo shows the agent handling the three surprise scenarios the panel picks, live in voice, with every effect visible on the dashboard. It then explains the logic behind it.

## Before the demo (10 minutes)

1. **Check the credit.** A ₹12 demo reserve is protected in `config/voice_budget.yaml`: validation calls could never use it.
   - Each demo call must have ₹10.53 of worst case free before it starts, under the ₹40 cap. The ₹12 reserve on its own therefore **guarantees one** demo call.
   - Three demo calls need about ₹17.7 left under the cap: ₹10.53 + 2 × ₹3.6.
   - The planned validation leaves more than that. Every start of the voice server prints exactly how many demo calls the gate will admit.
   - Actual metered costs are in `docs/eval/voice-live/ledger.jsonl`.

2. **Start the database and seed the workbook data.** Seeding resets stock, so every scenario starts from the workbook state:

   ```bash
   colima start
   ```

   ```bash
   docker compose up -d
   ```

   ```bash
   .venv/bin/python -m salesagent.db.ingest --reseed
   ```

3. **Open the dashboard** at http://localhost:8000:

   ```bash
   .venv/bin/python -m salesagent.api.main
   ```

4. **Prepare the room.** Use headphones and Chrome, and allow the microphone at http://localhost:7860/client when asked.

## 1. Business logic on screen (3 minutes, no cost)

On the dashboard:

- **Today's plan.** Show the 38 AI calls, ordered by each retailer's preferred window and then by value due; the 59 in the human queue (language not enabled); and the 3 skipped (do-not-call). This answers *when to call*.
- **Click R022 National Stores** to see its brief. It shows the pitch (due SKUs with their reason, such as "last ordered 31 days ago; that order lasts about 24 days"), suggested quantities, the cross-sell, and any out-of-stock regulars with substitutes. This answers *what to recommend, how much, and when to cross-sell*. The rules are in [C-business-logic.md](C-business-logic.md).

## 2. The three surprise scenarios, live (about 2 minutes each)

For each scenario the panel picks, start the voice server for the matching retailer. Each one is set up so the scenario's condition exists in the data.

| Scenario | Retailer | Why this retailer | What the retailer (presenter) says |
|---|---|---|---|
| S1 Hindi → English | R064 (hi) | Hindi preferred | Order in Hindi, then "Let us continue in English…" and add an item |
| S2 Out of stock | R047 (hi) | Distributor D005 has **0** Saffola Gold 1 L | "I need 10 packs of Saffola Gold 1 litre." Then accept the offered Saffola Active |
| S3 Complaint about the previous order | R022 (hi) | Any retailer | "Last time 5 Saffola Gold 5 L packs were ordered but only 3 came…", then a small order |
| S4 Quantity change midway | R023 (hi) or R033 (te) | P004 and P005 in stock | 5 Jasmine + 6 Aloe Vera, then "make Jasmine 8" |
| S5 10 boxes vs 10 pieces | R064 (hi or en) | Parachute is sold in pieces | "10 boxes of Parachute 500 ml". The agent asks; answer "10 pieces" |
| S6 Refuses, agrees to a callback | R023 (hi) or R014 (te) | Any retailer | "Not today, the owner is away." The agent offers a callback once; accept "tomorrow at 11" |

Start the voice server (shown on each brief in the dashboard too), then open http://localhost:7860/client:

```bash
.venv/bin/python -m salesagent.voice.pipeline -t webrtc --retailer R047 --label demo-S2 --demo --record
```

`--demo` lets the call use the protected demo reserve. `--record` saves a stereo WAV of the call in `docs/eval/voice-live/recordings/`: local, no API cost, and not committed to git.

Reseed between scenarios that order the same stock.

**While the call runs, point at the dashboard:**

- the transcript, with each line marked *backend template* (opening, read-back, confirmations) or *LLM*;
- stage and language;
- the tool trace, for example `set_cart_item` → OUT_OF_STOCK → alternatives;
- the cart.

**After the call:**

- the **order JSON** with its OMS payload (retailer ID, distributor ID, SKUs, quantities, billing prices, value, confirmation text) and its OMS status;
- cases (the complaint) and callbacks (the time agreed);
- the latency of each turn (speech end → first audio) and the call's metered cost.

Worth showing once, in any scenario: **talk over the read-back.** The agent should read it again, because an order is placed only on a yes given after a read-back heard in full. This is proven in offline tests but **has not yet been exercised in a live call**, so treat the demo as its first live check.

**If voice fails** (network or credit), there are two fallbacks:

- **Recorded calls:** play the WAV recordings of the live validation calls (`docs/eval/voice-live/recordings/`; local only, not in git) alongside their write-ups in `docs/eval/voice-live/results.md`.
  - Transcripts, scorecards, orders and costs are committed in `results.jsonl` and `ledger.jsonl`.
  - Those calls are **not** on the dashboard: `--reseed` drops every table, including call history, and the database has been reseeded since.
  - To show a call on the dashboard, make a new one.
- **Text call:** the dashboard's "Start text call" runs the same agent core with the real LLM, about ₹0.2 a call.

## 3. How it works (5 minutes)

1. **Architecture** ([architecture.md](../architecture.md)):
   - Pipecat handles audio and turn-taking;
   - a bridge passes each finished turn to a framework-free agent core;
   - the core is one tool-calling LLM inside a deterministic stage machine.
2. **Safety by construction:**
   - backend templates say every consequential outcome;
   - output guards remove unsupported claims;
   - the request ledger means a complaint or person request is never dropped;
   - the stock and price re-check and the order run in one transaction;
   - an idempotent outbox sends orders to the OMS.
3. **Evidence** ([eval/README.md](../eval/README.md)):
   - simulated suite: 44% → **96.3%** of valid calls, with 20 → **0** hard violations;
   - fresh holdout: **13/14**;
   - live voice calls: `docs/eval/voice-live/`.
4. **Scale** ([B-architecture-and-scaling.md](B-architecture-and-scaling.md)):
   - about 4,000 concurrent lines at the 17:00–19:00 peak for 5 lakh outlets a day;
   - about ₹4.5–5.7 per connected call at list prices (simulation-based to live-sample-based), ₹1.5–2 with the levers;
   - the rollout plan.
