# Slide content for review

Edit the text here. I will apply your changes to the HTML and rebuild the PDFs (`python3 docs/submission/build_slides.py`).

**Layout:** every slide is 16:9 (13.33 × 7.5 in), on a white background. From top to bottom each has:

1. a small red **kicker** line (all caps);
2. a large navy **title**;
3. an optional grey **lede** sentence;
4. the body: cards in a grid, a table or a flow diagram;
5. optional blue **band** boxes for key messages;
6. a grey **footer**: the source files on the left, the page number on the right.

**Tags** (small coloured pills) mark the status of a figure or item:

- **measured** (blue)
- **built** (green)
- **proposed / next / load test / assumed** (amber)

---

## Deck 1: Solution presentation (5 slides): `solution-presentation.pdf`

### Slide 1: Problem and solution

**Layout:** kicker, title, lede, then **four cards in one row**.

- **Kicker:** Marico AI Sales Transformation · build challenge
- **Title:** An AI sales representative that calls kirana retailers
- **Lede:** A working voice agent that phones a retailer in Hindi, English or Telugu. It recommends what is due from their purchase history, checks live distributor stock and billing prices, and captures an order only after reading it back word for word and hearing an explicit yes. The order is then sent to the distributor's order system.

**Cards:**

| Sells like a person | Understands the retailer | Safe by construction | Evidence |
|---|---|---|---|
| • Confirms the shop before disclosing anything • "Your last Parachute order should have run out" • One cross-sell, at most two pitches, never re-offers after a no | • Code-mixed Hindi, English, Telugu; switches language • "आधा लीटर", "dozen", "10 boxes" (asks, never guesses) • Changes mid-order, complaints, "not today" | • Prices, stock and outcomes come from the backend, never the LLM • Read-back must be *heard in full*; a barge-in voids it • Do-not-call honoured at once | **96.3%** (large) of valid simulated calls passed, **0** hard-invariant violations [measured] · Fresh holdout 13/14 · 500+ automated tests · live orders in Hindi, English, Telugu |

**Footer:** Synthetic data · prototype | 1 / 5

### Slide 2: Solution architecture

**Layout:** kicker and title, then a **five-box horizontal flow** (coloured boxes joined by ⇄), then **three cards**, then one band.

- **Kicker:** Solution architecture
- **Title:** Pipecat handles audio; a tested agent core handles every decision

**Flow boxes:**

| # | Box title | Box text |
|---|---|---|
| 1 | Retailer | Browser call (WebRTC) today · SIP / PSTN telephony next |
| 2 | Voice layer (Pipecat) | Silero VAD + Smart Turn · Saaras v4 speech-to-text · Bulbul v3 text-to-speech |
| 3 | Voice bridge | One turn at a time · Read-back heard in full? · Barge-in, echo, duplicates · Spend meter and gate |
| 4 | Agent core | LLM converses and picks tools · Stage machine: VERIFY → ORDER ⇄ CONFIRM → END · Guards, templates, request ledger |
| 5 | Postgres | Retailers, catalogue, live stock, prices, carts, orders, events |

**Cards:**

- **Before the call:** The **scheduler** decides who to call and when: due value, preferred window, do-not-call, attempts, language. A **call brief** per retailer: what is due, how much, cross-sell, out-of-stock substitutes.
- **During the call:** The LLM talks; **10 typed tools** do the work. Each stage limits what the LLM may do. Backend **templates** say every consequential sentence (read-back, order placed, callback time, complaint noted). **Guards** remove unbacked claims.
- **After the call:** The order commits in **one transaction** (lock stock, re-check price, decrement, write the order). An **outbox** sends it to the OMS with an Idempotency-Key and retries. Everything shows on the **dashboard**.

**Band:** **Key decision (ADR-001/016/018):** hybrid, not a free agent. If an error would cost money, consent or trust, code owns it. The LLM converses; deterministic code decides, validates and speaks the outcome. The same core runs text, simulation and voice, so the evaluation describes the voice agent.

**Footer:** Diagrams: docs/architecture.md · decisions: docs/decisions.md (ADR-001 to 019) | 2 / 5

### Slide 3: Technology stack

**Layout:** kicker and title, then a **three-column table** (navy header).

- **Kicker:** Technology stack
- **Title:** Chosen by measurement in a Phase 0 spike

| Layer | Choice | Why (measured where marked) |
|---|---|---|
| Voice framework | Pipecat 1.18 (Python) | Turn-taking, interruptions, streaming STT/TTS, telephony serializers for production |
| Speech-to-text | Sarvam Saaras v4, streaming, code-mix | Indic + Hinglish as spoken, per-utterance language detection, brand keyterms [p50 0.36 s live] |
| Text-to-speech | Sarvam Bulbul v3, streaming | 11 Indic languages, natural voice [first audio 0.24 s p50 live] |
| Language model | sarvam-105b-conversations, behind a one-class adapter | 96.3% strict on 36 multilingual tool-calling cases; full response p50 0.23 s [Phase 0]; provider swappable |
| Turn detection | Silero VAD + Smart Turn v3 (1.2 s fallback) | The default 3 s fallback made p95 3.9 s; now p95 2.77 s end-to-end over 31 live turns [live] |
| Conversation logic | Framework-free agent core (no LangGraph) | One source of truth; testable without audio; ADR-002 |
| Recommendations | Explainable rules (days of cover, caps, MOQ, stock, adjacency) | History is one summary row per SKU: rules beat ML here, and every suggestion has a reason (ADR-013) |
| Data & ops | Postgres 17, FastAPI dashboard, pytest (496+ tests), simulator harness | Transactions, idempotency, concurrency control; LLM-played retailers checked against the database |

**Footer:** Evidence: docs/spikes/phase0-report.md · docs/eval/ · docs/eval/voice-live/results.md | 3 / 5

> Note: slide 1 says "500+ automated tests" and this slide says "496+". I will set both to the final suite's count.

### Slide 4: Key integrations

**Layout:** kicker and title, then **six cards in a 3 × 2 grid**, each with a status tag.

- **Kicker:** Key integrations
- **Title:** Data in, orders out, people in the loop

**Distributor data** [built]:

- Workbook ingestion with a data-quality report (13 findings)
- Retailer → distributor mapping for every stock check
- **Live stock and billing price** checked before suggesting, and again at commit, inside the order transaction
- Production: nightly DMS sync + intra-day stock [proposed]

**Order management** [built]:

- Structured order: retailer, distributor, SKUs, quantities, billing prices, value, the retailer's confirming words
- **Outbox**: Idempotency-Key, retries with backoff, failures become cases for a person
- Mock OMS that de-duplicates; tested end to end

**Speech and LLM APIs** [built]:

- Sarvam STT, TTS and LLM through thin adapters
- **Spend meter + gate**: every call metered (STT, TTS, LLM, tax); calls refused when a cap could be crossed
- Per-turn latency recorded for every call

**Human team** [built]:

- Human queue: unsupported languages, person requests, complaints, unconfirmed orders, unverified do-not-call
- Callbacks booked at the time the retailer chose
- A call can't end with a request unhandled (ADR-017)

**Operator dashboard** [built]:

- Day plan, call briefs, live transcript (template vs LLM), tool trace, cart, order JSON + OMS status, cases, callbacks, latency, cost
- No business logic in the page

**Telephony** [next]:

- SIP / PSTN through Exotel or Plivo via Pipecat serializers; warm transfer to a person
- TRAI DND/DLT scrubbing, consent, recording disclosure (the AI disclosure is already the uninterruptible opening)

**Footer:** Business logic: docs/delivery/C-business-logic.md | 4 / 5

### Slide 5: Reliability and results

**Layout:** kicker and title, then **three cards**, then **two bands**.

- **Kicker:** Reliability and results
- **Title:** Measured, not assumed

**Simulated suite** [measured]:

- 25 scenarios (19 workbook + 6 surprise), Hindi, English, Telugu; an LLM plays the retailer; checked against the database.
- Baseline **44%** → final **96.3%** (large) of valid calls.
- Hard violations **20 → 0**; fresh holdout **13/14**.

**Hard invariants H1–H12:**

- No order without a full read-back and an explicit yes
- Never above stock; billing prices only
- Nothing disclosed before identity
- No false "order placed" or "complaint noted"
- Do-not-call cancels callbacks

**Live voice** [measured]:

- 5 paid calls: orders placed live in Hindi, English and Telugu; out-of-stock and quantity-change scenarios passed
- Speech end → first audio over 31 turns: **p50 1.13 s, p95 2.77 s** (tail: turn detection, TTS)
- A live call found two real bugs, both fixed with regression tests; one validated live
- Text/voice parity: 7 scripted + 13 replayed real calls identical

**Bands:**

1. **Surprise scenarios:** Hindi→English 6/6 · out of stock 6/6 · complaint 6/6 · quantity change 5/6 · "10 boxes" 6/6 · refuses, agrees to callback 6/6 (simulated). Live voice: S2 (English) and S4 (Telugu) passed; others text-tested. Barge-in proven offline, not yet live. docs/eval/voice-live/results.md.
2. **Known limits:** synthetic data; browser calls, not telephony; a small live sample (p95 indicative); three languages enabled (others are a config change plus review).

**Footer:** docs/eval/2026-12-09-phase5-final.md · docs/delivery/README.md (requirement cross-check) | 5 / 5

---

## Deck 2: Scalability approach (3 slides): `scalability.pdf`

### Slide 1: Rollout path

**Layout:** kicker, title, lede, then a **four-column table**, then one band.

- **Kicker:** Scalability approach · 1 of 3
- **Title:** From one distributor to 5 lakh retailers a day
- **Lede:** The agent core is stateless between turns: all call state is saved to Postgres after every turn, and it has no framework dependency. It scales out unchanged inside voice workers, so the evaluated logic is the production logic. Each stage has an exit gate.

| Stage | Scale | What is added | Exit criteria |
|---|---|---|---|
| **Pilot** | 1 distributor, 2 languages, ~2,000 outlets, 4 weeks; A/B against human telecallers on matched beats | Telephony (SIP/PSTN), DMS sync, real OMS behind the outbox, human queue in CRM, consent and DND | Conversion ≥ human; disputes and complaints ≤ human; zero hard-invariant events; cost per order |
| **Region** | 10 distributors, ~20,000 outlets a day | Autoscaled voice workers, dialer and per-window call queue, model gateway with a fallback provider | p95 latency holds at concurrency; provider limits; OMS integrations stable |
| **State** | ~1 lakh outlets a day, more languages | Regional Postgres, partitioned events, analytics warehouse, continuous evaluation in CI | Unit economics at volume pricing; per-language quality |
| **National** | 5 lakh outlets a day | Multi-region, multi-provider (telephony, STT, TTS, LLM) | Availability, cost per order, assortment and AOV uplift |

**Band:** **Already built for scale:** stateless turns · one transaction per order with row locks · idempotent outbox (FOR UPDATE SKIP LOCKED) · optimistic session versioning · per-call cost and latency metering · a simulator for regression testing every prompt or model change.

**Footer:** docs/delivery/B-architecture-and-scaling.md · docs/delivery/E-production-roadmap.md | 1 / 3

### Slide 2: Capacity

**Layout:** kicker and title, then two halves. **Left half:** a 2 × 2 grid of big-number cards with a small note under it. **Right half:** one tall card.

- **Kicker:** Scalability approach · 2 of 3
- **Title:** Capacity: the peak is set by retailers' calling windows

**Left, big-number cards:**

| Big number | Text |
|---|---|
| **~3,100** | simultaneous lines at the 17:00–19:00 peak (40% of retailers prefer it [data]); **design for 4,000** |
| **~250/s** | LLM requests at peak (7.2 per call [measured]), 91% of prompt tokens cacheable |
| **~70** | voice workers of 8 vCPU at an assumed 50 calls each [load test] |
| **~8/s** | order transactions at peak; ~850 database rows/s; 1.4 lakh orders a day |

**Small note:** Inputs: 5 lakh outlets dialled; 80% connect within 2 attempts; 2.0 min per connected call; 0.5 min ring per unanswered attempt [assumed]. Every figure is recomputed by `scripts/capacity.py`.

**Right card, "Production architecture":**

- **Scheduler → per-window call queue** (Kafka/SQS) → rate-limited **dialer** respecting windows, attempts, DND
- **Stateless voice workers** on Kubernetes, autoscaled on active calls, across zones; a crashed worker loses only live audio. State survives, and the call ends DROPPED with open requests logged (built)
- **Model gateway**: per-provider rate limits, a fallback LLM/STT/TTS, prompt caching, cost metering
- **Data**: regional Postgres primaries, call_events partitioned by day, read replicas and a warehouse for analytics
- **Observability**: per-stage latency (built), outcome and conversion by language, alerts on any hard-invariant event
- **Quality**: the simulator and hard invariants in CI; canary releases by region; weekly human QA sample

**Footer:** docs/delivery/B-architecture-and-scaling.md §3–§4 | 2 / 3

### Slide 3: Geographies, languages, cost

**Layout:** kicker and title, then **three cards**, then one band.

- **Kicker:** Scalability approach · 3 of 3
- **Title:** Across geographies and languages, at a falling unit cost

**Languages: a config change, not code:**

- Bulbul speaks 11 Indic languages; Hindi, English and Telugu are enabled
- Adding one = templates (opening, read-back, closings), confirmation and decline words, reviewed by a native speaker, in config/languages.yaml
- On the workbook, **54 of 100** retailers wait in the human queue only because their language isn't enabled yet [data]: the biggest coverage lever

**Geographies:**

- Retailer → distributor mapping drives stock, prices and the OMS endpoint, so each region plugs in its own distributors
- Calling windows and do-not-call are per retailer; TRAI compliance per circle
- Regional deployment keeps latency and data residency local

**Unit economics:**

- **₹4.5** (large) per connected call at list prices [measured usage] × [assumed telephony]
- → **₹1.5–2** (large) with levers: stream STT only while the retailer speaks, cache template audio, Bulbul v4 Flash, volume pricing or self-hosting
- Human telecaller ≈ ₹11.5 per connected call (assumed). AI breaks even at ~14% conversion.

**Band:** **What makes it safe to scale:** the rules that protect retailers and Marico are code, not prompt text. Read-back and an explicit yes before any order, live stock and billing prices, do-not-call, and no false acknowledgements hold for every call, at any volume, in any enabled language.

**Footer:** docs/delivery/D-business-impact.md (assumptions labelled) | 3 / 3
