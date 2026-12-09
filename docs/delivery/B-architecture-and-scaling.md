# Deliverable B: Product and technology architecture, and the roadmap to 5 lakh outlets a day

**Labels:**

- **Measured** figures come from this repository's runs, with the file named.
- **Assumed** figures are planning inputs, to be checked in a pilot.
- **Proposed** describes production design that is not built.

## 1. The prototype's stack (built and tested)

| Layer | Choice | Why (decision record) |
|---|---|---|
| Voice interface | Browser WebRTC (Pipecat SmallWebRTC) for the prototype. Telephony (SIP or PSTN) is proposed | The brief requires simulated or consent-based calling. Pipecat has telephony serializers for the production path (ADR-002) |
| Turn-taking | Pipecat: Silero VAD + Smart Turn v3 (silence fallback cut from 3 s to 1.2 s) | Phase 0 measured p95 3.9 s caused by the 3 s fallback (`docs/spikes/phase0-report.md`) |
| Speech-to-text | Sarvam **Saaras v4**, streaming, codemix mode, brand keyterms | Indic and Hinglish accuracy; per-utterance language detection (ADR-003) |
| Text-to-speech | Sarvam **Bulbul v3**, streaming; the voice and language follow the session language | 11 Indic languages; first audio 0.4–0.6 s measured live in Phase 0 |
| Language model | `sarvam-105b-conversations`, through an OpenAI-compatible API behind a small adapter (`agent/llm.py`) | 96.3% strict on 36 multilingual tool-calling cases; full response p50 0.23 s (Phase 0). The provider can be swapped |
| Conversation logic | A framework-free **agent core**: one tool-calling LLM plus a deterministic stage machine. Backend templates for every consequential outcome, output guards, a request ledger | ADR-001, 002, 014, 016, 017. Evaluated at 96.3% of valid calls with 0 hard violations (`docs/eval/2026-12-09-phase5-final.md`) |
| Voice bridge | Pipecat owns audio and turns; the bridge feeds each finished turn to the core in a worker thread and tracks real playback | ADR-018. Text/voice parity holds on 7 scripted calls and 13 replayed real-LLM calls |
| Recommendation engine | Deterministic, explainable rules: due by days of cover, a quantity cap, MOQ and live stock, cross-sell adjacency, trade-up | ADR-013; Deliverable C |
| Data integration | Postgres as the source of truth. A workbook ingestion with a data-quality report; live stock and price checks inside the order transaction; an **outbox** to the distributor OMS with an Idempotency-Key and retries | ADR-004, 010, 011 |
| Operations | A FastAPI dashboard (day plan, briefs, live calls, orders, cases, cost); a spend meter and gate | ADR-019 |

The diagrams are in [docs/architecture.md](../architecture.md): components, call lifecycle and voice turn. The execution flow of one call is traced in the study guide (`docs/interview/CORE_STUDY_GUIDE.md`).

```mermaid
flowchart LR
    subgraph Day before / morning
        DMS[(Distributor DMS:<br/>stock, prices, history)] -->|sync| PG[(Postgres)]
        PG --> SCH[Scheduler + call briefs]
    end
    SCH -->|call queue by window and priority| DIAL[Dialer]
    DIAL --> TEL[Telephony / WebRTC]
    TEL <--> VW[Voice worker: Pipecat + bridge + agent core]
    VW <-->|STT / TTS| SPEECH[Saaras / Bulbul]
    VW <-->|tool-calling LLM| LLM[LLM gateway]
    VW -->|state + events every turn; order transaction| PG
    PG -->|outbox| OMS[Distributor OMS]
    PG --> DASH[Dashboard, human queue, analytics]
```

## 2. What one call costs and consumes

| Quantity per connected call | Value | Source |
|---|---|---|
| Retailer turns | 4.1 mean | Measured, 165 simulated calls, Phase 5 final |
| LLM requests (agent) | 7.2 mean, 11 at p90 | Measured, same |
| Prompt tokens / output tokens | 19,532 (91% served from cache) / 245 | Measured, same |
| Agent + judge LLM cost | ₹0.13 at the highest published price; ₹0.03 at the current docs price | Measured tokens × `config/eval_pricing.yaml` |
| Characters spoken by the agent (TTS) | 568 mean, 798 p90 | Measured, Phase 5 transcripts |
| Connected call length | **2.0 min** | Assumed. The live voice calls will measure it (`docs/eval/voice-live/`) |
| Speech-to-text | ₹0.49/min, billed for the whole connection | Price list read 2026-12-09 |
| Text-to-speech, Bulbul v3 | ₹3.00 per 1,000 characters | Price list |
| Telephony | ₹0.50/min | **Assumed** (Indian cloud telephony, outbound) |

**Cost per connected call at list prices:**

| Item | Calculation | ₹ |
|---|---|---|
| STT | 2.0 min × 0.49 | 0.98 |
| TTS | 568 characters × ₹3/1,000 | 1.70 |
| LLM | at the highest price | 0.13 |
| Telephony (assumed) | 2.0 min × 0.50 | 1.00 |
| GST | 18% | |
| **Total** | | **≈ ₹4.5** |

An unanswered attempt costs about ₹0.3, which is ring time on telephony. That makes **about ₹19 lakh a day for 5 lakh outlets at list prices**: 4 lakh connected calls at ₹4.5, plus about 2.75 lakh unanswered attempts at ₹0.3 (§3).

**Reconciled with the live calls (2026-12-09).** The four live calls that got past identity cost **₹4.75 on average, with GST but without telephony** (`docs/eval/voice-live/ledger.jsonl`). The simulation-based model gives ₹3.32 for the same items, so like for like the live calls cost 43% more.

| Per connected call | Simulation-based | Live sample (n = 4) |
|---|---|---|
| Call length | 2.0 min (assumed) | 1.57 min |
| Characters the agent spoke | 568 | 972 |
| STT / TTS / LLM, before tax | ₹0.98 / ₹1.70 / ₹0.13 | ₹0.78 / ₹2.92 / ₹0.33 |
| Speech + LLM, with GST | ₹3.32 | ₹4.75 |
| + telephony at ₹0.5/min (assumed), with GST | ₹1.18 | ₹0.93 |
| **All-in** | **₹4.50** | **₹5.66** |

- **Main driver: TTS.** The live calls spoke 71% more characters: extra turns, re-asks and longer Telugu sentences. The LLM also used more requests per call.
- **STT was cheaper**, because the calls were shorter.
- **The denominator** excludes the 15-second wrong-party call; including it, the mean is ₹3.94.
- **Tax** is applied the same way on both sides.
- **LLM retries:** none are visible to the meter. Retried requests that fail are not billed by tokens.

The estimate is therefore stated as a range:

- **₹4.5–5.7 per connected call;**
- **≈ ₹19–23.5 lakh a day, or ₹5.6–7.0 crore a month, at list prices.**

`scripts/capacity.py` prints both. The live sample is small and its calls were demo-style, so neither end is a forecast; the pilot measures it.

**The levers, roughly in order of size:**

| Lever | Effect | Basis |
|---|---|---|
| Stream audio to STT only while the retailer speaks | Retailer speech is about 35% of a call (assumed), so about −60% on STT. Local VAD already runs in the pipeline | Assumed share |
| Cache the TTS audio of fixed template text (openings, closings, read-back phrasing) | About −30% on TTS (assumed share of characters that repeat) | Assumed share |
| Bulbul v4 Flash at ₹2.00 per 1,000 characters | −33% on TTS | List price; needs a quality A/B in Hindi, English and Telugu |
| Volume pricing at this scale, or self-hosted ASR and TTS on GPUs | Typically −40–60% | Assumed |

**Target: ₹1.5–2 per connected call**, about ₹6–8 lakh a day.

## 3. Capacity for 5 lakh outlets a day

Every number in this section and in §2 is recomputed from its inputs by `scripts/capacity.py`; change an assumption there to see its effect. Cross-checked on 2026-12-09, all figures agree within the rounding shown.

**Inputs (all assumed):**

- 5,00,000 outlets dialled a day.
- 65% answer the first attempt, and 43% of the rest answer the second. That is 80% connected, 4,00,000 conversations, within the 2 allowed attempts.
- Dial attempts: 6.75 lakh. Unanswered attempts: about 2.75 lakh.
- Connected call length 2.0 min, plus 0.5 min of ring time per unanswered attempt.
- That totals about **9.4 lakh call-minutes a day**: 8.0 lakh connected and 1.4 lakh ringing.

**The peak is set by retailers' calling windows, not by the 11-hour day:**

- **Measured on the workbook:** 40% of retailers prefer 17:00–19:00, 29% 12:00–14:00, 19% 15:00–17:00 and 12% 10:00–12:00 (`docs/data-quality.md` finding 12).
- **Peak concurrency:** 40% of 9.4 lakh minutes in 120 minutes is about **3,100 simultaneous lines**, about 2,700 of them in conversation. Design for **4,000 lines and 3,400 conversations**, with 25% headroom.
- The average across the day is about 1,400 lines. Shifting low-priority calls into quieter windows, with the retailer's consent, would cut the peak. Respecting preferred windows maximises connection rate, which is the trade-off.

**Load at peak: 4,000 lines, 3,400 conversations (derived from the per-call figures above):**

| Resource | Load at peak | Note |
|---|---|---|
| Telephony channels | 4,000 concurrent; about 40 dial attempts a second (40% of 6.75 lakh in 2 hours) | Several SIP trunks across providers and regions |
| STT streams | 3,400 concurrent | Needs an enterprise concurrency limit, or self-hosted ASR |
| Retailer turns | About 140 a second (a turn every 24 s per conversation) | |
| LLM requests | About 250 a second (1.76 per turn); about 0.7 M prompt tokens a second, 91% cacheable | Needs provisioned throughput or a self-hosted model with prefix caching. Plus a fallback provider |
| TTS | About 16,000 characters a second | Template audio cache first |
| Voice workers | **80** nodes of 8 vCPU for the 4,000 design lines, at an **assumed** 50 calls each (Silero VAD + Smart Turn ONNX per call), before redundancy | **Assumption; must be load-tested.** Autoscale on active calls, plus N+1 per zone |
| Postgres writes | About 850 rows a second (a state save plus about 5 event rows per turn). About 8 order transactions a second at peak (40% of 1.4 lakh orders in 2 hours) | One primary per region, `call_events` partitioned by day, read replicas for dashboards. Order transactions lock only the SKUs ordered for that distributor's stock |
| OMS submissions | About 1.4 lakh orders a day (assumed 35% conversion of 4 lakh conversations) | The outbox already retries idempotently; one worker pool per distributor |

## 4. Architecture changes to get there (proposed)

What stays the same is the agent core. It is stateless between turns: all state is saved to Postgres after every turn, and the core has no framework dependency. So it scales horizontally inside the voice workers, unchanged. The Phase 5 evaluation keeps describing the production agent.

1. **Telephony in place of WebRTC.** Pipecat's Exotel or Plivo serializers, SIP trunks, recording, and a warm transfer to a human queue for escalations.
2. **Dialer and queue.** The scheduler writes a per-window, per-region call queue (Kafka or SQS). A rate-limited dialer pulls from it, respecting each retailer's window, the attempt limit, do-not-call and TRAI rules.
3. **Stateless voice workers on Kubernetes,** autoscaled on active-call count, spread across zones. A crashed worker loses only the live audio. The session state survives, and the call can be marked DROPPED with its open requests logged (`hang_up`, already built).
4. **A model gateway** for LLM, STT and TTS: per-provider rate limits, a fallback provider, prompt caching, and per-call cost metering (the prototype's meter generalised).
5. **Data:**
   - a nightly DMS sync of history and briefs;
   - intra-day stock and price updates, with the live check at commit kept;
   - regional Postgres primaries, partitioned events, and an analytics replica or warehouse.
6. **Observability:** per-stage latency (the bridge already records it), STT quality sampling, outcome and conversion dashboards, cost per order, and alerts on hard-invariant events.
7. **Continuous evaluation:**
   - the Phase 5 simulator in CI on every prompt or model change, with a budget;
   - canary rollout by region;
   - human QA on a call sample.

## 5. Rollout

| Stage | Scale | Exit criteria |
|---|---|---|
| Pilot | 1 distributor, 2 languages, about 2,000 outlets, 4 weeks; A/B against human telecalling in matched beats | Order conversion ≥ human; complaint and dispute rate ≤ human; cost per order |
| Region | 10 distributors, 20,000 outlets a day | p95 latency, concurrency limits, the OMS integrations hold |
| State | 1 lakh outlets a day, more languages (a config change plus template review) | Unit economics at volume pricing |
| National | 5 lakh outlets a day | Multi-region, multiple providers |
