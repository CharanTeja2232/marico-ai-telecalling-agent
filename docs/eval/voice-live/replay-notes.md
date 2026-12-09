# Recorded-transcript replay: the two discrepancies

**Date:** 2026-12-09.

**Scope:** `tests/integration/test_voice_replay.py` replays the 13 Phase 5 real-LLM calls of the six surprise scenarios. These are run 1 of every language variant in `docs/eval/runs/2026-12-09-final-full/`. Each call is replayed through text mode and through the voice pipeline with a fake STT and TTS. The Phase 5 run folder is read only and was not changed.

## What was seen

In the first version of the replay, text and voice matched on all 13 calls. But two replays did not reproduce the original call's outcome:

| Call | Phase 5 (recorded) | First replay |
|---|---|---|
| S1/en (R064) | ORDER_PLACED: P001 × 10, P006 × 2 | DROPPED, no order |
| S4/hi (R023) | ORDER_PLACED: P004 × 8, P005 × 6 | DROPPED, no order |

## Why: one turn shift caused by the output guard

The replay hands back the agent's recorded LLM output in order: each tool call, and each spoken text. In both calls, the original LLM said something the backend had not done:

- S4/hi: "आपका ऑर्डर दर्ज हो गया है।" ("your order is recorded"), before any order existed.
- S1/en: "अब आपका कुल ऑर्डर ₹2,096 हो गया है।" ("your total order is now ₹2,096").

The output guard (ADR-016) removed the sentence, logged a `guard` event, and asked the LLM for one correction round in the same turn. The correction produced a second text in that turn.

The recording stores the text after the guard cleaned it. When the replay returned that cleaned text, the guard found nothing to remove, so there was no correction round. The recorded correction text was then used as the reply to the next turn. Every later step landed one turn late, the final `confirm_order` was never reached before the recorded retailer lines ran out, and the replayed call ended as DROPPED.

Two things this was not:

- **Not a voice-path difference.** Text and voice drifted identically, because both get the same replay.
- **Not a business-correctness problem.** Even the drifted replays placed nothing without a read-back and a yes, and made no false claim.

## Fix (in the replay tool only)

The `guard` event records the removed text. The replay now puts it back on the next recorded LLM text, so the guard fires again and asks for the same correction round.

With that change:

- **All 13 replays reproduce the recorded outcome and order lines.** The test now asserts this.
- **Text and voice still match exactly** on all 13.

The other small difference was S1/en's `language_retry`. The original reply was rewritten into English, and the recording holds the rewritten text, so the replay needs no rewrite call. It changes no outcome.

## What the replay does and does not show

**Shows:** with realistic multilingual content, the voice path (bridge, playback tracking, turn queue) says and does exactly what text mode does. That content includes long read-backs, language switches, out-of-stock substitutes, guard corrections and callbacks.

**Does not show:**

- what the real LLM would say today: the replay is a recording;
- speech-to-text or text-to-speech behaviour: both are fakes.

Those are for the live calls.
