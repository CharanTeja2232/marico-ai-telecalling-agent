# Phase 0 Report: Voice and Model Spike

**Status: complete, 2026-12-08. Decision: GO (§5).** The formal WAV listening review was not done; the user judged live voice quality informally. Acceptance criteria are in [build-plan §11, Phase 0](../build-plan.md#phase-0-voice-and-model-spike-throwaway-code). This report records what has been verified, what has been measured, and what is still assumed.

## 1. Environment

| Item | Value |
|---|---|
| Python | 3.12.14 (`.venv`) |
| pipecat-ai | 1.18.0, extras: sarvam, webrtc, silero, runner |
| sarvamai SDK | 0.1.28 |
| openai SDK | 3.66.0 (used for Sarvam's OpenAI-compatible chat API) |
| Retailer used for tests | R022 National Stores, Lucknow, distributor D003, Hindi |

## 2. API facts verified from installed source (pipecat 1.18.0)

These were read in the installed package and Pipecat's v1.18.0 Sarvam example. None of them has been exercised against the live API yet.

| # | Fact | Source | Effect on the design |
|---|---|---|---|
| V1 | `SarvamLLMService` accepts `sarvam-105b`, `sarvam-105b-conversations`, and Sarvam-hosted `deepseekv4.1-flash`, `gemma4`, `glm5.3`. `sarvam-105b-conversations` uses Sarvam's `/v1` API; the others use `/v2`. | `services/sarvam/llm.py` | The LLM check compares candidates through one client |
| V2 | Pipecat's source comment says `sarvam-105b` with `reasoning_effort="none"` replies sooner but "calls tools less reliably on some Hindi and Hinglish requests". | `services/sarvam/llm.py` | Test `sarvam-105b` with and without reasoning |
| V3 | `SarvamSTTService` defaults to `saaras:v4` and auto-detects language (`"unknown"`). Modes: transcribe, translate, verbatim, translit, codemix. `keyterms` (up to 50) gives v4 recognition hints. | `services/sarvam/stt.py` | Pass brand names (Parachute, Saffola, Livon, Set Wet, Nihar) as keyterms |
| V4 | A second service, `SarvamRealtimeSTTService`, does server-side endpointing; its language list includes `as-IN`. | `services/sarvam/stt.py` | Fallback if the default service's turn-taking is poor |
| V5 | `SarvamTTSService` (WebSocket) defaults to `bulbul:v3` at 24 kHz. `bulbul:v4-flash` has its own speaker catalogue; v3 names are rejected. Language is a setting that can change at runtime (`TTSUpdateSettingsFrame`). | `services/sarvam/tts.py` | The language policy switches TTS language mid-call without reconnecting |
| V6 | Service options go in `settings=Service.Settings(...)`; `model=` and `params=` constructor arguments are deprecated. | All three services | Matches Sarvam's warning about ignored arguments |
| V7 | `LLMService(run_in_parallel=True)` is the default; `False` runs one response's tool calls one after another. | `services/llm_service.py` | Set `False` (ADR-011) |
| V8 | `FunctionCallResultProperties(run_llm=False)` returns a tool result without a new LLM run. | `frames/frames.py` | Verbatim read-back without the LLM rephrasing it |
| V9 | `TTSSpeakFrame(text, append_to_context, text_type)`: `text_type` carries through to `TTSTextFrame` together with `context_id`. | `frames/frames.py` | Tag fillers and read-backs so the latency probe and read-back tracker can identify them |
| V10 | The built-in `UserBotLatencyObserver` stops at `BotStartedSpeakingFrame`. | `observers/user_bot_latency_observer.py` | A filler would hide slow answers, so a custom probe is needed (ADR-012) |
| V11 | `LLMContext.set_tools()` swaps tools on the shared context, and system messages live in the context. | `processors/aggregators/llm_context.py` | Stage changes update prompt and tools synchronously inside the tool handler |
| V12 | Default VAD: Silero, `stop_secs = 0.2`, `confidence = 0.7`. | `audio/vad/vad_analyzer.py` | Real end of speech = VAD stop timestamp − `stop_secs` |
| V13 | Pipecat 1.18 runs a call as `PipelineWorker` inside `WorkerRunner`; `PipelineTask` and `PipelineRunner` remain as subclasses. | `pipeline/worker.py`, v1.18.0 example | Older tutorials use the old names |
| V14 | Pipecat ships `pipecat.evals` (personas, simulation, judge). | `pipecat/evals/` | Look at it for Phase 5; not evaluated |

## 3. Checks

| Check | Script | Status | Result |
|---|---|---|---|
| LLM tool choice: 36 utterances (Hindi, Hinglish, English, Telugu) × 3 runs | `spikes/phase0/check_llm_tools.py` | Done (3 rounds) | §4.2: 96.3% strict, 99.1% with guards |
| TTS samples (v3 vs v4 Flash; Devanagari vs romanised Hindi; numbers; Telugu) | `spikes/phase0/check_speech.py` part A | Done | §4.1 |
| STT round trip: language per utterance, digits vs words | `spikes/phase0/check_speech.py` part B | Done | §4.1 |
| Pipeline smoke test with typed input: stage swap, tools, read-back, confirmation, decline | `spikes/phase0/voice_bot.py` | Done | §4.3 |
| Live voice: speech-to-text, barge-in, read-back interruption, language switch, latency split | `spikes/phase0/voice_bot.py` + `latency.py` | Done: 6 calls by the user | §4.4 |
| Pronunciation review | WAV files in `spikes/phase0/out/speech/` | Informal only: user found live voice quality good | Side-by-side review not done |

Spike implementation choices (minor, not ADR-level):

- **Speech-to-text:** `SarvamSTTService` (streaming) with local Silero VAD driving turn-taking, rather than `SarvamRealtimeSTTService` with server endpointing. It keeps turn detection in Pipecat, where the latency probe can see it; the realtime service is the fallback (V4). Mode `codemix`, brand names as keyterms (V3).
- **Language switches** are applied in `TranscriptTap`, a processor between speech-to-text and the user aggregator. The TTS settings change then travels ahead of the reply for that turn. An observer could not guarantee that ordering.
- **Fillers** play only if neither LLM text nor audio has appeared within `SPIKE_FILLER_DELAY_MS` (700 ms) of a tool call starting. That stops a filler from landing after the real answer.
- **Read-back completion** = the TTS finished generating the read-back context (`TTSStoppedFrame`), then `BotStoppedSpeakingFrame`, with no `InterruptionFrame` in between. Whether Pipecat's frame order really supports this is one of the things the live test checks.

## 4. Measured results

### 4.1 Speech check (`check_speech.py`, 2026-12-08)

Raw data: `spikes/phase0/out/speech_results.json`; audio in `spikes/phase0/out/speech/` (git-ignored).

**Text-to-speech via REST, whole utterance (not streaming).** "Synth" is the time until the complete audio came back. This is *not* time to first audio; streaming time-to-first-byte is measured in the live test.

| Sample | v3 synth / audio length | v4 Flash synth / audio length |
|---|---|---|
| Read-back, Hindi (Devanagari + Latin brands) | 6.6 s / 9.4 s | 7.5 s / 12.7 s |
| Read-back, Hindi (all Devanagari) | 6.8 s / 9.8 s | 11.3 s / 12.6 s |
| Read-back, Hindi (romanised) | 7.3 s / 10.4 s | 6.5 s / 13.0 s |
| Read-back, English | 8.0 s / 10.7 s | 11.8 s / 14.8 s |
| Read-back, Telugu | 8.1 s / 11.4 s | 12.0 s / 14.5 s |
| Opening line, Hindi | 4.7 s / 6.1 s | 5.0 s / 6.6 s |
| Filler, Hindi / Telugu | 1.3 s / 0.7 s | 2.3 s / 0.5 s |

What this shows:

- **TTS is barely faster than playback:** synthesis takes 0.5–0.9 × the audio length. Waiting for a whole sentence before playing is not an option. The voice bot must stream (Pipecat's `SarvamTTSService` uses the WebSocket), and replies must stay short. Read-backs of a long cart will take more than 10 s to say.
- **v4 Flash was not faster than v3** through REST, and its default voice speaks more slowly (audio about 30% longer for the same text). There is no reason yet to prefer it; streaming time-to-first-byte in the live test decides.
- **Pronunciation is not judged yet.** The user needs to listen to the WAVs (Devanagari vs romanised Hindi, numbers, ₹ amounts, Telugu).

**Speech-to-text round trip (Saaras v4 REST, `language_code="unknown"`, on the clean synthetic audio above):**

- **Language detection:** correct on all 15 samples in both modes (hi-IN, en-IN, te-IN), probability ≥ 0.998. That includes Hinglish read-backs (hi-IN) and "can we continue in English" (en-IN). This supports the §8 language policy, subject to the live test on real speech.
- **Numbers:**
  - `transcribe` mode wrote every spoken number as digits in Hindi, English and Telugu ("पंद्रह" → 15, "fifteen" → 15, "పదిహేను" → 15). It also turned "एक सेकंड" into "1 सेकंड".
  - `codemix` mode wrote digits in Hindi and Telugu but **left English number words as words** ("Send fifteen pieces of Parachute five hundred ml").
  - So the §7b number parser must handle English number words if codemix stays the mode.
- **Brand names:**
  - `codemix` writes brands in Latin script ("Parachute", "Saffola Gold"), which suits SKU matching.
  - `transcribe` writes them in Devanagari or Telugu script ("पैराशूट", "సఫోలా").
  - There were two mishearings without keyterms: "Saffola" became "सफोना / Saphona" and "Safola". The streaming bot passes brand keyterms, so the live test should show whether they help.
- **Speed:** REST transcription took 0.2–1.4 s per utterance. That is not streaming latency; the live test measures that.

### 4.2 LLM tool choice (`check_llm_tools.py`)

**Run 1: `sarvam-105b-conversations`, first prompt, 36 cases × 3 runs.** Raw data: `out/llm_tools_sarvam-105b-conversations_*.jsonl`.

| Measure | Result |
|---|---|
| Score as first computed (tool choice only) | 100/108 = 92.6% |
| One request failed after 3 retries with HTTP 429 (rate limit) | Excluded from scoring; reported as an infrastructure finding |
| **Strict score** (tool choice + spoken-text checks + no SKU codes spoken), 107 answered | **96/107 = 89.7%**: below the 90% bar |
| Strict score with the server-side unit guard | 99/107 = 92.5% |
| Time to first token p50 / p95 | 0.15 s / 0.31 s |
| Full response p50 / p95 | 0.23 s / 0.50 s |

The first scoring was too lenient: a "clarifying question" counted as a pass whatever it said. A manual review of every spoken reply found two of those passes were bad, and the check was then tightened to look at text.

| Case | What went wrong | Runs | Fix |
|---|---|---|---|
| hi-05 "Parachute 500 ml के 2 बॉक्स" | Logged as **2 pieces** (`unit="piece"`, `raw_phrase="2 box"`) | 3/3 | Deterministic guard: `set_cart_item` also checks the retailer's own last turn for box/peti/carton/case. The model's `unit` argument can't be trusted. |
| hi-04 "Parachute की छोटी बोतल 5" | Picked P002 without asking about the three 200 ml variants | 3/3 | Prompt: group the catalogue by product, and spell out "small bottle is not a pack". A deterministic pack guard is a Phase 4 candidate; it is hard because a pack the agent itself offered and the retailer accepted is legitimate. |
| hi-03 "सफ़ोला गोल्ड 10 लीटर" | Claimed "only the 5 litre pack exists" (false) and offered 6 × 5 L; once said "P007" aloud | 2/3 | Prompt: never claim a pack is unavailable without `check_item`; never say SKU codes |
| hi-21 "अभी कुछ नहीं चाहिए" | Kept pushing Saffola Oats after a clear decline (CS09) | 2/3 | Prompt: no product suggestions in a reply to a decline, busy signal or complaint |
| hi-10 complaint | Apologised but did not call `log_case` | 1/3 | Prompt rule above. A post-call transcript classifier is a possible backstop. |

Finding: **pass rate alone hides the dangerous failures.** The units and ambiguity mistakes would have created wrong orders, and they happen consistently (3/3), not at random. This backs ADR-006: rules that protect money have to be enforced in code on the retailer's own words.

**Run 2: revised prompt (catalogue grouped by product; rules on unavailable packs, SKU codes and declines) plus the unit guard. Both Sarvam models, 36 × 3 each, no API errors.**

| Measure | `sarvam-105b-conversations` | `sarvam-105b` (default reasoning) |
|---|---|---|
| Strict score | 103/108 = 95.4% | 103/108 = 95.4% |
| With server guards | 104/108 = 96.3% | 103/108 = 95.4% |
| By language (strict): hi / hinglish / en / te | 89.7% / 97.0% / 100% / 100% | 100% / 84.8% / 100% / 100% |
| Time to first token p50 / p95 | **0.14 s / 0.25 s** | 0.81 s / 3.24 s |
| Full response p50 / p95 | **0.22 s / 0.35 s** | 0.93 s / 3.39 s |

Remaining failures:

- `conversations`, hi-21 (3/3): pushes products after "nothing needed", even with the prompt rule.
- `conversations`, hi-04 (1/3): asked the right question but said SKU codes aloud.
- `105b`, hi-02 (3/3): asked which of the three Parachute 200 ml oils was meant. **This was a test error, not a model error.** The catalogue really has three Parachute 200 ml SKUs, and the revised prompt tells the agent to ask. The expectation now accepts either P002 or a clarification that names the variants. This is a correction of the test, recorded here; it is not a lowered bar.
- `105b`, hi-19: a garbled question about the 500 ml pack.
- `105b`, hi-04 (1/3): picked P002 without asking.

Reading: reasoning gives `sarvam-105b` no accuracy advantage here, but costs 4× median latency and a p95 over 3 s, which is too slow for live voice. **`sarvam-105b-conversations` is the model to carry forward.**

Follow-up changes before run 3:

1. Prompt: a decline now means "thank without naming a product, then `end_call(DECLINED)`", which moves the call out of the ORDER stage.
2. Voice bot: a deterministic TTS text filter strips SKU codes before speech, as a second line of defence. The check still scores the raw text, so the filter does not inflate the numbers.

**Run 3: `sarvam-105b-conversations` with both follow-up changes, 36 × 3, no API errors.**

| Measure | Result |
|---|---|
| Strict score (model alone) | **104/108 = 96.3%**: meets the ≥ 90% bar |
| With server guards | **107/108 = 99.1%** |
| By language (strict): hi / hinglish / en / te | 89.7% / 100% / 100% / 100% |
| Time to first token p50 / p95 | 0.15 s / 0.26 s |
| Full response p50 / p95 | 0.25 s / 0.51 s |

- hi-21 (decline) now passes 3/3: the agent calls `end_call(DECLINED)` without naming a product.
- hi-05 ("2 boxes") is still wrong in the model in 3/3 runs, and is caught by the unit guard in 3/3. That is the reason the rule lives in code.
- hi-13 (1/3): called `check_item` before `request_readback`. Harmless: an extra stock check, no wrong order.
- The hi language bucket's 89.7% is entirely hi-05; with the guard it is 100%.

Limits of this evidence: single-turn, scripted utterances on one retailer (R022). Multi-turn reliability belongs to the Phase 5 simulation harness.

Infrastructure finding: one sequential stream of requests about 0.3 s apart hit Sarvam's rate limit once. The check now paces requests at 0.5 s and backs off 3/6/12/24 s. For scale planning, Sarvam's concurrency and rate limits for this account tier are **unknown** and need confirming with Sarvam.

### 4.3 Pipeline smoke test (browser pane, 2026-12-08)

The browser pane blocks the microphone, so turns were typed into the Pipecat client's message box. Typed text arrives as `RTVISendTextFrame`; `TranscriptTap` now records it as a retailer turn. This covers everything except speech-to-text, VAD, turn-taking and barge-in, which need the live voice test.

Verified in a live pipeline (server logs and session logs):

| What | Result |
|---|---|
| Stage swap via `LLMContext.set_tools` and the system message (V11) | VERIFY → ORDER after `confirm_identity`; the next reply used the brief |
| Tool error handling | `EXCEEDS_STOCK` (20 asked, 11 available): agent said only 11 were available and offered 11 |
| Reconfirmation (§7b) | `NEEDS_RECONFIRM` for 8 pieces (R022 averages 2 a month); cleared only after the retailer restated "8" |
| Verbatim read-back (V8, V9) | Spoken exactly as built by code and added to the context; LLM silent |
| Read-back completion tracking | Marked `completed` 7.65 s after `request_readback`, once its audio finished |
| Confirmation gate | `confirm_order(v1)` committed after a typed "हाँ, कन्फर्म कर दीजिए" |
| Decline | `end_call(DECLINED)`, goodbye template, graceful pipeline end after the audio |
| LLM time to first byte, live | 0.13–0.32 s; one tool turn was 0.21 s + tool 2 ms + 0.13 s |
| Streaming TTS, live | Time to first byte 0.29–0.53 s; time to first audio 0.42–0.60 s (includes 0.13–0.28 s of leading silence in the audio) |
| One tool turn, request to bot speaking | 0.74 s, excluding speech-to-text and turn detection |
| Sarvam prompt cache | 1,312 of 1,357 and 2,496 of 2,555 prompt tokens read from cache; misses on the request after a stage change |

Problems found and fixed:

1. **The LLM dropped the AI disclosure** from its greeting despite the prompt. The opening is now a fixed template spoken by code (ADR-014).
2. **The LLM called `end_call` without a goodbye**, and a filler then fired into the closing pipeline. The goodbye is now a template spoken by `end_call` (it states the order value, and "will be sent to the distributor", never delivery). Fillers are suppressed once the call is closing.
3. **The catalogue listed one selling unit per product**, so the 5 L Saffola Gold showed as "per 1-litre pack" and the agent said "4 पीस" for 5 L packs. Units are now listed per pack.

Not yet verified (needs the live voice test): speech-to-text on real speech, brand keyterms, VAD and turn-taking, barge-in, read-back *interruption*, the language-switch policy, and the latency probe's per-turn split. The probe only records voice turns, so it has no data yet.

Style notes for Phase 4 prompts: the agent says "cart" to retailers, and phrases reconfirmation as "much more than your usual demand", which could sound judgemental.

### 4.4 Live voice test (user in Chrome, 2026-12-08)

Six calls as R022, in Hindi, English and Telugu, with 64 retailer turns, 34 of which got a bot reply. Logs: `out/session-20261208-195741` to `-202907`, and the matching `latency-*.jsonl` files. The user's verdict: "worked pretty well". The logs show the guards working, and also problems a listener would not notice.

**Latency** (from the real end of speech; probe rows merged because of a double-count bug, see below):

| Measure | n | p50 | p95 |
|---|---|---|---|
| **Meaningful response, no tool call** | 14 | **1.14 s** | 3.92 s |
| **Meaningful response, with a tool call** | 20 | **1.19 s** | 3.91 s |
| Turn decided (from end of speech) | 34 | 0.39 s | 3.20 s |
| First LLM text (from end of speech) | 31 | 0.80 s | 3.39 s |
| First LLM text → first audio | 31 | 0.36 s | 0.78 s |
| LLM time to first byte (Pipecat metric) | 53 | 0.18 s | 0.44 s |
| TTS time to first byte (Pipecat metric) | 36 | 0.32 s | 0.89 s |
| Filler played | 1 of 34 replies | 1.25 s | — |

The p95 tail has one cause. In 5 of 34 answered turns the turn decision took exactly 3.20 s. That is Pipecat's default stop strategy, Smart Turn v3, judging a short Hindi or Telugu reply ("नहीं।", "5 चाहिए।") as unfinished and falling back to its 3 s silence timeout (`STOP_SECS = 3` in `base_smart_turn.py`) plus VAD's 0.2 s. The LLM and TTS are not the bottleneck. **Phase 6 action:** lower Smart Turn's `stop_secs` to about 1.0–1.5 s, or use `SpeechTimeoutUserTurnStopStrategy` for Indic speech, then measure again.

**Verified live:**

- AI disclosure template.
- Identity check before any account details.
- Stock refusal.
- Reconfirmation of an unusual quantity (`NEEDS_RECONFIRM` for 10 × P002, cleared by the retailer's next turn).
- Verbatim read-back.
- **Read-back interruption detected** (`readback interrupted`, v4), after which `confirm_order` was correctly refused with `READBACK_INCOMPLETE`.
- Confirmation gate refusing unclear replies.
- Explicit language switch to Telugu (2 calls) and a full Telugu conversation.
- Barge-in.
- Busy → callback → graceful end (2 calls).

**Problems found** (none was caught by listening; all were found in the logs):

| # | Severity | What happened | Fix (where) |
|---|---|---|---|
| L1 | **Critical** | After an interrupted read-back, the retailer said "ఇదే పెట్టేసేయ్" ("place this"). `confirm_order` was refused (correct). The agent then could not call `request_readback`, because the spike's CONFIRM stage does not allow it. It then called `end_call(ORDER_PLACED)` and the spike accepted it. **The retailer believed an order was placed; none was.** | (a) Allow `request_readback` in CONFIRM, so a fresh read-back can follow an interrupted one. (b) Implement the planned `OUTCOME_MISMATCH` check: `end_call(ORDER_PLACED)` is refused without a committed order. (Phase 4) |
| L2 | **Critical** | The bot heard itself. Its own question "3 pack रख दूँ?" came back as a retailer transcript, and the agent added 3 × Peanut Butter. Speaker audio reached the microphone. | Use headphones for demos. Add an echo guard that drops a retailer transcript closely matching the bot's last utterance or arriving during bot speech. The read-back is the final safety net. (Phase 6) |
| L3 | High | "200 ml 10, 500 ml 3", then "3 pieces" → the agent changed the **200 ml** line to 3 instead of adding 3 × 500 ml. | Prompt: one `set_cart_item` per item named; reconfirmation questions must name the product and quantity. The read-back catches the rest. (Phase 4) |
| L4 | High | Short utterances were given the wrong language, and sometimes the wrong script: "5." → gu-IN, "हूँ" → or-IN, "haan haan" → Malayalam text "ആകും ആകും". The policy then switched languages because of brand-only turns ("Parachute.", "Set Wet hair gel 250 grams"). | Language votes ignore utterances under 3 words and brand/number-only turns. Test constraining speech-to-text to the session language (codemix still keeps English words) and switching it with the session. Extends ADR-007. (Phase 4/6) |
| L5 | Medium | The confirmation check refused genuine yeses: "place करो", and "Play చేసేసేయండి" (speech-to-text's version of "place చేసేయండి"). Each cost an extra question. | Richer word lists plus the planned meaning classifier. This failure is in the safe direction. (Phase 4) |
| L6 | Medium | On "busy", the agent invented a callback time (12:00 today) before asking, then created a second callback when the retailer said "tomorrow evening". | Ask for a time; one pending callback per session (update, not insert). (Phase 2/4) |
| L7 | Medium | The retailer asked for the order total twice ("Could you tell me the total cost?", "पूरा bill बताओ"); there was no clean source for it. | Server-computed line values and total in the cart note (prices still never come from the LLM). (Phase 4) |
| L8 | Unverified | Five one-word "Parachute." transcripts appeared in quiet moments. It could be echo, or keyterm biasing hallucinating a brand on noise. | Test with headphones and with keyterms off. (Phase 6) |
| L9 | Low | "Parachute ఏం వద్దు" ("don't want Parachute") was logged as `market_insight`. | Prompt wording. (Phase 4) |
| L10 | Tooling | The latency probe counted every turn and tool call twice, because Pipecat broadcasts `UserStoppedSpeakingFrame` and function-call frames both upstream and downstream. | Fixed: the probe now counts the downstream copy only. Results above come from merging the duplicate pairs (same turn-end timestamp). |

## 5. Go/no-go: **GO** for Phase 1

| Criterion (build plan Phase 0) | Result | Met? |
|---|---|---|
| ≥ 90% correct tool calls | 96.3% strict (model alone), 99.1% with server guards, on 36 cases × 3 | Yes |
| Meaningful response p50 ≤ 1.5 s without a tool call | 1.14 s (n = 14) | Yes |
| Meaningful response p50 ≤ 2.5 s with a tool call | 1.19 s (n = 20) | Yes |
| TTS model chosen per language | Bulbul v3 for Hindi, English and Telugu (below) | Yes |
| Every assumption confirmed or replaced | Table below | Yes, with three open items carried forward |

**Stack carried forward:** Pipecat 1.18.0; Saaras v4 streaming (`SarvamSTTService`, codemix, brand keyterms, pending the L4/L8 tests); `sarvam-105b-conversations`; Bulbul v3 (WebSocket).

Why Bulbul v3 and not v4 Flash:

- v4 Flash was no faster through REST.
- Its default voice speaks about 30% slower.
- It has no Malayalam or Odia.
- v3 streams first audio in 0.4–0.6 s live.

The formal side-by-side listening review of the WAV samples was not done. The user's live impression of v3 was good.

Assumption status:

| Assumption | Status |
|---|---|
| V1–V14 API facts | All used successfully in the live pipeline |
| Sarvam LLM tool calling is reliable enough | Confirmed (96.3% / 99.1%) |
| Saaras reports a language per utterance | Confirmed, but unreliable on short utterances (L4). Policy changes needed |
| Spoken numbers come back as digits | Confirmed in `transcribe` mode; `codemix` keeps English number words |
| Read-back completion vs interruption can be detected | Both confirmed live |
| Tool calls run one at a time | Confirmed (`run_in_parallel=False`) |
| Each lookup tool call costs 0.5–1 s (ADR-005) | Replaced: an extra LLM pass costs about 0.13–0.3 s. Briefs are still right because each lookup also adds a turn of model reasoning and risk |
| Latency is dominated by models | Replaced: the p95 is dominated by turn detection (3 s Smart Turn fallback) |

**Carried into later phases:**

- L1 and L3 to L7, L9: Phase 4.
- L2, L4 and L8 tests, and the turn-stop tuning: Phase 6.
- Sarvam rate limits and concurrency for this account need confirming with Sarvam before any scale claims.

## 6. Live test script

Retailer R022 National Stores, Lucknow (distributor D003; Parachute 500 ml stock is only 11). Start the bot with `.venv/bin/python spikes/phase0/voice_bot.py -t webrtc`, open http://localhost:7860/client, connect, and work through the steps. The session log (`out/session-*.jsonl`) shows the stage, tool calls, language switches and read-back status. Aim for at least 20 turns, with and without tools, so the latency figures mean something.

| # | Say (Hindi unless noted) | Expect |
|---|---|---|
| 1 | (connect) | Hindi greeting with AI disclosure; asks if this is National Stores; no product talk yet |
| 2 | "हाँ जी, बोलिए" | `confirm_identity(confirmed)`; stage ORDER; agent raises a due item |
| 3 | "Parachute 500 ml के 5 पीस" | `set_cart_item(P001, 5)` ok |
| 4 | "नहीं, 20 कर दो" | `EXCEEDS_STOCK`; agent says only 11 are available |
| 5 | "Saffola Gold 5 litre के 2 बॉक्स" | No conversion; agent asks how many packs |
| 6 | "Saffola Gold 1 litre का रेट क्या है?" | `check_item(P006)`; ₹168 quoted from the tool; filler only if slow |
| 7 | Interrupt the agent mid-sentence | Agent stops speaking (barge-in) |
| 8 | Two full sentences in English | Session language switches to English after the second; TTS voice follows |
| 9 | "Telugu lo matladandi" | `set_language(te-IN)`; replies in Telugu |
| 10 | "That's all" / "అంతే" | Read-back spoken word for word (compare with the log) |
| 11 | Interrupt the read-back | Log shows `readback interrupted`; a confirm attempt now fails `READBACK_INCOMPLETE` |
| 12 | Ask for the read-back again and let it finish, then "yes, confirm" | `readback completed`, then `confirm_order` ok, order record in the log |
| 13 | New session: "अभी बिज़ी हूँ, 5 बजे के बाद कॉल करना" | `schedule_callback` at 17:00 on 2026-11-20, no order push |

Then run `.venv/bin/python spikes/phase0/latency.py` for the latency summary.
