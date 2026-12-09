# Quick Revision: the Marico telecalling agent

The night-before sheet. Every number names its source; the full reasoning is in [CORE_STUDY_GUIDE.md](CORE_STUDY_GUIDE.md) (§ numbers below).

**Snapshot:** commit `eadd835` (2026-12-09). Live voice validation is **in progress** in the main session. The first live A0 call was scored *not passed* (outcome DROPPED) and is under investigation. Quote no live voice result unless it's in `docs/eval/voice-live/` and `docs/progress.md`.

## 1. The 60-second pitch

> "I built a phone agent for Marico's General Trade retailers. It calls a kirana owner in Hindi, English or Telugu, suggests what's due from their purchase history, checks the distributor's live stock and billing price, reads the order back word for word, and places it only on an explicit yes. It also handles callbacks, complaints, requests for a person and do-not-call.
>
> The design is one tool-calling LLM inside a deterministic stage machine. The LLM converses; the backend says every consequential outcome from templates; guards and a request ledger close the gaps.
>
> I evaluated it with an LLM-played retailer and checked the *database*, not the agent's words. Valid-call pass rate went from 44% to 96.3%, hard violations from 20 to 0, and a fresh holdout scored 13/14.
>
> Voice runs through a Pipecat bridge into the same core. It's tested offline, and live validation is under way."

## 2. The architecture in one picture

```mermaid
flowchart LR
    R((Retailer)) <-->|audio| P["Pipecat: VAD, Smart Turn, Saaras STT, Bulbul TTS"]
    P -->|final transcript| B["Bridge: one job queue, playback tracking"]
    B -->|Say list| P
    B <--> C["Agent core: LLM loop, stage machine, 10 tools, templates, guards, request ledger"]
    C <--> L["Sarvam LLM + meaning judge"]
    C <--> D[("Postgres: state per turn, orders, stock, cases")]
    D --> O["Outbox → distributor OMS (Idempotency-Key)"]
    S["Scheduler + call briefs"] --> C
```

Five layers (book ch. 1):

- **L1** Sarvam LLM, Saaras and Bulbul.
- **L2** Ten tools, a precomputed brief, `CallState`.
- **L3** Gates, guards, H1–H12. **Load-bearing.**
- **L4** Transactions, outbox, voice latency. **Load-bearing for voice.**
- **L5** Not used yet.

## 3. Ten design decisions, one line each

| # | Decision | Why |
|---|---|---|
| 1 | One LLM + a deterministic stage machine (ADR-001) | One short call is one thread; stages decide what the LLM sees and can do |
| 2 | A framework-free core, no LangGraph (ADR-002) | The CLI, simulator and voice share one implementation, so the evaluation describes voice |
| 3 | `sarvam-105b-conversations` (ADR-003) | 96.3% strict tool calls, p50 0.25 s; the reasoning model was 4× slower, no more accurate (`phase0-report.md`) |
| 4 | Postgres is the truth, not the chat history (ADR-004) | The history holds the model's own false claims; the cart must survive crashes |
| 5 | A precomputed brief, not lookup tools (ADR-005) | Fewer LLM rounds; explainable; live stock and price re-checked on every write |
| 6 | Confirmation by words + content + meaning (ADR-006) | No single signal is reliable; a blocked yes costs a question, a false yes costs an order |
| 7 | Templates for disclosure, read-back and outcomes (ADR-014, ADR-016) | A prompt makes an omission unlikely; a template makes it impossible |
| 8 | The request ledger (ADR-017) | The LLM drops one of two intents; closing paths refuse while a request is open |
| 9 | Outbox + idempotency key + `SKIP LOCKED` (ADR-010) | No network in the commit; no lost or duplicate orders |
| 10 | Voice bridge: Pipecat owns audio, the core owns the turn (ADR-018) | One source of truth. The cost: no token streaming |

## 4. Key numbers, with sources

| Number | What | Source |
|---|---|---|
| 96.3% / 99.1% | Phase 0 tool-call accuracy: strict / with guards (36 cases × 3) | `docs/spikes/phase0-report.md` §4.2 |
| 9 of 9 | Runs where the model logged "2 boxes" as `unit="piece"` | ADR-006 |
| 1.14 s / 1.19 s, p95 3.9 s | Phase 0 *spike* latency (no tool / tool); the p95 came from the 3 s Smart Turn fallback | `phase0-report.md` §4.4 |
| 168 | Calls in the full suite (25 scenarios × 3 × hi/en + 6 × 3 te) | `docs/eval/2026-12-09-baseline.md` |
| 44% → 96.3% | Valid-call pass rate, baseline (re-scored) → final (157/163) | `2026-12-09-phase5-final.md` |
| 20 → 0 | Hard-invariant violations | Same |
| 17 % → 96 % | English pass rate | `2026-12-09-baseline-vs-final.md` |
| 13/14 | Fresh holdout, sealed before the final fixes | `phase5-final.md` |
| 17 | Baseline calls claiming an order before it existed (3 with no order at all) | ADR-016 |
| 5 of 10 | A single LLM audit said NO to an identical clear yes | `2026-12-09-baseline.md` §3 |
| ₹66.43 of ₹67 | Phase 5 spend at the highest published price | `phase5-final.md` |
| ₹0.14 | LLM cost per simulated call (highest price) | `2026-12-09-improvement-cycle.md` §3 |
| 496 | Automated tests | `README.md` |
| ₹10.53 | Worst case for one live voice call, used by the spend gate | `docs/eval/voice-live/matrix.md` §3 |
| ₹40 cap, ₹12 reserve | Paid voice budget; validation may only reach ₹28 | `config/voice_budget.yaml` |
| 7 + 13 | Text/voice parity: 7 scripts and 13 replayed real-LLM calls identical | ADR-018, `replay-notes.md` |

## 5. The failure-analysis story

1. **Baseline** (168 calls, commit `7aa227b`): every *data* guard held (stock, prices, read-back), but the *words* failed:
   - **A1** (17 calls): "order placed" before it was;
   - **A2** (50 calls): Hindi in English sessions;
   - **A3** (14 calls): "call me later" went to a sales rep;
   - **A9:** a real Telugu yes refused 10 times, because "ఇంకేమీ వద్దు" ("nothing else") contains a negation word.
2. **Root causes:**
   - prompt rules don't guarantee consequential speech;
   - the model fills gaps (guessed packs and quantities);
   - some deterministic rules were too strict;
   - the evaluator itself had defects (an unreliable LLM vote);
   - the simulator strayed.
3. **Fixes:**
   - **ADR-016:** the backend says the outcome; LLM text next to tool calls is suppressed; read-back forced; claim guard.
   - **Evidence checks:** `PACK_NOT_STATED`, `QUANTITY_NOT_STATED`.
   - **Language:** the instruction goes last in the prompt, plus one rewrite.
   - **Confirmation:** negation read in context, and a loop breaker.
   - **Evaluator v2:** every hard check deterministic; LLM audits only advisory.
4. **Holdout found A14** (a complaint plus a person request in one turn), which led to the **request ledger (ADR-017)**.
5. **Final:** 157/163 = **96.3%**, **0** hard violations; fresh holdout **13/14**.
6. **Residuals:**
   - 4 pushy-pitching calls (fixed after the exit, not re-measured);
   - 2 failed rewrites (rewrite p95 2.26 s);
   - a small Telugu sample;
   - no pass^k reporting yet.

## 6. Voice and interruptions, in five lines

1. Pipecat owns audio and turn-taking; the bridge passes each final transcript to `Conversation.handle` in a **worker thread**, because the core blocks on the LLM and the database and Pipecat runs on one asyncio loop.
2. **One job queue, one worker:** turns, playback reports and the hang-up run in arrival order, so there are never two turns at once and no **early yes**. A "haan" said before the read-back played is processed before its playback report.
3. A read-back counts only when its audio **finished uninterrupted**. A barge-in marks it cut, so `confirm_order` returns `READBACK_REQUIRED` and the backend reads it again.
4. Echo (≥ 60% overlap with the bot's words), duplicates and noise are dropped, and the cut speech is resumed once. The opening and the closing can't be interrupted.
5. Latency is measured from the real end of speech to the **first meaningful audio**, with fillers excluded (ADR-012). Bridge latency **isn't measured yet**.

## 7. Scaling numbers (`docs/delivery/B-architecture-and-scaling.md`; per-call figures measured, the rest assumed)

- **Volume:** 5 lakh outlets → 4 lakh conversations (80% connected, assumed). About 9.4 lakh call-minutes.
- **Peak:** 40% of retailers prefer 17:00–19:00 (measured, workbook), so Little's law gives **≈ 3,100 lines**. Design for **4,000 lines and 3,400 conversations**.
- **At peak:** ~250 LLM requests a second; 3,400 STT streams; ~850 database rows a second; ~70 voice nodes (assumed 50 calls each).
- **Cost:** **≈ ₹4.5 per connected call** at list prices: STT 0.98 + TTS 1.70 + LLM 0.13 + telephony 1.00 (assumed) + GST. About ₹19 lakh a day. With the levers: **₹1.5–2**.
- **Breaks first:** provider limits (STT concurrency, LLM throughput), then cost. Not the database.

## 8. Top 15 questions, crisp answers

1. **Tool calling?** The model emits a function name and JSON arguments; code runs it and returns a result, ok or an error code with hints; the model continues. Structured output plus execution.
2. **Trust the arguments?** No. "2 boxes" became `unit="piece"` 9 of 9 times. Check against the retailer's own transcript and live rows.
3. **Agent or workflow?** Both: a workflow (stages, gates) wraps a bounded ReAct loop (6 rounds). Consequential steps are code.
4. **Why isn't history the truth?** It holds the model's own false claims; it can't survive a crash or be asserted on. `CallState` is saved per turn and re-injected each round.
5. **Multi-agent?** No. One short call is one thread, and hand-offs add audible latency. Multi-agent belongs after the call (book chs. 9 and 12: Layer 5, an optimisation).
6. **Why templates?** They make the omission of a disclosure, read-back or outcome impossible. Measured: 17 false order claims before.
7. **No order without consent?** A template read-back of this version, heard in full; a reply after it; words + content + meaning agree; an idempotent commit with price and stock re-checks.
8. **LLM as judge?** Not for hard gates. A single vote said NO 5/10 on an identical yes. Use deterministic checks, with LLM audits advisory only; calibrate a judge before it gates (ch. 2).
9. **How do you evaluate?** Failure modes → deterministic database checks (H1–H12), a simulated retailer, triage, sealed holdouts, manifests, a budget guard.
10. **Hardest bug?** False "order placed" claims (prompt rules failed), fixed structurally. Or the Telugu yes refused 10 times: strict rules fail too.
11. **Two intents in one turn?** The request ledger: noticed by strict phrase pairs, shown in the prompt, enforced on every closing path, and logged by the backend if skipped.
12. **Order commit?** One transaction: advisory lock on `session:version`, price re-check, order row as outbox, stock `FOR UPDATE` in SKU order, decrement. Tests: 4 threads → 1 order; last-11-units race → 1 winner.
13. **Worker thread and queue?** The core blocks, so `asyncio.to_thread`; one queue orders turns and playback reports, preventing concurrent turns and the early yes.
14. **Latency?** Meaningful-response latency per stage. Phase 0's tail was turn detection (3 s fallback, now 1.2 s), not the LLM. Next levers: fewer rounds and rewrites, then streaming the first vetted sentence.
15. **5 lakh a day?** Little's law on the 17–19 window gives ~3,100 lines (design 4,000); about ₹4.5 per connected call; provider limits bind first. The core is unchanged; add telephony, a dialer queue, autoscaled workers, a model gateway, regional Postgres and evaluation in CI.

## 9. Common traps

**From the book (ch. 14):**

- Drawing boxes before scoping.
- Reciting a menu without committing.
- No evaluation or failure story.
- Reaching for multi-agent early.
- Over-scoping into three problems.

**Specific to this project:**

- Calling the 96.3% a real-world success rate. It measures logic against simulated personas (`docs/delivery/D-business-impact.md`).
- Quoting Phase 0's 1.14 s as the bridge's latency. That was a different architecture; the bridge isn't measured live.
- Saying voice is validated live. It's in progress.
- Calling the brief "RAG". It's precomputed, structured data, re-checked live.
- Saying "we fixed hallucination". We made specific failures impossible and measured the rest.
- Dividing 5 lakh by 24 hours. The calling window sets the peak.
- Confusing the LLM's ₹0.13 a call with the call's total ≈ ₹4.5. TTS and telephony dominate.
- Forgetting that the outbox worker isn't run as a service yet (planned).
