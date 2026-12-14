# Speaker notes: 20-minute interview presentation

The slides are kept light on purpose. Calculations, references and details live here.

**Decks:**

- `solution-presentation.pdf`: 5 slides, about 12 minutes.
- `scalability.pdf`: 3 slides, about 7 minutes.
- About 1 minute spare.

**Labels used on the slides:**

| Label | Meaning |
|---|---|
| **Measured** | Shown in this prototype's runs |
| **Data** | Computed from the challenge workbook |
| **Estimate** or **assumed** | A planning input the pilot must confirm |
| **Proposed** | Designed, not built |
| **Mock** | Stands in for a production system |

| Slide | Minutes | One sentence to land |
|---|---|---|
| S1 Problem and result | 1.5 | One working agent covers reach, replenishment, cross-sell and languages, and its numbers are measured |
| S2 Architecture | 3.5 | The LLM handles language; code owns money, consent and trust |
| S3 Business logic | 2.5 | Every sales decision is an explainable rule with its threshold in config |
| S4 Stack and integrations | 1.5 | Clear line between real, mocked and proposed |
| S5 Evaluation | 3 | Failures found by measurement, fixed in code, re-measured |
| Scalability 1 Rollout | 2 | Scale only when each gate is passed; the pilot measures the business KPIs |
| Scalability 2 Architecture and capacity | 3 | Live calls are pinned and stateful; call state is shared and persisted; capacity is an estimate |
| Scalability 3 Languages and cost | 2 | New languages and regions are configuration and data; cost is a range, levers are targets |

---

## Solution slide 1: Problem and result (1.5 min)

**Say:**

- Marico's General Trade reach is limited by telecaller capacity, about 100 calls a day each. That figure is an assumption.
- Retailers run out between visits, and calls rarely expand the assortment. Retailers speak many languages.
- We built a working voice agent:
  - it calls in Hindi, English or Telugu;
  - it pitches what is actually due;
  - it orders only after a full read-back and an explicit yes.
- **The five numbers are all measured:**
  - 96.3% of valid simulated calls pass;
  - 0 hard-rule violations;
  - 13 of 14 fresh holdout calls pass;
  - 3 live voice orders were placed;
  - 542 automated tests.

**If asked:**

- **What are the "valid" calls?** 157 of 163. Of 165 calls run, two were invalid because the simulated retailer broke its script; counting them, the raw rate is 95.2%. The baseline was 68 of 156 valid calls, which is 43.6%.
- **What failed in the holdout?** HX5 in Telugu. The retailer refused, and the agent recorded do-not-call instead of a plain decline. That is the cautious direction: nobody was called against their wishes. The holdout scenarios were committed before the last fixes were written and have not changed since.

## Solution slide 2: Hybrid architecture (3.5 min)

**Say, following the diagram from left to right:**

- **Voice pipeline:** Pipecat handles audio, voice detection and turn-taking, with Sarvam Saaras v4 for speech-to-text and Bulbul v3 for text-to-speech.
- **Voice bridge:** passes one finished turn at a time to the agent core. It records whether the read-back actually played in full. A read-back the retailer talked over doesn't count.
- **Agent core:** plain Python, the same code for text, simulation and voice. That is why simulation results transfer to voice.
  - The **LLM** (sarvam-105b) understands code-mixed speech and proposes tool calls.
  - **Deterministic control** decides which stage the call is in and which tools are allowed. Guards remove unbacked claims, and backend templates speak every outcome: opening, read-back and confirmations.
- **Backend tools:** 10 typed tools that check stock, units and prices against PostgreSQL. An order is one transaction, with stock and price re-checked under row locks. An outbox delivers it to the OMS with an idempotency key; the OMS is a mock.

**The central message:** the bottom line on the slide. With the rules only in the prompt, the baseline had 20 hard violations, including saying "order placed" when there was no order. With the rules in code: 0.

**Why not alternatives:**

- **A free agent** can say things that cost money or trust.
- **A rigid IVR** cannot handle "आधा लीटर", "dozen" or a change of mind.

**References:**

- ADR-001: the hybrid design.
- ADR-016: backend templates and guards.
- ADR-017: the request ledger.
- ADR-018: the voice bridge.
- ADR-010: the outbox.

## Solution slide 3: Business logic (2.5 min)

**The five decisions, in order.** Thresholds are in `config/business_rules.yaml`.

1. **Retailer selection** (`scheduler.plan_day`):
   - do-not-call, or a suppression awaiting review → never called;
   - an AI callback booked for today → called at the agreed time;
   - language not enabled → the human queue;
   - otherwise called in the preferred window, ordered by value due.
2. **Replenishment** (`rules.due_reason`):
   - days of cover = last order quantity ÷ (monthly average ÷ 30);
   - due when days since the last order ≥ days of cover;
   - the top 3 by value are pitched;
   - stock is checked *before* pitching, and an out-of-stock item gets a substitute (same product in another pack, then the same category).
   - Example of a reason the agent says aloud: "Last ordered 31 days ago; that order lasts about 24 days."
3. **Quantity** (`rules.suggest_quantity`):
   - need = monthly average × the retailer's usual days between orders ÷ 30;
   - capped at 1.5 × the larger of the last two orders;
   - at least the MOQ, at most live stock;
   - "10 boxes" of a piece-sold item → ask, never guess;
   - an unusually large quantity (more than 3 × the monthly average) must be confirmed again.
4. **Cross-sell and upsell:**
   - one product the retailer has never bought, from their strongest category, only after the core order and only if in stock, starting at 2 units;
   - trade-up to a bigger pack when the monthly average is 10 units or more;
   - at most 2 unasked pitches a call, and never re-offer one that was declined.
5. **Escalation:**
   - a request for a person, or a complaint → a case plus a human callback;
   - 3 unclear answers to the read-back → no order, and a person calls;
   - the OMS keeps failing → a case;
   - a call cannot end while a request is open (the request ledger, ADR-017).

**The plan figures (data):** 38 AI calls carrying ₹1,87,588 due; 59 to people (54 with their language not enabled, 5 with no TTS voice); 3 do-not-call.

## Solution slide 4: Stack and integrations (1.5 min)

**Say:**

- The stack was chosen by Phase 0 measurement. sarvam-105b scored 96.3% correct tool calls on 36 multilingual cases. Note that this is a different 96.3% from the evaluation figure. TTS first audio was about 0.24 s at the live median.
- **Implemented:** live Sarvam APIs, ingestion, stock and price checks, the order record with outbox, callbacks and cases, the dashboard and spend meter, and browser voice calls.
- **Mock:** the OMS is a mock service. The outbox worker is tested against it but not deployed as a process, so demo orders show OMS status PENDING. The DMS is the static workbook, telephony is browser calls, and in evaluation the retailers are played by an LLM.
- **Proposed:** phone calls over SIP/PSTN (for example Exotel or Plivo) with warm transfer, DMS sync, a real OMS behind the same outbox, a CRM for the human queue, and TRAI DND/DLT scrubbing.

## Solution slide 5: Evaluation (3 min)

**Method:**

- An LLM plays the retailer across 25 scenarios in 3 languages.
- Every call is scored against the database by 12 hard invariants (H1–H12) plus scenario checks. No LLM judges the score.

**Chart:**

- Overall: 68/156 → 157/163 valid calls.
- English: 13/75 → 71/74. Hindi: 49/75 → 71/74. Telugu: 6/18 → 15/17.
- Per language, the counts are all calls run.

**Failure categories:** counts are calls failing the check, baseline → final, from `docs/eval/2026-12-09-baseline-vs-final.md`.

- **"Order placed" said before it was** (H11), 17 → 0. Fix: outcomes are spoken by backend templates, and a guard strips unbacked claims.
- **Wrong reply language**, 50 → 2. Fix: a language policy, a set-language tool and a rewrite pass.
- **Callback not booked**, 9 → 0. Complaint not logged: 5 → 0. Fix: the request ledger.
- **Pushy pitching**, 7 → 4. Fix: pitch caps and an offer guard.

**Live voice (measured, small sample):**

- 5 paid calls, ₹21.40 in total including text rehearsals.
- Orders: Hindi ₹1,640; English ₹1,560 (out of stock → substitute); Telugu ₹1,368 (quantity changed mid-call).
- One call stopped at the character limit with no order. In another, speech-to-text misheard the shop name, so the agent disclosed nothing.
- Latency over 30 turns: p50 1.13 s, p95 2.77 s, above the 2.5 s target. The causes are the Smart Turn 1.2 s fallback and occasional slow first audio from TTS.

**A live failure and its fix:**

- **Failure:** the agent pitched "Saffola Gold 5 litre, 6 pieces?" and the retailer answered "2 piece चाहिए". The evidence rule wanted a yes or the product named, so it refused the item.
- **Fix:** a quantity with no "no", answering an offer of exactly one product and pack, counts as asking for it. 6 regression tests; validated in the next live call (R1).
- **Second fix:** "half litre" now resolves to the 500 ml pack. 29 parser tests and the agent tests cover it, but it is not yet exercised live.

## Scalability slide 1: Phased rollout (2 min)

**Say:**

- Each phase has an exit gate.
- **Pilot:** 1 distributor, about 2,000 outlets, 2 languages, 4 weeks, A/B against human telecallers. It adds telephony, DMS sync, a real OMS behind the outbox, a CRM queue, and consent and DND.
- **Gate:** conversion at least the human rate, disputes no higher than the human rate, zero hard-invariant events.
- **Then:** region (about 20,000 outlets a day), then state (about 1 lakh, more languages), then national (5 lakh).

**Pilot KPIs, all proposed measurements:**

| KPI | Measured as |
|---|---|
| Reach | Due outlets called in their window ÷ due outlets |
| Conversion | Orders ÷ connected calls |
| AOV | ₹ per order, and cross-sell attach rate |
| Cost per order | Metered call cost (the meter is built) ÷ orders |

Say plainly: **no business KPI has been measured; the data is synthetic.**

## Scalability slide 2: Distributed architecture and capacity (3 min)

**Say:**

- **Two kinds of state.** A live call (media stream, voice detection, turn state) is stateful and stays on one voice worker for its whole length. Call state (session, cart, read-back status, events, orders) is written to PostgreSQL after every turn; that part is built.
- **If a worker dies,** the audio is lost but not the state: the call ends DROPPED with its open requests logged. That is built too.
- **Proposed around the core:** a per-window call queue and dialer (windows, attempts, DND), telephony, autoscaled voice workers, and a model gateway (rate limits, fallback providers, prompt caching). Plus regional PostgreSQL partitioned by day, and per-distributor OMS endpoints.

**Capacity** (`scripts/capacity.py`; assumptions: 5 lakh dialled, 80% connect, 2.0 min a call, 40% of calls in the 17:00–19:00 window, 50 calls per 8-vCPU worker):

- Connected calls: about 4,00,250 a day. Call-minutes, including ring time: 9,37,875.
- **Little's law on the peak window:** about 3,126 concurrent calls; × 1.25 headroom ≈ 3,900, so design for 4,000.
- Workers: 4,000 ÷ 50 = **80**, before redundancy. Add spare capacity per zone.
- LLM: about 244 requests a second at design load (7.2 a call, measured in simulation); about 91% of prompt tokens are cacheable.
- Orders: about 1,40,088 a day at an assumed 35% conversion; 7.8 a second at peak; about 834 database rows a second.
- **Provider rate limits bind first.** Everything here must be load-tested.

## Scalability slide 3: Languages, regions, unit cost (2 min)

**Languages:**

- Templates and yes/no word lists live in `config/languages.yaml`: no code change.
- Each new language gets native-speaker review, then a per-language evaluation in the simulator, before it is enabled.
- 54 of 100 workbook retailers go to people today only because their language isn't enabled.

**Regions:** the retailer → distributor mapping selects stock, prices and the OMS endpoint. Calling windows and DND are per retailer; TRAI compliance is per circle.

**Cost per connected call, with GST, at list prices:**

| | Simulation-based | Live sample (4 calls past identity) |
|---|---|---|
| Speech-to-text | 2.0 min × ₹0.49 = ₹0.98 | 1.57 min |
| Text-to-speech | 568 characters × ₹3/1,000 = ₹1.70 | 972 characters (more re-asks, longer Telugu) |
| LLM | ₹0.13 | ₹0.33 |
| Telephony | 2.0 min × ₹0.5 (assumed) = ₹1.00 | ₹0.79 before GST (₹0.93 with) |
| Total × 1.18 GST | **₹4.50** | **₹5.66** |

The live sample's speech and LLM alone came to ₹4.75 with GST, before telephony. Hence the range **₹4.5–5.7**.

**Derived figures:**

- **Daily:** 4 lakh connected calls × ₹4.5–5.7, plus about 2.75 lakh unanswered attempts × ₹0.29 ≈ **₹19–23.5 lakh a day**, or ₹5.6–7.0 crore a month.
- **Human telecaller:** ₹30,000 a month ÷ (100 calls × 26 days) ≈ ₹11.5 a call. At 35% conversion that is ₹33 an order.
- **AI per order:** ₹4.5–5.7 ÷ 0.35 = **₹13–16**. Break-even with a human is at 14–17% conversion.
- **Levers** (targets, not achieved): send audio to STT only while the retailer speaks, cache the audio of template phrases, a cheaper TTS after an A/B test, volume pricing. Target ₹1.5–2 a call, ≈ ₹6–8 lakh a day, ₹4–6 an order.

**Quality at scale:** the rules stay in code. Add hard-invariant alerts, the simulator in CI before each release, and human QA on a sample of calls. This makes errors visible quickly; it does not guarantee zero.

---

## Likely questions

| Question | Answer |
|---|---|
| Why not let the LLM do everything? | The baseline measured it: 20 hard violations with rules in prompts, 0 with rules in code |
| What if the LLM hallucinates a price? | It cannot speak one. Prices come from tools and templates, and guards strip unbacked claims |
| Double orders on retry? | Session id + cart version as the idempotency key; the outbox and the mock OMS de-duplicate |
| Is it production-ready? | No. Prototype on synthetic data; telephony and OMS are mocked; live sample of 5 calls; capacity not load-tested |
| Biggest open risk? | Real-world speech-to-text accuracy and p95 latency on phone audio; the pilot measures both |
