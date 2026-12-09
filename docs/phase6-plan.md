# Phase 6 plan: voice integration

**Status (2026-12-09):** Approved by the user with the bridge architecture (ADR-018). The free work is built and tested; the live, paid steps wait for approval of the estimate in §7. This plan refines [build-plan §11 Phase 6](build-plan.md#phase-6-voice-integration) using what Phase 5 learned.

**Where each item stands** (numbers refer to §3):

- **Built and tested without audio** (real Pipecat frames, a fake TTS and output transport that play silence in real time):
  - item 1, the bridge, with the pipeline module (`voice/pipeline.py`);
  - item 2, read-back completion from real playback;
  - item 3, TTS language follows the session;
  - item 5, the per-stage latency rows and report (`voice/report.py`);
  - item 7, the echo guard;
  - item 10, text/voice parity: 7 scripts with identical words, tools and database outcome, plus a barge-in case where voice correctly differs.
- **Built for the paid run (offline-tested):**
  - the spend meter and gate, with per-call limits (`voice/meter.py`);
  - the live matrix and scripts (`voice/live_matrix.py`);
  - the per-call scorecard (`voice/scorecard.py`);
  - an offline rehearsal of every script;
  - a replay of 13 recorded Phase 5 calls through the voice path.
- **Waits for the paid live run:**
  - item 6, turn stop (Smart Turn `stop_secs` set to 1.2 s, not yet measured);
  - item 7's check with speakers;
  - items 8 and 9 (STT language and keyterms);
  - item 11, the six surprise scenarios;
  - all latency numbers.
- **Deferred:** item 4, the filler. It hides latency but does not reduce it. It will be added only if the measured p95 needs it, so the first measurements are clean.
- **Pre-work, done:**
  - The pitch guard now tracks offers across sentences (§5).
  - The HX5 fix has a replay regression test.
  - The measured Phase 5 results are unchanged.

## 1. Goal

A browser call to the same agent core that Phase 5 evaluated. The same guarantees must hold in voice:

- backend-authorised outcomes (ADR-016);
- the request ledger (ADR-017);
- verbatim read-back before every order, with an explicit spoken yes;
- the language policy.

The voice layer adds audio, turn-taking, speech-to-text, text-to-speech and latency. It adds no business logic.

## 2. Architecture decision to review: the bridge owns the turn, not Pipecat's LLM service

The Phase 0 spike ran the LLM inside Pipecat (`LLMContext` and Pipecat's function calls), and the build plan says "core tools registered with Pipecat". Since then, every outcome guarantee has moved into the framework-free `Conversation` (ADR-002): templates, text suppression, guards, the ledger, gates and language rewrites. Re-registering the tools in Pipecat would duplicate or bypass all of it.

**Proposal (ADR-018 to record):**

- Pipecat runs only the transport, voice-activity detection and turn detection, Saaras STT, and Bulbul TTS.
- A bridge processor receives each *final* retailer transcript and calls `Conversation.handle(text, language=stt_language)` in a worker thread.
- It speaks the returned `Say`s with `TTSSpeakFrame`, tagged `text_type` llm or template.
- There is no Pipecat LLM service in the pipeline.

```mermaid
flowchart LR
    Mic[Browser mic] --> T[SmallWebRTC transport] --> VAD[Silero VAD + turn stop] --> STT[Saaras v4 streaming]
    STT -->|final transcript + language| B[Bridge]
    B -->|handle| C[Conversation: LLM, tools, guards, ledger]
    C -->|Say list| B
    B -->|TTSSpeakFrame per Say| TTS[Bulbul v3] --> Spk[Browser speaker]
    B -. filler after 700 ms .-> TTS
    TTS -. started / finished / interrupted .-> B
```

**Trade-off.**

- *Cost:* no token streaming. The first audio waits for the turn's last LLM round. Phase 5 measured an LLM full response at p50 0.23 s and p95 0.5 s per round; tool turns take 2–3 rounds.
- *Gain:* the tested core runs unchanged, so the Phase 5 results carry over, and the parity test can be exact.
- *Fallback:* if p95 misses the target, stream only the first LLM sentence of a no-tool turn. That would need its own review.

## 3. Work items

| # | Item | Done when |
|---|---|---|
| 1 | `voice/bridge.py`: transcript → `handle` (worker thread, one turn at a time); `Say`s → `TTSSpeakFrame`; the call ends on `ENDED` | A scripted browser call places an order end to end |
| 2 | Read-back completion: the bridge marks `readback.status` `completed` when that read-back's TTS finished, `interrupted` on barge-in (the field exists; voice mode creates it `pending`) | An interrupted read-back can't be confirmed; a heard one can (tests) |
| 3 | Session language drives the TTS voice and language; STT language goes to `handle` | A Hindi→English switch changes the voice within one turn of the switch |
| 4 | Filler ("बस एक सेकंड") only if no audio within 700 ms of `handle` starting, never after the closing | Measured: no filler on fast turns |
| 5 | Latency probe into `call_events.latency_ms`: retailer stops speaking → first audio of a *meaningful* reply (fillers excluded, ADR-012) | p50 and p95 per turn type |
| 6 | Turn-stop tuning (Phase 0: p95 3.9 s from the 3 s Smart Turn fallback): `stop_secs` 1.0–1.5 s or a speech timeout for Indic speech | Meaningful-response p95 < 2.5 s |
| 7 | Echo guard (L2: the bot heard itself and added an item): drop a transcript that closely matches the bot's last words, or that arrives while the bot is speaking (unless it is a real barge-in) | A replayed bot utterance is ignored (test); a live check with speakers |
| 8 | L4: STT language locked to the session vs auto-detect; L8: one-word "Parachute." with and without keyterms | Measured, decision recorded |
| 9 | Language on the first turn (Phase 5 HX4/en: templates spoken in Hindi to an English speaker on turn 1, because the policy waits for two votes): measure an STT-confidence fast path for long utterances | Measured with item 8; change only with evidence |
| 10 | Parity: a subset of Phase 5 scenarios through the bridge in text mode (fake STT/TTS frames) | Same outcomes and checks as the text runner |
| 11 | Live human test of the 6 surprise scenarios against a written checklist (what to say, what must be heard, what the database must show) | 6/6 pass, with recordings and latency |

Out of scope: telephony (PSTN/SIP), the dashboard (Phase 7), and any new agent features.

## 4. Acceptance (from the build plan, plus Phase 5 lessons)

- A browser call places a confirmed order end to end.
- Parity, live checklist and latency, as above.
- Every Phase 5 guarantee in voice:
  - no spoken order, callback or complaint confirmation except from backend templates;
  - no order without a completed (not interrupted) read-back;
  - no call ends with an open request.
- The deterministic suite (406 tests at the Phase 5 exit) still passes. New voice tests cover the bridge, read-back completion, the echo guard and the filler rules.

## 5. Carried over from Phase 5 (for decision)

- **The pitch guard works per sentence (A10 residual, 4 of 165 calls in the final suite).** The guard misses an offer whose product is named in a statement before the question. The fix is small and deterministic: check offers per utterance. It is not applied, because Phase 5 closed on the measured version. Do it before item 1, or with it?
- **Language rewrite p95 of 2.26 s, and the first-turn template language:** items 5 and 9.

## 6. Risks

- **Latency.** No streaming, plus D4 rewrites (p95 2.25 s in text mode) could push p95 over 2.5 s. Mitigations: item 9 makes rewrites rarer; measure before optimising.
- **Short Indic utterances.** STT language detection on them (L4) and on brand-only turns.
- **Echo without headphones.** Demos use headphones until item 7 is proven.
- **Pipecat 1.18 APIs change often.** Check installed source for every parameter (CLAUDE.md).

## 7. Paid voice testing: revised to a ₹40 cap

The first estimate (32 calls, about ₹160; or 12 calls, about ₹60) was not affordable: ₹45 of Sarvam credit is left. On 2026-12-09 the user set a **hard ₹40 cap** and kept ₹5 as an emergency buffer:

- 1 bring-up call;
- 6 surprise-scenario calls across Hindi, English and Telugu;
- 1 reserve call for a critical regression.

Everything that can be debugged offline is debugged offline first. The test matrix, scripts, spend control and the honest limits of the sample are in [eval/voice-live/matrix.md](eval/voice-live/matrix.md). Planned spend is about ₹25. The spend gate (`voice/meter.py`) refuses any call that could push the total past ₹40.

Prices used (pay as you go, excluding GST, read 2026-12-09 from the [pricing page](https://docs.sarvam.ai/api/getting-started/pricing)):

- speech to text ₹0.49 per minute, billed per second;
- Bulbul v3 ₹3.00 per 1,000 characters;
- `sarvam-105b-conversations` ₹10 / ₹0.25 / ₹25 per 1M input, cached and output tokens, introductory pricing to the end of 2026. The meter uses the highest price seen, as in Phase 5.
