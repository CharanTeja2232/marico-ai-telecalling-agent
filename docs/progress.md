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
  - `spikes/phase0/voice_bot.py` (Pipecat browser bot with stage swap, verbatim read-back, read-back tracker, language policy, fillers) and `spikes/phase0/latency.py` (meaningful vs filler latency probe and summary). Written; imports, tool schemas and the prompt/tool swap checked offline. **Never run against Sarvam.**

## In progress

- Nothing. Phase 0 is waiting on the Sarvam key.

## Not started

- Running the automated checks.
- The live voice test (needs the user speaking in the browser).
- Pronunciation review of the WAV samples (needs the user's ears).
- Phase 0 report results and the go/no-go.

## Blockers

| Blocker | Needed for | Owner |
|---|---|---|
| `.env` does not exist, so there is no `SARVAM_API_KEY` | Every Phase 0 check | User: `cp .env.example .env`, then add the key |
| Docker not installed | Phase 1 (Postgres) | User |

## Repository

Git repository initialised on 2026-12-08 (branch `main`, no remote). The challenge inputs (PDF, workbook, CSV) are deliberately left untracked until the user decides whether they belong in version control.

## Assumptions not yet verified

- Sarvam LLM tool-calling accuracy and latency for Hindi, Hinglish and Telugu.
- Saaras streaming returns a detected language per utterance in codemix mode.
- How Saaras writes spoken numbers (digits or words), which affects plan §7b.
- Read-back completion vs interruption can be told apart from Pipecat frames.
- Bulbul v4 Flash works without an explicit speaker, and Hindi voices exist for it.
- Each lookup tool call costs roughly 0.5–1 s (ADR-005).

## Next steps

1. User: create `.env` with `SARVAM_API_KEY`.
2. Run `check_speech.py` and `check_llm_tools.py`, then record the results in the spike report.
3. Live session with the user, following the test script in report §6.
4. Write up the results and the go/no-go, then review them with the user before Phase 1.
