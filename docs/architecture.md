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

```mermaid
stateDiagram-v2
    [*] --> PRECHECK
    PRECHECK --> SKIPPED: DNC / suppressed / outside window / language not enabled
    PRECHECK --> VERIFY
    VERIFY --> ORDER: confirm_identity(confirmed)
    VERIFY --> CLOSE: wrong party / unsure twice / busy / DNC
    ORDER --> CONFIRM: request_readback (all lines valid)
    CONFIRM --> ORDER: cart changed / stock or price changed
    CONFIRM --> CLOSE: confirm_order committed
    ORDER --> CLOSE: callback / DNC / declined
    CLOSE --> ENDED: end_call
    SKIPPED --> [*]
    ENDED --> [*]
```

Each stage decides two things: what the LLM can see (the prompt) and what it can do (the tools). The full stage table is in [build-plan §5](build-plan.md#5-stage-machine).

## 4. Voice pipeline

### Pipecat in five concepts

- **Frame.** Everything moving through the pipeline is a typed frame: audio chunks (`InputAudioRawFrame`, `TTSAudioRawFrame`), text (`TranscriptionFrame`, `LLMTextFrame`, `TTSTextFrame`), and control and system signals (`VADUserStoppedSpeakingFrame`, `InterruptionFrame`, `BotStartedSpeakingFrame`, `FunctionCallInProgressFrame`). System frames jump the queue, so an interruption is never stuck behind audio.
- **Processor and pipeline.** A `Pipeline` is an ordered list of processors. Each one receives frames, may transform them, and pushes frames downstream (towards the speaker) or upstream (back towards the microphone side). Services such as speech-to-text, the LLM and text-to-speech are processors.
- **Context aggregators.** The user aggregator collects transcripts into a user message and decides when the user's turn has ended, using voice activity detection (Silero) plus turn strategies. Then it triggers the LLM. The assistant aggregator records what the bot actually said, including partial text when interrupted, back into the shared `LLMContext`.
- **Function calling.** The LLM service streams a tool call. Pipecat runs the registered handler, the handler returns a result through `result_callback`, and Pipecat runs the LLM again with the result. `FunctionCallResultProperties(run_llm=False)` skips that second LLM run; we use it for the verbatim read-back.
- **Worker, runner and observers.** A `PipelineWorker` runs one pipeline (one call), and a `WorkerRunner` hosts workers. Observers see every frame push without being in the pipeline. They're used for latency measurement and read-back completion tracking. (Pipecat 1.18 renamed `PipelineTask` and `PipelineRunner` to these.)

### Frame flow for one turn

```mermaid
flowchart LR
    IN[transport.input<br/>WebRTC mic audio] --> STT[SarvamSTTService<br/>Saaras v4, streaming]
    STT -->|TranscriptionFrame + language| UA[user aggregator<br/>Silero VAD + turn end]
    UA -->|LLMContextFrame| LLM[SarvamLLMService<br/>tools per stage]
    LLM -->|LLMTextFrame| TTS[SarvamTTSService<br/>Bulbul, WebSocket]
    LLM -.->|function call| H[tool handler → agent core]
    H -.->|TTSSpeakFrame read-back / filler| TTS
    TTS -->|TTSAudioRawFrame| OUT[transport.output<br/>speaker]
    OUT --> AA[assistant aggregator<br/>what was actually said]
```

What happens in one turn:

1. The retailer stops talking. Silero VAD emits `VADUserStoppedSpeakingFrame` (after `stop_secs`, 0.2 s by default), and the turn strategy decides the turn is over.
2. Saaras returns the final transcript and the detected language. The agent core records the turn, which the language policy and the confirmation checks need.
3. The LLM streams text, or a tool call. For a tool call, the bridge runs the agent-core handler under the session lock. If the stage changes, the bridge swaps the system prompt and tool list in the shared context before the next LLM run.
4. Text-to-speech streams audio as sentences arrive. If the retailer barges in, an `InterruptionFrame` cancels in-flight LLM and TTS output. The assistant aggregator keeps only what was actually spoken.

### Latency points

The latency probe ([ADR-012](decisions.md#adr-012-latency-measured-as-meaningful-response-separately-from-filler)) timestamps each step. All times run from the real end of speech, which is the VAD timestamp minus `stop_secs`:

```text
speech end ─► VAD stop ─► final transcript ─► turn end ─► LLM first token ─► [tool call ─► tool result ─► LLM again] ─► TTS first audio
                                                                    └─ (if slow) filler first audio, reported separately
```

## 5. Data flow by phase of a call

| When | What happens | Where |
|---|---|---|
| Before | Eligibility checks (DNC, suppression, window, language), call brief, priority | `recommend/` → `call_briefs` |
| During | Transcripts, tool calls, cart versions, stage and language changes | `call_sessions.state`, `call_events` |
| Commit | Stock decrement, order, items, movements, outbox row: one transaction | `orders`, `order_items`, `inventory_movements` |
| After | OMS submission with retries; post-call summary; dashboard | OMS worker, `api/`, `web/` |

## 6. Scaling (summary)

For 5 lakh calls a day, call sessions scale horizontally because each one is independent. Session state moves to Redis or Postgres, and a queue feeds the dialler. The binding constraint is peak concurrency: 40% of retailers prefer 17:00–19:00, which means about 5,000 simultaneous connected calls before retries and ring time. The full roadmap is a Phase 8 deliverable.
