# Phase 0 Report: Voice and Model Spike

**Status: in progress. No measurements yet.** Acceptance criteria are in [build-plan §11, Phase 0](../build-plan.md#phase-0-voice-and-model-spike-throwaway-code). This report records what has been verified, what has been measured, and what is still assumed.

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
| LLM tool choice: 36 utterances (Hindi, Hinglish, English, Telugu) × 3 runs | `spikes/phase0/check_llm_tools.py` | Written; cases and matchers validated offline | Not run: needs `SARVAM_API_KEY` |
| TTS samples (v3 vs v4 Flash; Devanagari vs romanised Hindi; numbers; Telugu) | `spikes/phase0/check_speech.py` part A | Written | Not run |
| STT round trip: language per utterance, digits vs words | `spikes/phase0/check_speech.py` part B | Written | Not run |
| Live voice: barge-in, stage swap, verbatim read-back, read-back completion detection, language switch, latency split | `spikes/phase0/voice_bot.py` + `latency.py` | Written. Imports, tool schemas and the prompt/tool swap checked offline | Not run: needs the key and a live session (script in §6) |
| Pronunciation review | WAV files in `spikes/phase0/out/speech/` | Needs the user's ears | Not done |

Spike implementation choices (minor, not ADR-level):

- **Speech-to-text:** `SarvamSTTService` (streaming) with local Silero VAD driving turn-taking, rather than `SarvamRealtimeSTTService` with server endpointing. It keeps turn detection in Pipecat, where the latency probe can see it; the realtime service is the fallback (V4). Mode `codemix`, brand names as keyterms (V3).
- **Language switches** are applied in `TranscriptTap`, a processor between speech-to-text and the user aggregator. The TTS settings change then travels ahead of the reply for that turn. An observer could not guarantee that ordering.
- **Fillers** play only if neither LLM text nor audio has appeared within `SPIKE_FILLER_DELAY_MS` (700 ms) of a tool call starting. That stops a filler from landing after the real answer.
- **Read-back completion** = the TTS finished generating the read-back context (`TTSStoppedFrame`), then `BotStoppedSpeakingFrame`, with no `InterruptionFrame` in between. Whether Pipecat's frame order really supports this is one of the things the live test checks.

## 4. Measured results

None yet.

## 5. Go/no-go

Pending. The criteria are in build-plan Phase 0: at least 90% correct tool calls; meaningful-response p50 ≤ 1.5 s without a tool call and ≤ 2.5 s with one; a TTS model chosen per language; every assumption confirmed or replaced.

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
