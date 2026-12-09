# Architecture

How the system fits together and how a call flows through it. Schema, tool contracts and business rules are in [build-plan.md](build-plan.md); the reasons for each choice are in [decisions.md](decisions.md).

**Build status** (updated with [progress.md](progress.md)):

- **Built:**
  - the Phase 0 spike (`spikes/phase0/`)
  - Phase 1's Postgres schema, workbook ingestion and data-quality report (`src/salesagent/config.py`, `src/salesagent/db/`)
  - Phase 2's domain services (`src/salesagent/domain/`) and the mock OMS (`src/salesagent/api/oms_mock.py`)
  - Phase 3's recommendation rules, call briefs and day scheduler (`src/salesagent/recommend/`)
  - Phase 4's agent core in text mode (`src/salesagent/agent/`): stages, 10 tools, prompts, templates, confirmation checks, language policy, LLM adapter, `Conversation`, CLI
  - Phase 5's scenario harness (`src/salesagent/eval/`): personas, LLM-played retailer, deterministic checks (evaluator v2), runner, report, re-scoring.
  - Phase 5 agent fixes (ADR-016):
    - backend-authorised outcome speech;
    - output guard (`agent/guards.py`);
    - decline and confirmation gates;
    - pack and quantity evidence;
    - pitch cap;
    - a one-shot language rewrite.

    Plus the request ledger (`agent/requests.py`, ADR-017). **Phase 5 complete (2026-12-09).** **Phase 6 (voice) approved 2026-12-09, in progress** ([phase6-plan.md](phase6-plan.md), ADR-018).
    Built and tested without audio: the voice bridge (`voice/bridge.py`), the pipeline (`voice/pipeline.py`) and the latency report (`voice/report.py`). Live runs are pending.
- **Designed, not built:** everything else below.

## 1. Components

```mermaid
flowchart LR
    subgraph Pre-call
        WB[(Workbook)] -->|ingest| DB[(Postgres)]
        DB --> REC[recommend: rules, briefs, scheduler]
        REC -->|call_briefs| DB
    end

    subgraph During the call
        R((Retailer)) <-->|audio, WebRTC| VP[voice: Pipecat pipeline<br/>transport, VAD, turn stop, STT, TTS, playback]
        VP -->|final transcript + language| BR[voice bridge]
        BR -->|Say list: template / llm text| VP
        VP -.->|playback started / finished / interrupted| BR
        BR <-->|handle one turn| CORE[agent core: Conversation, stages, tools, guards, ledger, read-back, confirmation, language]
        CORE --> DOM[domain: catalog, inventory, cart, orders, cases]
        DOM <--> DB
        VP <-->|STT, TTS| SV[Sarvam Saaras / Bulbul]
        CORE <-->|LLM| SVL[Sarvam LLM]
    end

    subgraph Post-call
        DB --> OUT[OMS retry worker] -->|Idempotency-Key| OMS[Mock distributor OMS]
        DB --> UI[Operator dashboard]
    end
```

The LLM is called only by the agent core; Pipecat never sees tools or prompts ([ADR-018](decisions.md#adr-018-voice-pipecat-owns-audio-and-turns-the-agent-core-owns-the-turn)).

Dependencies point one way: `domain` ← `recommend` ← `agent` ← `voice` / `api` / `eval`. The agent core never imports Pipecat ([ADR-002](decisions.md#adr-002-pipecat-for-voice-framework-free-agent-core-no-langgraph)). That's why the text runner, the scenario simulator and the voice bridge can all drive the same logic.

## 1a. Voice path (Phase 6, ADR-018)

One turn, from the retailer's last word to the agent's first meaningful audio:

```mermaid
sequenceDiagram
    participant Mic as Browser mic
    participant P as Pipecat: VAD + turn stop + Saaras STT
    participant B as Bridge (asyncio)
    participant W as Worker thread
    participant C as Conversation (agent core)
    participant T as Bulbul TTS + playback

    Mic->>P: audio frames
    P->>P: retailer stops speaking (VAD), turn judged complete
    P->>B: final transcript + language
    B->>B: drop duplicates / echo of the bot's own words; one turn at a time
    B->>W: run handle(text, language) off the event loop
    W->>C: LLM rounds, tools, guards (blocking I/O)
    C-->>W: Say list (templates and LLM text)
    W-->>B: result
    B->>T: speak each Say (read-back tagged)
    T-->>B: playback started / finished / interrupted
    B->>C: read-back marked completed only when its audio finished uninterrupted
```

- **Single source of truth:** state, tools and business rules live only in `Conversation`. The bridge holds no business state. It holds only plumbing: the current turn, what is being spoken, and timing.
- **Interruptions:** when the retailer starts talking, Pipecat interrupts the bot. The bridge marks every Say that had not finished playing as *cut*, and a cut read-back cannot be confirmed. If the turn that cut it turns out to be the bot's own echo, a duplicate or wordless noise, the bridge says the cut part again, once.
- **Never two turns at once:** one job queue and one worker thread. Turns that arrive while the core is working are merged into one. A reply that is ready while the retailer is still talking waits until they stop.
- **Latency is measured per stage:** STT finalisation, agent processing (LLM rounds, tools, language rewrite) and TTS time to first audio. The headline figure is the end of the retailer's speech to the first meaningful audio (fillers excluded, ADR-012).

## 2. Call lifecycle

```mermaid
sequenceDiagram
    participant S as Scheduler
    participant A as Agent core
    participant L as LLM
    participant D as Domain + DB
    participant R as Retailer

    S->>A: start session (brief, eligibility checked: DNC, suppression, window, language)
    A->>R: AI disclosure + "am I speaking with <shop>?"  (VERIFY: name only)
    R->>A: "haan ji"
    L->>A: confirm_identity(confirmed)
    A->>A: stage ORDER, brief added to prompt
    loop ordering
        R->>A: "Parachute 500 ml ke 15"
        L->>A: set_cart_item(P001, 15, piece)
        A->>D: live stock + price check
        D-->>A: ok, cart v3
    end
    R->>A: "bas itna hi"
    L->>A: request_readback()
    A->>R: deterministic read-back of cart v3 (spoken verbatim, stage CONFIRM; in voice it counts only once its audio has played to the end without interruption)
    R->>A: "haan, confirm"
    L->>A: confirm_order(v3)
    A->>A: checks: read-back completed, reply after it, words + meaning + content agree
    A->>D: one transaction: lock stock rows, re-check, decrement, insert order (oms_status PENDING)
    D-->>A: order_id
    A->>R: thanks, goodbye (stage CLOSE → end_call)
    D-->>D: retry worker submits to OMS later (outbox)
```

## 3. Stage machine

As implemented (`agent/stages.py`, `agent/tools.py`):

- An outcome tool ends the call directly with its backend template.
- CLOSE is where a call waits when an outcome is reached while one of the retailer's requests is still open (ADR-017), or after a wrong party.

```mermaid
stateDiagram-v2
    [*] --> PRECHECK
    PRECHECK --> SKIPPED: scheduler (DNC / suppressed / nothing due / language not enabled → human queue)
    PRECHECK --> VERIFY: opening template (AI disclosure)
    VERIFY --> ORDER: confirm_identity(confirmed)
    VERIFY --> CLOSE: wrong party / unsure twice
    ORDER --> CONFIRM: request_readback (all lines valid)
    CONFIRM --> ORDER: cart changed / stock or price changed
    CONFIRM --> ENDED: confirm_order committed (order template)
    ORDER --> ENDED: schedule_callback / set_do_not_call / end_call (outcome template)
    CONFIRM --> CLOSE: outcome reached but a request is still open (A14)
    ORDER --> CLOSE: outcome reached but a request is still open (A14)
    CLOSE --> ENDED: request handled, then end_call
    SKIPPED --> [*]
    ENDED --> [*]
```

Each stage decides two things:

- what the LLM can see: the prompt;
- what it can do: the tools.

The global tools (`schedule_callback`, `log_case`, `set_do_not_call`, `set_language`, `end_call`) are allowed in every stage until ENDED. The full stage table is in [build-plan §5](build-plan.md#5-stage-machine).

## 4. Voice pipeline (ADR-018)

### Pipecat in five concepts, and how this project uses them

- **Frame.** Everything moving through the pipeline is a typed frame:
  - audio (`InputAudioRawFrame`, `TTSAudioRawFrame`);
  - text (`TranscriptionFrame`, `TTSSpeakFrame`, `TTSTextFrame`);
  - control and system signals (`VADUserStoppedSpeakingFrame`, `InterruptionFrame`, `BotStartedSpeakingFrame`).

  System frames jump the queue, so an interruption is never stuck behind audio.
- **Processor and pipeline.** A `Pipeline` is an ordered list of processors. Each one receives frames and pushes frames downstream (towards the speaker) or upstream. STT and TTS are processors. So are our `TranscriptTap`, `VoiceBridge` and `PlaybackTap`.
- **User aggregator, for turn-taking only.** Silero VAD plus Smart Turn decide when the retailer has finished. It then broadcasts the turn's text (`LLMContextUserTurnFrame`), and an `InterruptionFrame` when the retailer starts talking over the bot. Its LLM context is never sent to an LLM.
- **No Pipecat LLM service and no Pipecat function calling.** The bridge hands each finished turn to `Conversation.handle`, the evaluated agent core. The core runs the LLM, the tools, the guards and the templates. This is the change from the Phase 0 spike, which ran the LLM inside Pipecat.
- **Worker and runner.** A `PipelineWorker` runs one pipeline (one call); a `WorkerRunner` hosts workers. Pipecat 1.18 renamed `PipelineTask` and `PipelineRunner` to these.

### Frame flow for one turn

```mermaid
flowchart LR
    IN[transport.input<br/>WebRTC mic] --> STT[Saaras v4 STT<br/>streaming, codemix]
    STT -->|TranscriptionFrame + language| TT[TranscriptTap<br/>language, repeated finals]
    TT --> UA[user aggregator<br/>Silero VAD + Smart Turn]
    UA -->|turn text; InterruptionFrame on barge-in| BR[VoiceBridge<br/>echo / duplicate filter, job queue]
    BR <-->|worker thread| CORE[Conversation.handle<br/>LLM, tools, guards, templates]
    BR -->|TTSSpeakFrame per Say| TTS[Bulbul v3 TTS]
    TTS --> PT[PlaybackTap<br/>synthesised / played / cut]
    PT --> OUT[transport.output<br/>speaker]
    PT -.->|played or cut| BR
```

**What happens in one turn:**

1. The retailer stops talking. VAD emits `VADUserStoppedSpeakingFrame`, and Smart Turn decides the turn is over.
2. Saaras's final transcript and detected language arrive. `TranscriptTap` notes the language. The aggregator releases the turn text.
3. The bridge drops the turn if it is an echo of what the bot was saying, or a duplicate. Otherwise it queues a job. One worker runs `Conversation.handle` in a thread, one turn at a time.
4. Each returned `Say` becomes its own `TTSSpeakFrame`. `PlaybackTap` reports each one as played (synthesis finished, then the bot stopped speaking) or cut (an interruption arrived first).
5. A read-back counts as heard (`readback_played`) only when it was played. A cut read-back can't be confirmed.

### Latency points

Each answered turn writes a `latency` event. All times run from the real end of speech, which is the VAD timestamp minus `stop_secs`. The report is `python -m salesagent.voice.report`.

```text
speech end ─► final transcript (stt_ms) ─► turn released (turn_ms) ─► queue ─► agent (agent_ms: LLM rounds, tools, rewrite)
           ─► TTS first audio (tts_ms) ═► first meaningful audio (meaningful_ms, the headline; ADR-012)
```

Live A0 (2026-12-09, 11 turns): meaningful p50 1,153 ms, p95 2,306 ms ([results](eval/voice-live/results.md)).

## 5. Data flow by phase of a call

| When | What happens | Where |
|---|---|---|
| Before | Eligibility checks (DNC, suppression, window, language), call brief, priority | `recommend/` → `call_briefs` |
| During | Transcripts, tool calls, cart versions, stage and language changes | `call_sessions.state`, `call_events` |
| Commit | Stock decrement, order, items, movements, outbox row: one transaction | `orders`, `order_items`, `inventory_movements` |
| After | OMS submission with retries (`domain/oms.process_outbox`: implemented and tested against the mock OMS; not run as a standing process in the prototype); dashboard | `domain/oms.py`, `api/` |

## 6. Scaling (summary)

For 5 lakh calls a day, call sessions scale horizontally because each one is independent. Session state moves to Redis or Postgres, and a queue feeds the dialler. The binding constraint is peak concurrency: 40% of retailers prefer 17:00–19:00, which means about 3,100 simultaneous lines at peak (about 2,700 in conversation), or 4,000 with headroom. The full capacity and cost plan is [Deliverable B](delivery/B-architecture-and-scaling.md), recomputed by `scripts/capacity.py`.
