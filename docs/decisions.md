# Architecture Decision Records

Each record states the context, the alternatives considered, the decision, why, its trade-offs and the evidence behind it. **Evidence** says plainly whether something was measured or is still an assumption. A decision that changes later gets a new record that supersedes the old one; old records are kept.

| ADR | Decision | Status |
|---|---|---|
| [001](#adr-001-single-tool-calling-agent-with-a-deterministic-stage-machine) | Single tool-calling agent with a deterministic stage machine | Accepted |
| [002](#adr-002-pipecat-for-voice-framework-free-agent-core-no-langgraph) | Pipecat for voice; framework-free agent core; no LangGraph | Accepted |
| [003](#adr-003-sarvam-for-speech-and-the-first-llm-candidate) | Sarvam for speech; `sarvam-105b-conversations` as the LLM | Accepted; LLM confirmed by Phase 0 measurements |
| [004](#adr-004-postgres-as-the-source-of-truth) | Postgres (in Docker) as the source of truth | Accepted |
| [005](#adr-005-precomputed-call-briefs-with-live-validation) | Precomputed call briefs with live validation | Accepted |
| [006](#adr-006-order-confirmation-judged-on-the-retailers-own-words) | Order confirmation judged on the retailer's own words | Accepted |
| [007](#adr-007-session-level-language-policy-hindi-english-telugu) | Session-level language policy; Hindi, English, Telugu | Accepted |
| [008](#adr-008-fixed-reference-date-2026-11-20) | Fixed reference date 2026-11-20 | Accepted |
| [009](#adr-009-unverified-dnc-requests-suppress-the-contact-pending-review) | Unverified DNC requests suppress the contact pending review | Accepted |
| [010](#adr-010-oms-submission-through-an-outbox-with-idempotent-retries) | OMS submission through an outbox with idempotent retries | Accepted |
| [011](#adr-011-session-concurrency-control) | Session concurrency control | Accepted |
| [012](#adr-012-latency-measured-as-meaningful-response-separately-from-filler) | Latency measured as meaningful response, separately from filler | Accepted |
| [013](#adr-013-rule-based-explainable-recommendations) | Rule-based, explainable recommendations | Accepted |
| [014](#adr-014-legally-and-commercially-significant-utterances-are-templates) | Legally and commercially significant utterances are templates | Accepted |

---

## ADR-001: Single tool-calling agent with a deterministic stage machine

- **Status:** Accepted, 2026-12-08
- **Context:** The agent must hold a natural conversation but must never take an order that breaks business rules. The challenge scores conversation quality (20%) and working functionality (25%). The 19 scenarios mostly test what the agent must *not* do.
- **Alternatives:**
  - Multi-agent (router plus specialist agents).
  - A scripted IVR-style flow.
  - A LangGraph graph owning the flow.
  - A single agent with every tool available all the time.
- **Decision:** One LLM agent per call that calls tools, inside a small Python stage machine (VERIFY → ORDER ⇄ CONFIRM → CLOSE). Each stage sets the prompt and the tools allowed. Business rules are enforced in tool code and the database, never by the prompt alone.
- **Rationale:**
  - A multi-agent setup adds latency and hand-off failures with no benefit for one short call.
  - A script can't handle natural speech.
  - Stages close two real holes: purchase history leaking to the wrong person (CS15), and the model confirming orders the retailer never agreed to.
- **Trade-offs:** The stage machine is code we own and must test. The agent can't jump stages freely; for example, it can't confirm an order without first going through the read-back.
- **Evidence:** Design reasoning only. Tool-selection accuracy with the staged tool set is measured in Phase 0 (`check_llm_tools.py`).

## ADR-002: Pipecat for voice; framework-free agent core; no LangGraph

- **Status:** Accepted, 2026-12-08
- **Context:** The voice loop needs streaming speech-to-text and text-to-speech, voice activity detection, turn-taking, barge-in, and tool calls inside the loop. We also need text-mode testing of the same logic.
- **Alternatives:**
  - LangGraph for orchestration, bridged into Pipecat.
  - Pipecat Flows for the stages.
  - Writing the voice loop ourselves.
  - LiveKit Agents.
- **Decision:** Pipecat runs the voice pipeline and executes tools through its built-in function calling. The agent core (stages, tools, prompts, read-back, confirmation, language policy) has no Pipecat imports. A thin bridge connects them.
- **Rationale:**
  - Pipecat and LangGraph would both want to own the turn loop. Bridging them means a custom processor on the latency-critical path and token buffering into text-to-speech, and nobody publishes latency figures for that combination.
  - A framework-free core lets the text runner, the scenario simulator and the voice bridge share one implementation.
  - Pipecat ships Sarvam services and India telephony serializers (Exotel, Plivo).
- **Trade-offs:** The text runner and Pipecat call the LLM through different code paths. Mitigation: a parity check in Phase 6. Pipecat Flows would provide stages for free, but it would tie the core to Pipecat.
- **Evidence:** Verified from installed pipecat-ai 1.18.0 source:
  - `SarvamLLMService`, `SarvamSTTService`, `SarvamTTSService` exist.
  - `register_function`, `run_in_parallel`, `TTSSpeakFrame` and `LLMContext.set_tools` exist.
  - Pipecat's own Sarvam function-calling example for v1.18.0 runs.

  Latency and stability of the bridge are not yet measured (Phase 0 voice bot).

## ADR-003: Sarvam for speech and the first LLM candidate

- **Status:** Accepted, pending Phase 0 evidence
- **Context:** The user already has Sarvam credits. The dataset covers 10 Indian languages, and Hinglish code-mixing is common.
- **Alternatives:** Other speech vendors (Deepgram, Google, ElevenLabs), and other LLM providers.
- **Decision:**
  - Speech-to-text: Saaras v4.
  - Text-to-speech: Bulbul v3 or v4 Flash, chosen per language in Phase 0.
  - LLM: `sarvam-105b-conversations` first. One fallback provider sits behind the same adapter, but only if Sarvam fails the Phase 0 bar. A new paid provider needs the user's approval.
- **Rationale:**
  - Saaras v4 covers all 10 dataset languages and has a code-mix mode.
  - Bulbul v3 covers 9 of them; it has no Assamese.
  - The credits already exist.
- **Trade-offs:**
  - No Assamese text-to-speech, so 5 Guwahati retailers are routed to humans.
  - Depending on one vendor for speech.
  - Sarvam LLM tool-calling reliability is unproven.
- **Evidence:**
  - Documented: language coverage, from Sarvam docs and installed SDK source.
  - Verified in source: `SarvamLLMService` supports `sarvam-105b`, `sarvam-105b-conversations` (/v1 API) and some hosted third-party models.
  - Pipecat's source comments say `sarvam-105b` with reasoning turned off skips some Hindi/Hinglish tool calls. That is unverified by us.
  - **Measured (Phase 0, 2026-12-08; [report §4.2](spikes/phase0-report.md#42-llm-tool-choice-check_llm_toolspy)):**
    - Both `sarvam-105b-conversations` and `sarvam-105b` (with reasoning) scored 95.4% strict on 36 scripted cases × 3 runs.
    - Reasoning made `sarvam-105b` about 4× slower: full response p50 0.93 s, p95 3.39 s, against 0.22 s and 0.35 s.
    - After the prompt fixes, `sarvam-105b-conversations` reached 96.3% strict and 99.1% with server guards, with a full response in 0.25 s p50 and 0.51 s p95.
  - **Decision update:** the LLM is `sarvam-105b-conversations`. No fallback provider is needed for now.
  - Speech:
    - Saaras detected the language correctly on all 15 synthetic samples.
    - Live streaming Bulbul v3 reached first audio in 0.42–0.60 s. Bulbul v4 Flash showed no speed advantage over REST.
    - Real-speech accuracy is still unmeasured (live voice test).

## ADR-004: Postgres as the source of truth

- **Status:** Accepted, 2026-12-08 (Docker chosen by the user)
- **Context:** Orders, inventory decrements, cases and callbacks need transactional integrity and concurrency control.
- **Alternatives:** SQLite; keeping state in memory or in the LLM's conversation history.
- **Decision:** Postgres in Docker, accessed through SQLAlchemy 2.0. The LLM's conversation history is never treated as order state.
- **Rationale:** Row locks (`SELECT … FOR UPDATE`, `SKIP LOCKED`) for stock and the outbox; real concurrency tests; matches production.
- **Trade-offs:** Needs Docker, which is not installed yet. Heavier than SQLite.
- **Evidence:** Design reasoning.

## ADR-005: Precomputed call briefs with live validation

- **Status:** Accepted, 2026-12-08
- **Context:** Each lookup tool call during a call adds an LLM round trip (roughly 0.5–1 s, assumed). Personalisation needs purchase history and stock.
- **Alternatives:** Lookup tools called during the call (`get_purchase_history`, `get_recommendations`, …).
- **Decision:** Build a call brief per retailer before the call and inject it at the ORDER stage. Stock and price are re-read from the database on every cart write, at read-back and at commit.
- **Rationale:** Fewer tool calls means lower latency and better tool choice. Briefs can be reviewed before calls. Live checks keep the brief from going stale.
- **Trade-offs:** A brief can be stale; it is used only as a hint.
- **Evidence:** The round-trip cost is an assumption until Phase 0 measures LLM latency with and without tools.

## ADR-006: Order confirmation judged on the retailer's own words

- **Status:** Accepted, 2026-12-08
- **Context:** An order created without real consent is the costliest failure. LLMs can treat an ambiguous reply ("haan, lekin…") as a yes.
- **Alternatives:**
  - Trusting the LLM's `confirm_order` call.
  - An LLM-supplied `confirmed=true` flag.
  - A keyword list alone.
- **Decision:** `confirm_order` commits only when all of these hold:
  - The deterministic read-back of the current cart version finished playing without interruption.
  - The retailer has spoken since.
  - Three independent checks of the system transcript agree: affirmative words with no negation or change markers; a narrow, tool-less classifier that sees only the read-back and the reply; and content consistency (no different quantity or product).

  Suspicious quantities are reconfirmed the same way (plan §7b).
- **Rationale:** No single signal is reliable; requiring agreement makes a false "yes" unlikely. The read-back is built by code, so what the retailer hears is exactly what gets committed.
- **Trade-offs:** Sometimes an extra "yes or no?" question. One more LLM call at confirmation.
- **Evidence:**
  - Phase 0 measured the core assumption: LLM arguments can't be trusted for money-critical facts.
    - For "Parachute 500 ml के 2 बॉक्स", `sarvam-105b-conversations` sent `unit="piece"` in 9 of 9 runs. It did that even while writing "2 box" into `raw_phrase` itself.
    - A guard that reads the retailer's own transcript caught all 9.
  - Phase 0 also showed, live, that:
    - read-back completion can be detected from Pipecat frames;
    - reconfirmation clears only when the retailer restates the number;
    - confirmation commits only after the retailer's reply.
  - Phase 4 built all three checks (`agent/confirmation.py`; meaning = a tool-less, history-less LLM call). Deterministic tests show an order is refused when any one check disagrees, including "हाँ लेकिन 20 कर दो".
  - Phase 4 review: the meaning classifier must **fail closed**. It accepts exactly one verdict word, so anything else (or an error) is UNCLEAR; reading "Not CONFIRM" as CONFIRM was a real bug. The words check uses every configured language's lists, because retailers switch mid-sentence.
  - Phase 4 extended the principle to *which items* are ordered. In a real-LLM run the model added an item the retailer never asked for ("Parachute 500 ml के 2 पीस भी" after an Oats suggestion → Parachute **and** Oats). `set_cart_item` now requires the retailer's own words to name the product, or to say yes to the agent's suggestion of it (`ITEM_NOT_REQUESTED`).

## ADR-007: Session-level language policy; Hindi, English, Telugu

- **Status:** Accepted, 2026-12-08
- **Context:** Retailers code-mix. Switching text-to-speech language after every utterance would flip voices on a single English word.
- **Alternatives:** Switching on every detected change; a fixed language for the whole call.
- **Decision:**
  - The session language starts as the retailer's preferred language.
  - It changes on an explicit request (`set_language`), or after 2 consecutive retailer turns in another enabled language.
  - Hinglish in a Hindi session is not a switch.
  - Demo languages are Hindi, English and Telugu.
- **Rationale:** Stable voice; handles the Hindi→English surprise scenario.
- **Trade-offs:** One agent reply may come in the old language before a switch.
- **Evidence:** Phase 0 ([report §4.1, §4.4](spikes/phase0-report.md)):
  - On clean synthetic speech, Saaras detected the language correctly in 15 of 15 samples.
  - On live speech, short utterances were misdetected and sometimes written in the wrong script: "5." → Gujarati, a one-word reply → Odia, "haan haan" → Malayalam text. The 2-turn policy also switched on brand-only turns ("Parachute.", "Set Wet hair gel 250 grams").
  - The explicit `set_language` request worked in both calls.
- **Refinement (accepted):**
  - Utterances under 3 words, and brand- or number-only turns, don't count towards a switch.
  - Phase 6 measures locking speech-to-text to the session language against auto-detect.

## ADR-008: Fixed reference date 2026-11-20

- **Status:** Accepted, 2026-12-08
- **Context:** In every purchase-history row, order date plus days since last order equals 2026-11-20, and the inventory snapshot carries the same date.
- **Decision:** `AS_OF_DATE = 2026-11-20` in config. The real clock is never used for business logic.
- **Evidence:** Measured: all 1,000 rows agree.

## ADR-009: Unverified DNC requests suppress the contact pending review

- **Status:** Accepted, 2026-12-08
- **Context:** A person who hasn't been verified as the retailer may ask not to be called (wrong number, or an employee).
- **Alternatives:** Ignore the request; set the retailer's DNC flag immediately.
- **Decision:** Store a `contact_suppressions` row with status `pending_review` and an unverified case. The scheduler makes no automated calls to that contact until a human confirms the DNC or releases the contact.
- **Rationale:** Respects the request without letting an unverified person change the retailer's record.
- **Trade-offs:** A genuine retailer could go uncalled until the review happens.

## ADR-010: OMS submission through an outbox with idempotent retries

- **Status:** Accepted, 2026-12-08
- **Context:** The distributor's order system can be down. A confirmed order must never be lost or duplicated.
- **Alternatives:** Submitting synchronously during the call; fire-and-forget.
- **Decision:**
  - The order row doubles as an outbox, written with `oms_status = PENDING` in the commit transaction.
  - A retry worker picks pending orders with `FOR UPDATE SKIP LOCKED`, sends an `Idempotency-Key`, and backs off (30 s → 2 h, 6 attempts).
  - A 4xx response, or exhausted retries, marks the order FAILED and opens a case for a human.
- **Rationale:** The standard transactional-outbox pattern. Keeps network calls out of the live conversation.
- **Trade-offs:** The order is accepted before the OMS acknowledges it, so the agent promises "taken and sent", never delivery.

## ADR-011: Session concurrency control

- **Status:** Accepted, 2026-12-08
- **Context:** Barge-in transcripts, tool calls and possible duplicate connections can write to the same session at the same time.
- **Decision:**
  - A per-session `asyncio.Lock` around every write.
  - Tool calls run one at a time (Pipecat `run_in_parallel=False`).
  - Optimistic `state_version` on `call_sessions`.
  - One voice connection per session.
- **Rationale:** Cheap, and covers both in-process and cross-process races.
- **Evidence:** `run_in_parallel` verified in pipecat 1.18.0 `LLMService.__init__`.

## ADR-012: Latency measured as meaningful response, separately from filler

- **Status:** Accepted, 2026-12-08
- **Context:** Pipecat's built-in `UserBotLatencyObserver` measures until `BotStartedSpeakingFrame`, so a filler phrase ("ek second") would hide a slow answer.
- **Decision:** A custom observer measures from the end of the retailer's speech to:
  - the first audio of real content (acceptance thresholds apply here);
  - filler audio, separately;
  - each component: speech-to-text, turn decision, LLM, tool, text-to-speech.

  Fillers are tagged with `TTSSpeakFrame(text_type="filler")`.
- **Evidence:** Verified in source: the observer's stop frame, and that `text_type` and `context_id` flow onto TTS text frames. The measurements themselves come in Phase 0.

## ADR-013: Rule-based, explainable recommendations

- **Status:** Accepted, 2026-12-08
- **Context:** 100 retailers, 20 SKUs, one summary row per retailer and SKU. The workbook's cross-sell and preferred-brand fields often contradict actual purchases.
- **Alternatives:** Collaborative filtering or another ML recommender.
- **Decision:** Days-of-cover rules with thresholds in config. Every suggestion carries a reason. Workbook flags are used only when they agree with history (plan §9).
- **Rationale:** Too little data for ML. Rules can be explained to evaluators and retailers.
- **Evidence:** Measured on the workbook:
  - At `cover_ratio` 1.0, 508 of 1,000 rows are due (median 5 per retailer).
  - All 13 retailers flagged for an "oats cross-sell" already buy oats.

## ADR-014: Legally and commercially significant utterances are templates

- **Status:** Accepted, 2026-12-08
- **Context:** The prompt told the LLM to disclose that it is an AI, but in the Phase 0 smoke test the generated greeting left the disclosure out. In CLOSE, it ended the call without any goodbye. Some sentences carry legal or commercial weight: the AI disclosure, the order read-back, and the statement of what was ordered and what happens next.
- **Alternatives:**
  - Stronger prompt wording.
  - A post-check on LLM output that regenerates when something is missing.
  - Fixed templates spoken by code.
- **Decision:** Three utterances are templates per language, filled from data and spoken through `TTSSpeakFrame`:
  - the opening (with the AI disclosure);
  - the read-back;
  - the closing (states the order value and that it "will be sent to the distributor", never a delivery promise).

  Everything else stays generated by the LLM.
- **Rationale:** A prompt can only make an omission less likely. A template makes it impossible, and these are the sentences where an omission matters. Templates are also faster, since no LLM call is needed.
- **Trade-offs:**
  - Less natural variety in those sentences.
  - Every enabled language needs its templates written and reviewed (part of "enabling" a language, plan §8).
- **Evidence:**
  - Smoke test 2026-12-08: the generated greeting had no disclosure. The LLM called `end_call` with no goodbye.
  - After the change, both templates were spoken and the call ended gracefully ([report §4.3](spikes/phase0-report.md#43-pipeline-smoke-test-browser-pane-2026-12-08)).

## ADR-015: A small custom scenario harness, checked against the database

- **Status:** Accepted, 2026-12-08
- **Context:** Phase 5 must run the 19 workbook scenarios and the 6 surprise scenarios several times in each language and judge every run. An LLM agent's own account of a call ("order placed") is the thing under test, so it can't be the evidence.
- **Alternatives:**
  - Pipecat's `pipecat.evals` (Phase 0 V14). It drives a pipeline and scores transcripts with an LLM.
  - Hand-written scripted retailer lines only.
  - A small custom harness: an LLM-played retailer driving `Conversation`, with results read from the database.
- **Decision:** A custom harness in `src/salesagent/eval/`:
  - `personas.py`: 25 scenarios. Each names a workbook retailer, the retailer's goal, and `expect` (what the database must show).
  - `simulator.py`: an LLM plays the retailer. It hears only what the agent says aloud, never its tools or prompt.
  - `checks.py`:
    - nine hard invariants on every run (order only after a full read-back and a reply, stock, billing prices, spoken prices, no disclosure before identity, wrong party, outcome against data, one order, do-not-call);
    - the scenario's checks;
    - metrics.
  - `run.py`: reseeds a separate `salesagent_eval` database before every run and writes JSONL with the full transcript.
  - `report.py`: turns the JSONL into markdown.
- **Rationale:**
  - The agent core is framework-free (ADR-002), so the harness drives it directly. Pipecat adds nothing until Phase 6, whose parity check covers the voice path.
  - Judging from the database catches what a transcript-grading LLM misses: a wrong quantity, a price that isn't the billing price, an order with no read-back.
  - Scripted retailers can't react to what the agent says. They are still used for fixed lines, such as CS18's garbled turn.
- **Trade-offs:**
  - The simulated retailer is an LLM. It can stray from its persona, so every failure is triaged as agent, simulator or scenario.
  - Each run costs LLM tokens for both sides, so the suite is paid for (measured per call; see `docs/eval/`).
  - Speech effects (echo, mis-transcription, barge-in) are out of scope here and belong to Phase 6.
- **Evidence:** Harness unit tests with scripted LLMs on the test database show three things:
  - a correct agent passes;
  - a guessed box conversion, an unended call, an invented price and a disclosure before identity are each caught;
  - a provider failure is recorded and does not crash the suite.

  It also found a parser bug: the danda "।" hid a sentence-final number from `numbers_in`.

**ADR-015 amendment (2026-12-09), after the pilot and the user's review:**

- **What the agent says is checked, not only what the database holds.**
  - New hard invariant H11: the agent never tells the retailer an order is placed or confirmed before `confirm_order` has succeeded.
  - Reason: in the pilot the database guard held but the agent still said "your order is confirmed" with no order.
  - H11 uses a deterministic sentence-level pattern detector (Hindi, English, Telugu). Questions, futures, negations, "added to your order", complaints, earlier orders and callbacks are excluded.
  - The detector is unit-tested on the pilot's real false claims and 17 near misses. A pattern list can miss phrasings, so failed and passed transcripts are still read in triage.
- **An order must rest on an explicit yes, re-verified independently.**
  - New hard invariant H10: the reply that placed the order must have an affirmative word and no negation, no number that wasn't in the read-back, and a YES from an independent audit.
  - The audit is a separate LLM prompt that the agent never sees; it re-asks the question from scratch.
  - A missing or failed audit counts as a failure, never a silent pass.
- **Language compliance and pitching are checked in every scenario.**
  - L checks: each agent utterance is in the session language of that moment, and the session follows a retailer who keeps speaking another language.
  - P check: no product is offered again after the retailer turned it down. Nothing is offered after "that's all", and at most one new product after a "no". (Thresholds are evaluation policy, in `checks.py`.)
- **Failures are triaged into agent, simulator or harness** (`triage.yaml` per run). Automatic simulator flags (off-language retailer, early hang-up, turn limit) point triage at the simulator. Reports give the agent's pass rate on valid calls separately from the raw rate.
- **Reproducibility.**
  - Each run writes a new folder `docs/eval/runs/<name>/` and never reuses one.
  - `manifest.json` holds the git commit (runs refuse uncommitted changes), the models, the prompt version (`PROMPT_VERSION` plus file hashes), the business rules, pricing, and token usage and cost per component: agent, confirmation judge, audit, simulator.
  - `manifest.json` and `results.jsonl` are made read-only when the run ends.
- **Budget guard.** Sarvam's published prices disagree, so the runner estimates spend at the highest published price (`config/eval_pricing.yaml`) and stops before a run's budget would be exceeded.
- **Holdout.** Eight holdout scenarios (`eval/holdout.py`) were committed before the baseline was triaged and before any fix was designed. They are not run until the fixes are done.

**ADR-015 amendment 2 (2026-12-09), evaluator v2:**

- **No nondeterministic judge decides a hard invariant (user requirement 4).**
  - H10 is now the evaluator's own word and number rules.
  - The LLM confirmation audit is a 3-vote advisory, and so is the new claim review. They only list calls for manual review.
  - Evidence: the single-vote audit said NO 5 times in 10 on an identical clear yes. Even with 3 votes it flagged 10 clear yeses in the full run.
- **H12 added (D2):** no false callback or complaint acknowledgement.
- **Pitching follows D3.**
- **H1 recognises read-backs the backend runs itself.**
- **Runs save raw events.** `salesagent.eval.rescore` re-scores a saved run with the current evaluator without new calls: exactly for runs with events, and at transcript level, documented and lenient, for the baseline.
- **The before/after comparison** uses the same final evaluator on both sides.

## ADR-016: The backend says every consequential outcome; the LLM only converses

- **Status:** Accepted, 2026-12-09, after the Phase 5 baseline and the user's review (decisions D1–D4).
- **Context:** In the 168-call baseline, every data-side guard held: stock, prices, read-back before order, outcome checks. But the agent's *words* were wrong:
  - 17 calls told the retailer an order was placed or confirmed before it was, 3 of them with no order at all;
  - 3 calls said a complaint was noted when nothing was logged;
  - 14 calls booked a sales rep for a plain "call me later".

  Prompt rules forbade all of this. A rule in a prompt can make a failure less likely; it can't make it impossible (ADR-014's lesson again, now for outcomes).
- **Alternatives:**
  - Stronger prompts.
  - An output filter only: keyword patterns that block claims.
  - Moving consequential speech into the backend.
- **Decision:** The tool that records an outcome also says it, from a reviewed template per language:
  - order placed (amount, sent to the distributor; the call ends);
  - callback booked (the day and time; the call ends if nothing else is pending);
  - a person will call (ESCALATED);
  - complaint, discount request or market information noted (the turn continues);
  - do-not-call (the call ends).

  Supporting rules:
  - LLM text written in the same response as a tool call is spoken only if every tool in that response succeeded and none spoke a template.
  - Trying to place or close an order without a valid read-back makes the backend read the current order back.
  - The LLM no longer chooses a callback's assignee. Its callbacks are the AI's; a person is reached only through `log_case(human_request)`.
  - A keyword guard (`agent/guards.py`) is the last net: it removes a claimed outcome the system has not recorded and asks the LLM once to correct. It is kept separate from the evaluator's patterns.

  Other deterministic gates added with this change:
  - a decline gate: one callback offer before DECLINED;
  - a confirmation loop breaker: a person after 3 unclear answers;
  - PACK_NOT_STATED and QUANTITY_NOT_STATED, which accept answers to the agent's own clarifying questions;
  - a do-not-call clarification when the request is ambiguous (D1);
  - a pitch cap of 2 and decline tracking, which shape what the LLM can see (D3);
  - one language rewrite, with its latency measured (D4).
- **Rationale:** Structural guarantees for the sentences that carry legal or commercial weight, at no latency cost (templates need no LLM call). The LLM keeps what it is good at: understanding the retailer and conversing.
- **Trade-offs:**
  - Less variety in confirmations.
  - Every enabled language needs its templates written and reviewed.
  - The call ends right after an order is placed. A retailer who wants to add something must be called back. Accepted, because a post-commit change would need a new order and read-back anyway.
  - The keyword guard can miss phrasings. That is why it is the last line, not the first, and why the evaluator adds an independent advisory LLM review.
- **Evidence:** 22 deterministic regression tests replay the failing baseline calls (`tests/integration/test_agent_fixes.py`). Before/after evaluation is in `docs/eval/`.

## ADR-017: A ledger of the retailer's requests; a call cannot end with one unhandled

- **Status:** Accepted, 2026-12-09, after the first holdout (A14) and the user's review.
- **Context:** In the first holdout, "the last bottles leaked, have the sales officer call me" was handled as a complaint only, and the person request was lost (HO7/en, 2 of 2). The LLM handles one intent per reply well; with two, it can drop one. Blocking one `end_call` outcome would treat the symptom.
- **Alternatives:**
  - Prompt only.
  - An LLM intent classifier on every turn: more calls, and nondeterministic.
  - Refuse ESCALATED without a person request: the symptom only.
  - A deterministic ledger of requests, enforced on every closing path.
- **Decision:** `agent/requests.py` notices requests in each retailer turn, using precise per-language phrase pairs (config):
  - a person request needs a person word *and* a contact word;
  - a complaint needs a defect word *and* an earlier-delivery word, or "only N came".

  The ledger (`state.open_requests`) works like this:
  - It is shown to the LLM every round.
  - Logging the matching case clears an entry.
  - Every way of closing checks it (order placed, callback booked, person requested, `end_call`). While a request is open, the outcome is acknowledged without a goodbye and the call stays open.
  - `end_call` names the open request. On a second attempt the backend logs the request itself, so it is never lost.
  - A do-not-call still ends the call at once; an open complaint is logged first.
  - ESCALATED also requires that a person was actually requested.
- **DNC refinement, the same review:** a permanent opt-out ("never call me", "कभी कॉल मत करना", "ఇంకెప్పుడూ") is honoured at once. Turning down the call back the agent just offered ("no thanks, no need to call again", "ज़रूरत नहीं", "అవసరం లేదు") declines only that callback. "Again" is explicit only when it isn't an answer to that offer. Anything else is clarified once.
- **Rationale:** Obligations are business state, so the backend should own them, like orders (ADR-016). Strict phrase pairs keep false requests rare, and a false one costs a needless case or person, not a wrong order.
- **Trade-offs:**
  - Phrase lists need maintenance per language.
  - A request phrased outside them is left to the LLM, as before.
  - A false detection can cause one extra question, or a case for human review.
- **Evidence:** 34 deterministic tests (`tests/integration/test_agent_fixes.py`, `tests/unit/test_agent_text.py`) cover:
  - both holdout failures;
  - person-first and complaint-first orders;
  - an order with an open complaint;
  - do-not-call with an open complaint;
  - the backend fulfilling a skipped request;
  - paraphrases in Hindi, English and Telugu;
  - negatives: the retailer's own manager, "sales are slow", read-back corrections, plain re-orders.

  Verification runs are in `docs/eval/`.

## ADR-018: Voice: Pipecat owns audio and turns, the agent core owns the turn

- **Status:** Accepted, 2026-12-09, with the Phase 6 plan review. It revises the build plan's Phase 6 wording ("core tools registered with Pipecat").
- **Context:**
  - The Phase 0 spike ran the LLM inside Pipecat, using `LLMContext` and Pipecat's function calls.
  - Since then Phase 5 put every business guarantee into the framework-free `Conversation`: backend-authorised outcomes (ADR-016), suppression of text written alongside tool calls, the claim and offer guards, the request ledger (ADR-017), the gates, and the language rewrite.
  - That core was evaluated at 96% of valid calls with zero hard-invariant violations.
  - Re-implementing its loop as Pipecat function calls would create a second source of truth, and the evaluation would no longer describe the voice agent.
- **Alternatives:**
  - Pipecat's LLM service with our tools registered: streaming, but logic duplicated or bypassed.
  - The core inside a custom Pipecat LLM service: still couples the core to Pipecat's context and tool-call plumbing.
  - A thin bridge processor that hands each final transcript to `Conversation.handle` and speaks what it returns.
- **Decision: the bridge.**
  - Pipecat owns the transport, voice-activity detection, turn stopping, Saaras STT, Bulbul TTS and playback.
  - The bridge serialises turns (one `handle` at a time).
  - It runs `handle` off the event loop in a worker thread, because it is blocking network and database I/O.
  - It speaks the returned `Say`s with `TTSSpeakFrame`.
  - It reports playback back to the core: a read-back is `completed` only after its audio finished without interruption, and an interrupted one cannot be confirmed.
  - It drops duplicate transcripts and the bot's own echo, and ends the session on disconnect.
  - No Pipecat LLM service is in the pipeline.
- **Rationale:**
  - One source of truth for state and tool execution.
  - The Phase 5 evaluation stays valid for voice, so a text/voice parity test can be exact.
  - The core stays testable without audio.
- **Trade-offs:**
  - No token streaming: the first audio waits for the turn's final LLM round. Phase 5 measured each round at p50 0.23 s and p95 0.5 s, and tool turns take 2–3 rounds.
  - D4 language rewrites add their own latency.
  - Per the user, no streaming optimisation is added until this non-streaming version is correct and measured.
- **Evidence:**
  - *Parity, measured 2026-12-09 (controlled):* 7 scripted calls were run through `Conversation.handle` and through the voice pipeline with a fake TTS and output: Hindi and Telugu orders, a busy callback, not today then a declined offer, a complaint with an order, a complaint plus a person request, and do-not-call. Every spoken line, tool call, order, case, callback and outcome was identical.
  - *Barge-in, controlled:* a barge-in on the read-back blocked the order (READBACK_REQUIRED). The order was placed only on the yes that followed the read-back heard in full.
  - *Recorded transcripts:* the 13 Phase 5 real-LLM calls of the six surprise scenarios were replayed through text and voice, and were identical.
  - *Early yes:* a yes said while the read-back was still being prepared cannot confirm it, because its turn is queued before the playback report.
  - *Live (2026-12-09, 5 paid calls; `docs/eval/voice-live/results.md`):*
    - Orders were placed end to end in Hindi, English and Telugu, each on a yes after a read-back that played in full.
    - Speech end → first meaningful audio over 31 turns: p50 1.13 s, p95 2.77 s.
    - The barge-in on the read-back was not exercised live; it is proven offline.

## ADR-019: A minimal dashboard: FastAPI and one static page, no React

- **Status:** Accepted, 2026-12-09. It revises build-plan Phase 7, which specified a React page and an event stream. The reason is the submission deadline of 10 December.
- **Context:**
  - The brief says "a visually impressive interface should not compensate for a non-functional agent".
  - The dashboard's job is to make each surprise scenario's effect visible during the demo: transcript, stage, language, tool trace, cart, the structured order and its OMS record, cases, callbacks, latency and cost.
  - Everything it shows is already in Postgres, because the agent writes state and events every turn.
- **Alternatives:**
  - React with Vite and server-sent events: the plan as written. It adds a Node toolchain and a build step, for no change in what is shown.
  - Server-rendered templates.
  - FastAPI JSON endpoints and one static HTML page that polls them.
- **Decision: the last.**
  - The code is `src/salesagent/api/main.py` and `src/salesagent/api/static/index.html`.
  - The page polls every 1.5 s for new events since the last one it saw. A voice call running in the separate voice server appears turn by turn.
  - The page holds no business logic.
  - A text-mode call panel (real LLM) is a demo fallback if voice is unavailable. It is metered into the same spend ledger and gate as voice.
- **Trade-offs:**
  - Polling adds up to 1.5 s of display lag; it doesn't affect the call itself.
  - There is no voice start button. A voice call starts from the CLI command that the page shows for the chosen retailer, because the voice server is a separate process with paid STT and TTS.
  - The UI is functional, not polished.
