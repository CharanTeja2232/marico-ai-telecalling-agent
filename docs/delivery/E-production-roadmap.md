# Deliverable E: From prototype to production

What exists today is a working, tested prototype:

- an agent core evaluated on 165 simulated calls (96.3% of valid calls, 0 hard violations) and a fresh holdout (13/14);
- voice built and tested offline, with live validation in progress;
- a dashboard;
- an idempotent OMS outbox.

This is what Marico would need to run it in production, in order of dependency.

## 1. Must have before any real retailer is called

| Area | Work | Why |
|---|---|---|
| **Consent and compliance** | TRAI commercial-communication rules (DND/DLT scrubbing, registered headers, calling hours); retailer consent to AI calls and recording; the AI disclosure, already the uninterruptible opening; a data-retention policy | Legal precondition. The brief requires consent-based calling |
| **Telephony** | SIP or PSTN through an Indian provider (Exotel, Plivo or Knowlarity) using Pipecat's serializers; caller ID; recording; **warm transfer** to a person | The prototype uses browser WebRTC |
| **Real data integration** | A DMS feed for history, stock and prices (nightly, plus intra-day stock); a real OMS endpoint behind the existing outbox; a retailer master with verified contacts | The workbook is a static snapshot. The live checks at commit are already built |
| **Human operations** | A human queue in the CRM for escalations, complaints, unverified do-not-call reviews and unconfirmed orders (all already created as cases and callbacks); a service level for callbacks | Escalation is only as good as the team behind it |
| **Language review** | Native speakers review every template and confirmation word list (opening, read-back, closings, acknowledgements) for Hindi, English and Telugu, then each new language | The templates speak with legal and commercial weight (ADR-014) |

## 2. Pilot (4 weeks): prove the economics

- **Scope:** 1 distributor, 2 languages, about 2,000 outlets, as an A/B against human telecalling on matched beats.
- **Measure:**
  - conversion, AOV, cross-sell acceptance and assortment;
  - complaint and dispute rate;
  - cost per order (already metered per call);
  - p50 and p95 latency (already recorded per turn);
  - STT accuracy on sampled calls.
- **Exit criteria:** conversion at least the human rate; disputes and complaints no higher; zero hard-invariant events.

## 3. Scale (Deliverable B §3–§4)

- **Infrastructure:**
  - stateless voice workers on Kubernetes, autoscaled on active calls;
  - a dialer driven by a per-window queue;
  - a model gateway (rate limits, fallback LLM, STT and TTS providers, caching, cost metering);
  - regional Postgres, partitioned events, an analytics warehouse.
- **Cost levers:** stream audio to STT only during retailer speech, a template TTS audio cache, volume pricing or self-hosted ASR and TTS. The target is ₹1.5–2 per connected call.
- **Concurrency to design for:** about 4,000 lines at the 17:00–19:00 peak.

## 4. Quality and safety in operation

- **Continuous evaluation:**
  - the Phase 5 simulator and hard invariants run in CI on every prompt, model or config change, with a budget;
  - a fresh holdout per release;
  - canary rollout by region.
- **Monitoring:** hard-invariant events (an order without a heard read-back, false acknowledgements) page someone, as do latency, cost per call and outcome mix by language.
- **Human QA:** weekly review of a call sample, feeding new simulator personas.
- **Model risk:** pin model versions, keep a fallback provider (the `LLMClient` adapter makes the switch one class), and re-run the evaluation suite before any switch.

## 5. Improvements already identified (from the evaluation and the live run)

**From the Phase 5 residuals (`docs/eval/2026-12-09-phase5-final.md`):**

- Language rewrites have a p95 of 2.26 s. Fewer are needed if the STT language is trusted faster on long utterances (plan item 9).
- On the first turn, an English speaker hears Hindi templates (HX4).

**From the voice work:**

- Measure and tune turn stop (Smart Turn at 1.2 s).
- Echo with speakers (the guard is unit-tested only).
- Lock the STT language to the session vs auto-detect (L4).
- Keyterm effects (L8).
- Add a filler phrase only if the measured p95 needs it.

**Product:**

- WhatsApp order confirmation and invoice;
- more languages (a config change plus review);
- learned recommendations (substitution acceptance, seasonality) once real outcomes exist. Rules stay as the explainable baseline.

## 6. Out of scope for the prototype (by design)

These are deliberately not built:

- Redis and message queues;
- Alembic migrations;
- multi-agent orchestration;
- ML recommenders;
- real outbound dialling.

The core is kept framework-free and stateless between turns so that each can be added without changing the evaluated agent logic.
