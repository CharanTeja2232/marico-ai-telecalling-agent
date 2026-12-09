# Submission: deliverables and requirements cross-check

This page maps every requirement in the challenge brief (`Marico_Candidate_Challenge`) to where it is met and how it was verified.

**Status labels:**

- **Tested**: deterministic tests, plus the 165-call simulated evaluation (`docs/eval/2026-12-09-phase5-final.md`).
- **Live**: shown in a real voice call (`docs/eval/voice-live/`).
- **Proposed**: designed, not built.

## Submission package (submission guidelines)

| Asked for | File |
|---|---|
| Solution presentation (PDF/PPT, max 5 slides): architecture, technology stack, key integrations | [docs/submission/solution-presentation.pdf](../submission/solution-presentation.pdf), 5 slides |
| Scalability approach (2–3 slides): pilot to 5 lakh retailers across geographies and languages | [docs/submission/scalability.pdf](../submission/scalability.pdf), 3 slides |
| GitHub repository with the working prototype and source code | This repository; setup in [README](../../README.md) |

The slides are HTML in `docs/submission/`, rebuilt with `python3 docs/submission/build_slides.py` (headless Chrome).

## Deliverables (brief §5)

| Deliverable | Where |
|---|---|
| **A. Working prototype** | Agent core `src/salesagent/agent/`, voice `src/salesagent/voice/`, dashboard `src/salesagent/api/`. To run it: [README](../../README.md). Demo walkthrough: [demo.md](demo.md) |
| **B. Product and technology architecture, and the scaling roadmap to 5 lakh outlets a day** | [B-architecture-and-scaling.md](B-architecture-and-scaling.md), diagrams in [architecture.md](../architecture.md), decision records in [decisions.md](../decisions.md) (ADR-001 to ADR-019) |
| **C. Business logic**: when to call, what to recommend, how much, when to cross-sell, when to escalate | [C-business-logic.md](C-business-logic.md) |
| **D. Business impact assessment** | [D-business-impact.md](D-business-impact.md) (every figure labelled as data, measured or assumed) |
| **E. Future roadmap** | [E-production-roadmap.md](E-production-roadmap.md) |
| Evaluation evidence | [docs/eval/README.md](../eval/README.md): baseline, improvement cycle, final, holdouts, voice validation |

## What the agent must be able to do (brief Part B, abilities 1–12)

| # | Ability | How | Status |
|---|---|---|---|
| 1 | Initiate an outbound conversation | Scheduler (`recommend/scheduler.py`) picks who and when. The opening is a backend template with the AI disclosure, uninterruptible in voice | Tested; live in progress. Real dialling proposed (consent-based telephony) |
| 2 | Identify the retailer and establish context | VERIFY stage: "am I speaking with <shop>?" and the `confirm_identity` tool. Nothing about the account is disclosed before it (H5). Then the call brief (history, due items, stock) enters the prompt | Tested (H5, H6 wrong party) |
| 3 | Speak the retailer's preferred language | The session starts in the preferred language (`Retailer_Preferences`). A policy switches on sustained use of another language (ADR-007), or on request (`set_language`). TTS voice and language follow the session. Hindi, English and Telugu are enabled | Tested (L checks; S1) |
| 4 | Understand current stock and replenishment needs | "Due" from days of cover; shelf stock the retailer reports is subtracted (`check_item.reported_shelf_stock`) | Tested |
| 5 | Recommend from purchase history | The brief's pitch: due SKUs ranked by value, with a reason in plain words | Tested |
| 6 | Answer questions on products, prices and pack sizes | `check_item`: live billing price, pack, stock and alternatives. Prices never come from the LLM (H4) | Tested |
| 7 | Understand quantities, including colloquial ones | `agent/numbers.py` (digits; Hindi, English and Telugu number words; "dozen"); unit checks ("10 boxes" refused, never guessed); evidence of the stated pack and quantity; reconfirmation of unusual quantities | Tested (S5, CS dozen) |
| 8 | Suggest cross-sell and upsell | One never-bought adjacent product after the core order; a trade-up to a bigger pack; at most 2 proactive pitches; no re-offer after a no | Tested (P checks) |
| 9 | Capture and summarise the order | A versioned cart; the read-back is a backend template of the exact cart, prices and total | Tested |
| 10 | Explicit confirmation before finalising | `confirm_order` needs a completed read-back, then a yes that passes three checks: words, meaning and content. In voice, a read-back that was cut off doesn't count (ADR-018) | Tested (H1, H10); voice tested offline |
| 11 | A structured order record for the distributor's OMS | One transaction: lock stock, re-check, decrement, insert the order with an OMS payload of retailer, distributor, SKUs, quantities, prices, value and confirmation. An **outbox** with an Idempotency-Key and retries; a mock OMS | Tested (`tests/integration/test_oms_db.py`); visible on the dashboard |
| 12 | Recognise what it can't handle and escalate | The request ledger (person requests, complaints); a human callback; a hand-over after 3 unclear confirmations; the human queue for unsupported languages; review cases for unverified do-not-call and OMS failures | Tested (A14, F8) |

## Functional requirements (brief §4)

| Capability | Met by |
|---|---|
| Voice interaction | Pipecat + Saaras v4 + Bulbul v3, browser WebRTC (ADR-018) |
| Retailer identification | Ability 2 |
| Language adaptation | Ability 3 |
| Personalisation | Briefs from purchase history: last orders, days since, typical order value |
| Product discovery | All 20 SKUs in the tool schema (enum) and `check_item` |
| Recommendations | Deliverable C §2–4 |
| Inventory awareness | Stock is checked **before** suggesting (the brief excludes out-of-stock SKUs, which go to `unavailable_regulars` with substitutes) and again at commit |
| Order capture | `set_cart_item` with unit, pack and quantity evidence |
| Order validation | MOQ, live stock, valid SKU, units, reconfirmation |
| Order confirmation | Ability 10 |
| Structured output | Ability 11 |
| Exception handling | Objections (decline gate: one callback offer), callbacks, complaints, escalation, do-not-call (ADR-009, 016, 017) |

## Surprise scenarios (brief §6)

| Scenario | Simulated, 6 calls each (Phase 5 final) | Live voice |
|---|---|---|
| S1 Hindi → English | 6/6 | Text-tested (real-LLM rehearsal pass); language switch on request shown live in S2-en |
| S2 Out-of-stock product | 6/6 | **Live pass** (English, ₹1,560) |
| S3 Complaint about the previous order | 6/6 | Text-tested (real-LLM rehearsal pass) |
| S4 Quantity change midway | 5/6 | **Live pass** (Telugu, ₹1,368) |
| S5 "10 boxes" instead of 10 pieces | 6/6 | Text-tested (real-LLM rehearsal pass) |
| S6 Refuses an order, agrees to a callback | 6/6 | Text-tested (real-LLM rehearsal pass) |

Each scenario's effect is visible on the dashboard: transcript, tool trace, cart, order JSON, cases and callbacks.

## Evaluation criteria (brief §7): where each is addressed

| Criterion (weight) | Evidence |
|---|---|
| Working prototype and completeness (25%) | Abilities 1–12 above; 496 automated tests; the demo walkthrough |
| Conversation quality and naturalness (20%) | Multilingual LLM conversation; backend templates reviewed for tone. Results: language compliance (L checks) and pitching (P checks) in the Phase 5 final; live calls |
| Business logic and personalisation (20%) | Deliverable C; briefs; the dashboard's day plan |
| Technical architecture and integration (15%) | Deliverable B, ADRs, the transactional order and OMS outbox, the voice bridge |
| Exception handling and reliability (10%) | Hard invariants H1–H12 at 0 violations in the final suite; the request ledger; tool errors contained; the spend gate |
| Commercial thinking and scalability (10%) | Deliverables B §2–§5, D and E |
