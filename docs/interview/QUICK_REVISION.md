# Quick Revision: the Marico telecalling agent

The night-before sheet. Every number names its source; the full reasoning is in [CORE_STUDY_GUIDE.md](CORE_STUDY_GUIDE.md) (§ numbers below).

**Snapshot:** commit `573f9ba` (2026-12-09). **Live voice validation is complete:**

- 5 paid calls;
- 3 orders placed live, one each in Hindi, English and Telugu;
- ₹21.40 in total;
- H1–H12 held on every call;
- 2 bugs found by the first call, both fixed.

Not validated live: the read-back barge-in, the "half litre" fix, and S1, S3, S5 and S6. Source: `docs/eval/voice-live/results.md`.

## 1. The 60-second pitch

> "I built a phone agent for Marico's General Trade retailers. It calls a kirana owner in Hindi, English or Telugu, suggests what's due from their purchase history, checks the distributor's live stock and billing price, reads the order back word for word, and places it only on an explicit yes. It also handles callbacks, complaints, requests for a person and do-not-call.
>
> The design is one tool-calling LLM inside a deterministic stage machine. The LLM converses; the backend says every consequential outcome from templates; guards and a request ledger close the gaps.
>
> I evaluated it with an LLM-played retailer and checked the *database*, not the agent's words. Valid-call pass rate went from 44% to 96.3%, hard violations from 20 to 0, and a fresh holdout scored 13/14.
>
> Voice runs through a Pipecat bridge into the same core. In five live calls it placed orders in Hindi, English and Telugu with every hard invariant holding, and the first call found two bugs that simulation hadn't."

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
| 542 | Automated tests (final run) | `README.md` |
| ₹10.53 | Worst case for one live voice call, used by the spend gate | `docs/eval/voice-live/matrix.md` §3 |
| ₹40 cap, ₹12 reserve | Paid voice budget; validation may only reach ₹28 | `config/voice_budget.yaml` |
| 5 calls, ₹21.40 | Live validation spend, rehearsals included; the gate still admits 3 demo calls | `docs/eval/voice-live/results.md` |
| ₹1,640 / ₹1,560 / ₹1,368 | Live orders: R1-hi, S2-en (out-of-stock substitute), S4-te (quantity change) | Same |
| 1,130 ms / 2,765 ms | Live latency, speech end → first meaningful audio, p50 / p95 over 31 turns. p95 is over the 2.5 s target | Same |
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
6. **Live voice found what simulation missed** (guide §6.6, commits `b0fa33f` and `808605b`):
   - **Fix 1:** "2 piece चाहिए", answering a one-product offer, was refused because it had no yes-word and no product name. The LLM then falsely said it had noted the item. Now a quantity answering a single-product offer counts as asking for it. Validated live in R1.
   - **Fix 2:** "half liter" failed in two layers. The LLM didn't know it meant the 500 ml pack, and the parser couldn't read fractions or compare litres with ml. Both were fixed (prompt 5.3, sizes compared in ml). Offline only.
7. **Residuals:**
   - 4 pushy-pitching calls (fixed after the exit, not re-measured);
   - 2 failed rewrites (rewrite p95 2.26 s);
   - a small Telugu sample;
   - no pass^k reporting yet.

## 6. Voice and interruptions, in five lines

1. Pipecat owns audio and turn-taking; the bridge passes each final transcript to `Conversation.handle` in a **worker thread**, because the core blocks on the LLM and the database and Pipecat runs on one asyncio loop.
2. **One job queue, one worker:** turns, playback reports and the hang-up run in arrival order, so there are never two turns at once and no **early yes**. A "haan" said before the read-back played is processed before its playback report.
3. A read-back counts only when its audio **finished uninterrupted**. A barge-in marks it cut, so `confirm_order` returns `READBACK_REQUIRED` and the backend reads it again.
4. Echo (≥ 60% overlap with the bot's words), duplicates and noise are dropped, and the cut speech is resumed once. The opening and the closing can't be interrupted.
5. Latency is measured from the real end of speech to the **first meaningful audio**, with fillers excluded (ADR-012). Live: **p50 1.13 s, p95 2.77 s** (over the 2.5 s target), the tail coming from the 1.2 s turn fallback and TTS first audio. The read-back barge-in is proven offline only: no live tester interrupted it.

## 7. Scaling numbers (`docs/delivery/B-architecture-and-scaling.md`; per-call figures measured, the rest assumed)

- **Volume:** 5 lakh outlets → 4 lakh conversations (80% connected, assumed). About 9.4 lakh call-minutes.
- **Peak:** 40% of retailers prefer 17:00–19:00 (measured, workbook), so Little's law gives **≈ 3,100 lines**. Design for **4,000 lines and 3,400 conversations**.
- **At peak:** ~250 LLM requests a second; 3,400 STT streams; ~850 database rows a second; 80 voice workers for 4,000 lines at an assumed 50 calls each, before redundancy (load test needed).
- **Cost:** **≈ ₹4.5 per connected call** at list prices: STT 0.98 + TTS 1.70 + LLM 0.13 + telephony 1.00 (assumed) + GST. About ₹19 lakh a day. **Live calls cost more:** speech + LLM averaged ₹4.75 over 4 calls (more TTS characters), so ≈ ₹5.7 all-in. Quote a **₹4.5–5.7** range, ≈ ₹19–23.5 lakh a day. With the levers: **₹1.5–2**.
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
14. **Latency?** Meaningful-response latency per stage. Live: p50 1.13 s, p95 2.77 s, over target. As in Phase 0, the tail is turn detection (the 1.2 s fallback) plus TTS first audio, not the LLM. Next levers: semantic turn detection, the TTS tail, then streaming the first vetted sentence.
15. **5 lakh a day?** Little's law on the 17–19 window gives ~3,100 lines (design 4,000); about ₹4.5–5.7 per connected call (simulation vs live sample); provider limits bind first. The core is unchanged; add telephony, a dialer queue, autoscaled workers, a model gateway, regional Postgres and evaluation in CI.

## 9. Common traps

**From the book (ch. 14):**

- Drawing boxes before scoping.
- Reciting a menu without committing.
- No evaluation or failure story.
- Reaching for multi-agent early.
- Over-scoping into three problems.

**Specific to this project:**

- Calling the 96.3% a real-world success rate. It measures logic against simulated personas (`docs/delivery/D-business-impact.md`).
- Quoting Phase 0's 1.14 s as the bridge's latency. The bridge's own live figures are p50 1.13 s and p95 2.77 s, over target.
- Saying the read-back barge-in or the "half litre" fix was tested live. Both are offline only, and S1, S3, S5 and S6 are text-tested only.
- Hiding the live misses. Say them: STT misheard shop names, and the agent failed safe.
- Calling the brief "RAG". It's precomputed, structured data, re-checked live.
- Saying "we fixed hallucination". We made specific failures impossible and measured the rest.
- Dividing 5 lakh by 24 hours. The calling window sets the peak.
- Confusing the LLM's ₹0.13 a call with the call's total (₹4.5–5.7). TTS and telephony dominate. Comparing the live ₹4.75 (no telephony) with the ₹4.5 all-in projection without matching the items.
- Forgetting that the outbox worker isn't run as a service yet (planned).
