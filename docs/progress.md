# Progress

Last updated: 2026-12-08

## Current phase

**Phase 0: voice and model spike (in progress).** Acceptance criteria: [build-plan §11](build-plan.md#phase-0-voice-and-model-spike-throwaway-code). Findings: [spikes/phase0-report.md](spikes/phase0-report.md).

## Done

- Read and analysed the challenge brief and workbook. The data quirks that shape the design are captured in the build plan and in ADR-008 and ADR-013.
- Design approved: [build-plan.md](build-plan.md) v1.1 and ADR-001 to ADR-013 in [decisions.md](decisions.md).
- Project docs: CLAUDE.md, README, architecture, decisions, progress, spike and eval folders.
- Phase 0 so far:
  - `.venv` (Python 3.12) with pipecat-ai 1.18.0 and the Sarvam, WebRTC, Silero and runner extras, plus pandas and openpyxl.
  - Pipecat and Sarvam APIs verified from installed source (report §2, V1–V14). Nothing has been called live yet.
  - `spikes/phase0/common.py`: catalogue, stock and history for R022 loaded from the workbook; stage prompts; 10 tool schemas; spike versions of the stage machine, cart, read-back and confirmation. An offline smoke test passed (stage gating, units, stock, read-back in 3 languages, confirmation gate).
  - `spikes/phase0/check_llm_tools.py`: 36 scripted cases. Cases and matchers validated offline; **not run against the API.**
  - `spikes/phase0/check_speech.py`: written; **not run.**
  - `spikes/phase0/voice_bot.py` and `spikes/phase0/latency.py` written.
  - **Speech check run** (report §4.1):
    - Saaras detected the language correctly on all 15 synthetic samples.
    - `transcribe` mode writes numbers as digits; `codemix` leaves English number words as words.
    - REST text-to-speech is only 0.5–0.9× real time, so streaming is required.
  - **LLM check run, 3 rounds** (report §4.2):
    - `sarvam-105b-conversations` scored 96.3% strict and 99.1% with guards, with a full response in 0.25 s p50; it is chosen.
    - `sarvam-105b` with reasoning was no more accurate and 4× slower.
  - **Pipeline smoke test** through the client's message box (report §4.3):
    - Verified live: stage swap, stock refusal, reconfirmation, verbatim read-back with completion tracking, the confirmation gate, and a graceful decline.
    - Streaming TTS first audio was 0.42–0.60 s.
  - Fixes from the findings:
    - unit guard on the retailer's own words
    - revised prompt
    - SKU-code filter on speech
    - template opening and closing (ADR-014)
    - per-pack units in the catalogue
    - typed turns recorded
    - no filler at call close

## In progress

- Phase 0 live voice test with the user.

## Not started

- Pronunciation review of the WAV samples (needs the user's ears).
- Phase 0 go/no-go write-up.

## Blockers

| Blocker | Needed for | Owner |
|---|---|---|
| Docker not installed | Phase 1 (Postgres) | User |

## Repository

Git repository initialised on 2026-12-08 (branch `main`, no remote). The challenge inputs (PDF, workbook, CSV) are deliberately left untracked until the user decides whether they belong in version control.

## Assumptions not yet verified

- Speech-to-text accuracy on real (not synthetic) speech, brand keyterms, and the detected language per utterance on the streaming endpoint.
- Read-back *interruption* detection (the completion path is verified).
- VAD and turn-taking feel, barge-in, and the language-switch policy in a live call.
- End-to-end meaningful-response latency on voice turns (the LLM and TTS parts are measured; speech-to-text and turn detection are not).
- Pronunciation quality of numbers, ₹ amounts, brand names and Telugu.
- Sarvam rate limits and concurrency for this account (one 429 seen).

## Next steps

1. User: live voice test in your own browser (the pane blocks the microphone), following report §6.
2. User: listen to the WAV samples in `spikes/phase0/out/speech/`.
3. Run `latency.py` on the recorded sessions, then write the go/no-go, then review with the user before Phase 1.
