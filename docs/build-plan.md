# Build Plan: Marico AI Telecalling Agent

Status: approved design v1.1, 2026-12-08 (v1.1 adds the safeguards in §7, §7a, §7b, §9 and §9a).

This is a living plan: it guides the build and changes when experiments or implementation show a better way. Reasoning, alternatives and evidence for each decision live in [decisions.md](decisions.md); current state lives in [progress.md](progress.md). When this plan changes significantly, add or supersede an ADR.

## 1. Decisions

Summary only; see ADR-001 to ADR-013 for the reasoning.

- One tool-calling LLM agent per call, driven by a deterministic Python stage machine. No LangGraph, no multi-agent.
- Pipecat handles voice: WebRTC transport, speech-to-text, text-to-speech, turn-taking, interruptions, and running tools in voice mode.
- The agent core (stages, session state, tools, prompts, read-back, confirmation check, language policy) has no Pipecat imports. The text runner, the scenario simulator and the voice bridge all drive the same core.
- Postgres is the source of truth for orders, cases, callbacks and inventory. The LLM's conversation history is never treated as order state.
- Personalisation comes from precomputed call briefs. Stock and price are always re-read from the database on every cart change, at read-back and at commit.
- An order is committed only after a complete read-back of the current cart version, followed by an explicit "yes" from the retailer.
- Language is a session-level setting. It changes only on an explicit request or sustained evidence, not after every utterance.
- All business thresholds live in config, not code.
- Reference date `AS_OF_DATE = 2026-11-20` (all "days since last order" values and the inventory snapshot are anchored there).
- Sarvam: Saaras v4 for speech-to-text; Bulbul for text-to-speech (v3 or v4 Flash per language, chosen in Phase 0); `sarvam-105b-conversations` as the LLM, confirmed by Phase 0 measurements (ADR-003). The adapter stays provider-neutral.
- The opening (with AI disclosure), read-back and closing are templates spoken by code, never LLM output (ADR-014).
- Demo languages: Hindi, English, Telugu.
- Postgres runs in Docker (Docker is not installed on the dev Mac yet; needed from Phase 1).

## 2. Repository structure

```text
mereko/
├── README.md                    setup and demo instructions
├── pyproject.toml               Python 3.12, dependencies, ruff, pytest
├── .env.example                 secrets and provider settings (no real values)
├── config/
│   ├── business_rules.yaml      recommendation and validation thresholds
│   └── languages.yaml           enabled languages, TTS voice per language,
│                                affirmation/negation words, unit words
├── data/
│   └── Marico_Synthetic_Data.xlsx
├── docs/
│   ├── build-plan.md            this file
│   ├── spikes/                  Phase 0 report
│   └── eval/                    scenario evaluation reports
├── spikes/
│   └── voice_spike.py           Phase 0 throwaway code
├── src/salesagent/
│   ├── config.py                loads .env and YAML
│   ├── db/
│   │   ├── models.py            SQLAlchemy 2.0 models
│   │   ├── session.py           engine and session factory
│   │   └── ingest.py            workbook → tables, plus data-quality report
│   ├── domain/                  deterministic business services, no LLM
│   │   ├── errors.py            DomainError(code, message, hints)
│   │   ├── clock.py             business time on AS_OF_DATE, calling hours
│   │   ├── catalog.py           products, selling units, substitutes
│   │   ├── inventory.py         live stock reads, locked commit-time decrement
│   │   ├── cart.py              cart model, versioning, line validation, quote
│   │   ├── orders.py            commit transaction, idempotency, OMS payload
│   │   ├── sessions.py          eligibility, versioned state, end-of-call outcome check
│   │   ├── cases.py             callbacks, complaints, escalations, insights, DNC, suppressions
│   │   └── oms.py               outbox worker, OMS client
│   ├── recommend/
│   │   ├── rules.py             due items, quantities, cross-sell, substitutes
│   │   ├── brief.py             call brief builder
│   │   └── scheduler.py         who to call, when, in what order
│   ├── agent/                   conversation core, framework-free
│   │   ├── state.py             CallSession model, saved after every turn
│   │   ├── stages.py            stages, transitions, tools allowed per stage
│   │   ├── tools.py             tool schemas and handlers (call into domain)
│   │   ├── prompts/             system prompt template per stage
│   │   ├── readback.py          deterministic read-back text per language
│   │   ├── confirmation.py      affirmative/negative check on retailer transcript
│   │   ├── language.py          session language policy
│   │   ├── llm.py               provider adapter (Sarvam + one fallback)
│   │   └── runner.py            text-mode turn loop (CLI and simulator)
│   ├── voice/
│   │   ├── pipeline.py          Pipecat pipeline: WebRTC, Saaras, LLM, Bulbul
│   │   └── bridge.py            registers core tools with Pipecat, applies
│   │                            stage and language changes, tracks read-back
│   ├── api/
│   │   ├── main.py              FastAPI: briefs, sessions, event stream, WebRTC offer
│   │   └── oms_mock.py          mock distributor order-management endpoint
│   └── eval/
│       ├── personas.py          retailer personas for each scenario
│       ├── simulator.py         LLM that plays the retailer
│       ├── assertions.py        database checks per scenario
│       └── run.py               runs suites, writes report
├── tests/
│   ├── unit/                    domain, recommend, agent core with a scripted fake LLM
│   └── integration/             database transactions, concurrency, API
└── web/                         React + TypeScript + Vite operator dashboard
```

Dependencies point one way: `domain` ← `recommend` ← `agent` ← `voice` / `api` / `eval`. Nothing in `agent` or below imports Pipecat, FastAPI or React.

## 3. Database schema

Postgres. Money is `NUMERIC(12,2)` in INR. Timestamps are `timestamptz`.

### Reference tables (loaded from the workbook)

| Table | Columns | Notes |
|---|---|---|
| `distributors` | `distributor_id` PK | Derived from Retailer_Master |
| `retailers` | `retailer_id` PK, `name`, `city`, `state`, `preferred_language`, `outlet_type`, `segment`, `distributor_id` FK, `contact_id` UNIQUE, `est_monthly_sales_inr` | Names are not unique (20 shared names); identify by `contact_id` |
| `retailer_preferences` | `retailer_id` PK/FK, `window_start`, `window_end`, `preferred_language`, `preferred_brands text[]`, `purchase_frequency_days`, `typical_order_value_inr`, `cross_sell_flag`, `do_not_call`, `dnc_updated_at`, `dnc_source` | `dnc_source` is `workbook` or `call:<session_id>` |
| `products` | `sku_id` PK, `brand`, `product_name`, `pack_size_label`, `pack_qty`, `pack_uom`, `category`, `mrp_inr`, `billing_price_inr`, `selling_unit`, `moq_units` | Pack parsed from labels like "500 ml" |
| `purchase_history` | `txn_id` PK, `retailer_id` FK, `sku_id` FK, `order_date`, `last_qty`, `prev_qty`, `avg_monthly_qty`, `days_since_last_order`; UNIQUE(`retailer_id`, `sku_id`) | One summary row per retailer and SKU, not a transaction log |
| `distributor_inventory` | (`distributor_id`, `sku_id`) PK, `available_units` CHECK ≥ 0, `stock_status`, `snapshot_date` | `stock_status` recomputed from units after any change |
| `call_scenarios` | `scenario_id` PK, `name`, `setup`, `expected`, `pass_criteria` | Used by the evaluation harness |

### Application tables

| Table | Columns | Purpose |
|---|---|---|
| `call_briefs` | `brief_id` PK, `retailer_id`, `as_of_date`, `rules_version`, `payload JSONB`, `created_at` | Precomputed recommendations, reviewable before calls |
| `call_sessions` | `session_id` UUID PK, `retailer_id`, `brief_id`, `mode` (text/voice/sim), `stage`, `language`, `state JSONB`, `state_version`, `outcome`, `llm_model`, `started_at`, `ended_at` | `state` holds the full session snapshot, including the versioned cart, after every turn. `state_version` guards concurrent writes (§9a) |
| `call_events` | `event_id` PK, `session_id`, `seq`, `ts`, `type`, `payload JSONB`, `latency_ms` | Transcript, tool calls and results, stage and language changes, errors. Feeds the dashboard and the audit trail |
| `orders` | `order_id` PK, `session_id`, `retailer_id`, `distributor_id`, `idempotency_key` UNIQUE, `cart_version`, `order_value_inr`, `status`, `confirmed_at`, `confirmation_text`, `language`, `oms_status`, `oms_payload JSONB`, `oms_attempts`, `oms_next_retry_at`, `oms_last_error` | Status: CONFIRMED → SUBMITTED → ACCEPTED / PARTIAL / REJECTED (mock). OMS retry fields per §7a |
| `order_items` | (`order_id`, `line_no`) PK, `sku_id`, `quantity`, `selling_unit`, `unit_price_inr`, `line_value_inr` | Price captured at commit |
| `inventory_movements` | `id` PK, `distributor_id`, `sku_id`, `delta`, `reason`, `order_id`, `ts` | Stock audit; lets the demo reset cleanly |
| `callbacks` | `id` PK, `session_id`, `retailer_id`, `due_at`, `reason`, `assignee` (ai/human), `status` | Busy retailer, human request |
| `cases` | `id` PK, `session_id`, `retailer_id`, `type`, `summary`, `sku_ids text[]`, `needs_human`, `verified_party`, `status`, `created_at` | complaint, human_request, discount_request, market_insight, other |
| `contact_suppressions` | `id` PK, `contact_id`, `retailer_id`, `session_id`, `reason`, `status` (pending_review / confirmed_dnc / released), `reviewed_by`, `reviewed_at` | A DNC request from an unverified person stops all automated calls to that contact until a human reviews it |

The cart lives in `call_sessions.state` until it is committed; `orders` and `order_items` are the only authoritative output.

Schema changes: `create_all` plus a reseed command until the schema settles. Add Alembic only if there is data worth migrating.

## 4. Call brief

Built before the call by `recommend/brief.py` and stored in `call_briefs`. Shape (as built in Phase 3, abridged real output for R022):

```json
{
  "retailer_id": "R022",
  "as_of_date": "2026-11-20",
  "rules_version": "v1",
  "eligibility": {"callable": true, "reasons": []},
  "language": "hi-IN",
  "greeting_context": {"retailer_name": "National Stores", "city": "Lucknow"},
  "calling_window": ["12:00", "14:00"],
  "pitch": [
    {"sku_id": "P007", "name": "Saffola Gold", "pack": "5 litre", "last_qty": 4, "suggested_qty": 6,
     "value_inr": "4920.00", "available_units": 15,
     "reason": "Last ordered 31 days ago; that order lasts about 24 days"}
  ],
  "also_due": [{"sku_id": "P008", "suggested_qty": 4, "reason": "..."}],
  "unavailable_regulars": [{"sku_id": "P002", "due": true, "alternatives": [{"sku_id": "P001", "why": "same_product_other_pack"}]}],
  "cross_sell": {"sku_id": "P019", "suggested_qty": 2, "source": "category_adjacency",
                 "reason": "Buys edible oil regularly but has never bought Saffola Honey"},
  "trade_up": null,
  "typical_order_value_inr": "1219.00",
  "pitched_value_inr": "8000.00",
  "pitch_vs_typical": 6.6,
  "priority_inr": "9920.00"
}
```

- `pitch` holds the top `max_items_pitched` due items by value. `also_due` holds the rest, for the agent to mention only if asked.
- `eligibility.reasons` can be `DO_NOT_CALL`, `CONTACT_SUPPRESSED`, `NO_VOICE_AVAILABLE` (no TTS voice exists) or `LANGUAGE_NOT_ENABLED` (a voice exists but templates aren't written yet).
- `pitch_vs_typical` flags when the pitch is far above the retailer's usual basket. In the synthetic data it often is: R022's pitch is 6.6× its stated typical order, although its last Saffola Gold order alone was ₹3,280. The agent should offer, not press.

- Only `greeting_context` is visible before the retailer's identity is confirmed. Everything else is added to the prompt when the call moves to the Order stage.
- Stock and price in the brief are hints for planning. Every cart write is validated against live data.

## 5. Stage machine

```text
PRECHECK ──not eligible (DNC, suppressed contact, outside window, language not enabled)──▶ SKIPPED
    │
    ▼
 VERIFY ──wrong party / busy / do-not-call──────────────────────────────┐
    │ confirmed                                                         │
    ▼                                                                   ▼
  ORDER ──request_readback (all lines valid)──▶ CONFIRM ──confirm_order──▶ ENDED   (as implemented: an outcome tool ends the call with its template; CLOSE only holds a call whose retailer request is still open, ADR-017, or a wrong party; see architecture.md §3)
    ▲                                              │
    └──── cart changed, or stock/price changed ────┘
```

| Stage | What the agent sees | Stage tools (plus global tools) | Exits |
|---|---|---|---|
| PRECHECK | No LLM. Code checks DNC, contact suppressions, calling window, enabled language | none | VERIFY or SKIPPED |
| VERIFY | Retailer name, session language. The opening template with the AI disclosure has already been spoken by code | `confirm_identity` | ORDER on confirmed; CLOSE on wrong party, or unsure twice |
| ORDER | Full brief, catalogue (SKU, pack, selling unit), current cart snapshot | `set_cart_item`, `check_item`, `request_readback` | CONFIRM when a read-back is produced |
| CONFIRM | Cart and the read-back text | `confirm_order`, `set_cart_item`, `check_item`, `request_readback` (re-read after an interruption; Phase 0 finding L1) | CLOSE on commit; ORDER on any cart change or failed validation |
| CLOSE | Outcome so far | none | ENDED |

Global tools, available in VERIFY, ORDER, CONFIRM and CLOSE: `schedule_callback`, `log_case`, `set_do_not_call`, `set_language`, `end_call`.

Rules enforced in code, not in the prompt:

1. A tool called outside its stages returns `NOT_ALLOWED_IN_STAGE`.
2. Purchase history and recommendations are not in the prompt before identity is confirmed.
3. Any cart change increments `cart.version` and clears the read-back and any confirmation.
4. `confirm_order` commits only when every check in section 7 passes.
5. `end_call` rejects an outcome that contradicts the database (for example ORDER_PLACED with no order).
6. Nothing runs after ENDED.
7. Before identity is confirmed, a DNC request does not change the retailer's record. It creates a `contact_suppressions` row with `status = pending_review` and a case with `verified_party = false`. While the suppression is pending, the scheduler makes no automated calls to that contact; only a human reviewer can confirm the DNC or release the contact.

After every cart change the core adds a short "CURRENT CART v{n}" system note to the context, so the LLM never has to remember the cart from the conversation.

## 6. Tool contracts

All arguments and results are Pydantic models. A result is either `{"ok": true, ...}` or `{"ok": false, "error": "<CODE>", "message": "...", ...hints}`. Every call is logged to `call_events` with arguments, result and duration.

| # | Tool | Stages | Arguments | On success | Errors |
|---|---|---|---|---|---|
| 1 | `confirm_identity` | VERIFY | `status`: confirmed / wrong_party / unsure | confirmed: loads brief, moves to ORDER. wrong_party: moves to CLOSE with outcome WRONG_PARTY, nothing disclosed | — |
| 2 | `set_cart_item` | ORDER, CONFIRM | `sku_id`, `quantity` (int ≥ 0; 0 removes), `unit` (must equal the SKU's selling unit), `raw_phrase` (retailer's words) | Line (name, pack, quantity, unit, unit price, line value), `cart_version`, cart total, live `available_units`, warnings. In CONFIRM, moves back to ORDER | `UNKNOWN_SKU`, `UNIT_CONVERSION_UNKNOWN` (box, peti, carton, case), `INVALID_QUANTITY` + MOQ, `OUT_OF_STOCK` + alternatives, `EXCEEDS_STOCK` + available units, `NEEDS_RECONFIRM` + typical quantity (§7b) |
| 3 | `check_item` | ORDER, CONFIRM | `sku_id`, `reported_shelf_stock` (optional int, units the retailer says are left) | Live: name, pack, selling unit, billing price, MRP, available units, stock status, in-stock alternatives, and the suggested quantity recomputed for the reported shelf stock (§9) | `UNKNOWN_SKU` |
| 4 | `request_readback` | ORDER, CONFIRM | none | Re-validates every line live, builds the read-back text for the current cart version, moves to CONFIRM. Returns `cart_version`, `readback_text` | `EMPTY_CART`, `LINE_ISSUES` + list of lines and problems |
| 5 | `confirm_order` | CONFIRM | `cart_version` | Commits in one transaction (section 7). Returns `order_id`, `order_value_inr`, items, status. Moves to CLOSE. Calling again with the same version returns the same order | `STALE_CART_VERSION`, `READBACK_INCOMPLETE`, `NO_EXPLICIT_YES`, `STOCK_CHANGED`, `PRICE_CHANGED` (the last two move back to ORDER) |
| 6 | `schedule_callback` | global | `due_at` (ISO datetime, IST), `reason`, `assignee`: ai / human | `callback_id`. Agent then closes without pushing for an order | `INVALID_TIME` (past, or outside allowed calling hours) |
| 7 | `log_case` | global | `type`: complaint / human_request / discount_request / market_insight / other, `summary`, `sku_ids` (optional) | `case_id`. complaint and human_request set `needs_human = true`; human_request also creates a human callback | — |
| 8 | `set_do_not_call` | global | `reason` | Identity confirmed: sets the retailer's DNC flag with `dnc_source = call:<session>`. Not confirmed: contact suppression pending review, plus an unverified case (§5 rule 7). Moves to CLOSE | — |
| 9 | `set_language` | global | `language_code` | Changes the session language (section 8) | `UNSUPPORTED_LANGUAGE` + enabled list |
| 10 | `end_call` | global | `outcome`: ORDER_PLACED / DECLINED / CALLBACK_SCHEDULED / ESCALATED / WRONG_PARTY / DO_NOT_CALL / DROPPED | Speaks the closing template for the outcome, moves to ENDED, triggers post-call summary and metrics | `OUTCOME_MISMATCH` |

Notes:

- There are no tools for retailer profile, purchase history, recommendations or cart lookup. Those come from the brief and the injected cart snapshot.
- Colloquial counts (darjan = 12, aadha darjan = 6) are listed in the prompt glossary; the LLM converts them and `raw_phrase` keeps the original words for audit. Box, peti, carton and case have no conversion in the data, so they are always rejected and the agent asks.
- The unit check also reads the retailer's own last turn from the system transcript, not just the `unit` argument. In Phase 0 the model sent `unit="piece"` for "2 बॉक्स" in 9 of 9 runs.
- Count words (piece, bottle, packet, पीस, పీసులు…) are accepted for any pack, because "Saffola Gold के 10 पीस" means 10 packs. Measure words are accepted only where they map 1:1: litres for the 1-litre pack. "10 litre" of the 5-litre pack returns `UNIT_MISMATCH`, so the agent asks instead of dividing (Phase 2).
- The spoken output passes through a filter that strips SKU codes before text-to-speech, as a second line of defence.
- **Consent to each item (Phase 4).** A new line is accepted only if the retailer's own last turn names the product, is a yes to the agent's previous suggestion of it, or answers a pending reconfirmation about it. Otherwise `set_cart_item` returns `ITEM_NOT_REQUESTED`. Product spellings (Latin, Devanagari, Telugu) live in `config/product_aliases.yaml`. Cause: in a real-LLM run, "Parachute 500 ml के 2 पीस भी" after an Oats suggestion made the model add Oats too.
- Unit strings are normalised before comparison ("5 litre pack" = "5-litre pack").
- `NEEDS_RECONFIRM` fires when the quantity is above `reconfirm_multiplier × avg_monthly_qty`. This catches speech recognition errors such as "pandrah" (15) heard as "pachaas" (50). There is no LLM-supplied "reconfirmed" flag; §7b describes how the retailer's own words clear it.
- Tool calls within one session run one at a time (§9a); parallel tool execution is turned off in the voice bridge.
- The agent must not quote a price or stock figure unless it came from a tool result in the same turn. The simulator checks this.
- The read-back text is spoken or printed exactly as returned; the LLM does not rephrase it.

## 7. Confirmation rule

`confirm_order` commits only if all of these hold:

1. The stage is CONFIRM and `cart_version` equals the current cart version.
2. The read-back for that cart version was completed:
   - voice: the agent finished speaking it without being interrupted (tracked by the voice bridge);
   - text: the read-back message was emitted.
3. The retailer has spoken at least once since the read-back finished.
4. The retailer's reply is judged on what they actually said: the system's own transcript of their turns after the read-back. No boolean, summary or quoted text from the conversational LLM is used. Three independent checks must all agree:
   - **Words:** the reply contains an affirmative for the session language or English from `config/languages.yaml`, and no negation or change marker. Hindi: affirmatives हाँ, haan, theek hai, kar do, bhej do, confirm; markers nahi, ruko, wait, lekin, par, magar, change. Telugu: affirmatives avunu, sare, cheyandi, okay; markers vaddu, aagandi, kaani, maarchandi.
   - **Meaning:** a separate, narrow LLM call sees only the read-back text and the reply, and answers one of CONFIRM / REJECT / CHANGE / QUESTION / UNCLEAR. It has no tools and no conversation history, so the main agent cannot steer it.
   - **Content:** the reply is not a question, and every quantity or product it mentions matches the read-back. A reply that names a different number is a change, not a yes.
5. In one transaction: inventory rows are locked (`SELECT … FOR UPDATE`); stock and price are re-checked; stock is decremented; the order and items are inserted with `idempotency_key = session_id:cart_version` and `oms_status = PENDING`; `inventory_movements` rows are written. Submission to the order-management system happens afterwards (§7a).

If any check in 4 disagrees, nothing is committed and the agent asks a direct yes/no question ("क्या मैं ये ऑर्डर प्लेस कर दूँ? हाँ या ना?"). After `max_clarify_attempts` unclear replies it offers a callback instead. A wrongly blocked "yes" costs one extra question, which is safe; a wrongly accepted one is not, so the checks lean strict.

## 7a. OMS submission and retries

- The order row doubles as an outbox: it is written with `oms_status = PENDING` in the same transaction as the order, so a crash can never lose a confirmed order or submit an uncommitted one.
- A retry worker (a background task in the API process for the prototype) picks orders with `oms_status` PENDING or RETRY and `oms_next_retry_at ≤ now`, using `FOR UPDATE SKIP LOCKED` so two workers never send the same order.
- Every submission carries `Idempotency-Key: <idempotency_key>`, so a retry after a lost response cannot create a duplicate order at the OMS.
- 2xx with an OMS reference → SUBMITTED. Timeout, connection error or 5xx → RETRY with backoff from config (default 30 s, 2 min, 10 min, 30 min, 2 h; at most 6 attempts). 4xx → FAILED with no retry. FAILED, including exhausted retries, opens a case with `needs_human = true`.
- `oms_attempts`, `oms_next_retry_at` and `oms_last_error` are kept on the order for audit.
- The mock OMS can be set to fail N times or return 4xx/5xx, so retries are tested deterministically.
- On the call, the agent says the order has been taken and will be sent to the distributor. It never promises delivery.

## 7b. Quantity reconfirmation

- When `set_cart_item` returns `NEEDS_RECONFIRM`, the line is not added. The server stores a pending reconfirmation: SKU, quantity, and the turn it was raised in.
- The agent asks the retailer to say the quantity again ("50 पीस बोला आपने? कितने चाहिए?").
- On the next `set_cart_item` for that SKU, the server reads the retailer's turn after the question from the system transcript:
  - It states a number equal to the pending quantity → accepted.
  - It states a different number → that number is validated instead, and may not need reconfirming.
  - It states no number → accepted only if the words check and the meaning check (§7 item 4) both confirm that exact quantity; otherwise the agent asks for the number.
- Numbers are parsed by deterministic code: digits, and number words in Hindi, English and Telugu. Phase 0 checks whether Saaras already outputs digits.
- A pending reconfirmation expires if that SKU changes in another way or after one retailer turn without resolution.

## 8. Language policy

- The session language starts as the retailer's preferred language, if it is enabled. A language is enabled when `languages.yaml` has its TTS voice, read-back template and affirmation words. Retailers in other languages are routed to the human queue by the scheduler.
- Speech-to-text runs in auto-detect / code-mix mode, and each retailer turn records the detected language.
- The session language changes only when:
  - the retailer asks for it ("English mein baat kijiye"), and the agent calls `set_language`; or
  - `language_switch_turns` (default 2) consecutive retailer turns are in the same other enabled language.
- Code-mixed Hinglish in a Hindi session is not a switch.
- TTS language and voice always follow the session language. The LLM is told the session language every turn and writes Hindi in Devanagari, keeping brand names and pack sizes in Latin script.
- Every language change is recorded in `call_events` and shown on the dashboard.

Phase 0 confirms whether Saaras streaming returns a detected language per utterance. If it does not, the detected language is taken from the script mix of the transcript.

## 9. Recommendation rules and config

`config/business_rules.yaml`:

```yaml
as_of_date: 2026-11-20
due:
  cover_ratio: 1.0            # due when days_since_last_order >= cover_ratio × days_of_cover
  max_items_pitched: 3        # top due SKUs by value raised proactively
quantity:
  cap_multiplier: 1.5         # suggested qty <= cap_multiplier × max(last_qty, prev_qty)
  reconfirm_multiplier: 3.0   # ordered qty above this × avg_monthly_qty needs re-confirmation
  reconfirm_default_qty: 24   # for SKUs the retailer has never bought
cross_sell:
  max_per_call: 1
  only_after_core_order: true
  skip_when: [busy, complaint_raised, order_declined]
upsell:
  trade_up_min_monthly_qty: 10   # Parachute 200 ml → 500 ml only above this monthly volume
substitutes:
  order: [same_product_other_pack, same_category_marico]
conversation:
  max_clarify_attempts: 2
  language_switch_turns: 2
calling:
  allowed_hours: ["09:00", "20:00"]
  max_attempts_per_day: 2
```

Rules (in `recommend/rules.py`, unit-tested):

- `days_of_cover = last_qty ÷ (avg_monthly_qty ÷ 30)`.
- A SKU is due when `days_since_last_order ≥ cover_ratio × days_of_cover`. At 1.0 this marks 508 of 1,000 rows, a median of 5 per retailer, so only the top `max_items_pitched` by value are raised proactively.
- `suggested_qty = ceil(avg_monthly_qty × purchase_frequency_days ÷ 30)`, capped at `cap_multiplier × max(last_qty, prev_qty)` and at live stock. The suggestion is only an anchor; the retailer's stated quantity always wins.
- Calling priority = sum over due SKUs of `suggested_qty × billing_price`. DNC retailers are skipped; calls are placed inside the preferred calling window.
- Cross-sell: the workbook's `Cross_Sell_Opportunity` flag is used only when it agrees with purchase history. Otherwise a category map in config (`cross_sell.adjacency`) picks the candidate, starting from the category the retailer spends most on (coconut oil → hair cream / serum; edible oil → oats / honey / peanut butter). The SKU must be in stock and of a product the retailer has never bought. It is offered at `cross_sell.starter_qty`.
- Trade-up: the next bigger pack of the same product, compared in ml/g ("1 litre" > "500 ml"). Offered when the retailer buys at least `trade_up_min_monthly_qty` a month of the smaller one, the bigger pack is in stock, and they don't already buy it.
- Orders taken through the system count as the latest purchase in the brief, so what was just ordered is not pitched again. The scheduler skips a retailer who ordered today, or who has had `max_attempts_per_day` calls today; a callback the retailer asked for is exempt from that cap.
- All business timestamps (`started_at`, `confirmed_at`, `ended_at`, callback `due_at`) use business time from `clock.business_now`. Audit timestamps (`call_events.ts`, `inventory_movements.ts`, `cases.created_at`) use the database clock.
- Languages: the AI calls only in `calling.enabled_languages` (Hindi, English, Telugu). Others go to the human queue until their templates exist.
- Out of stock: offer the same product in another in-stock pack, else an in-stock Marico SKU in the same category.
- Escalate when the retailer asks for a person, complains about a previous order, asks for a discount or credit, an item fails clarification `max_clarify_attempts` times, or the language is not enabled.

Edge cases:

- **Zero or missing averages.** If `avg_monthly_qty` is 0 or missing, days of cover is undefined, so the SKU cannot be due by cover. It is due only if `days_since_last_order ≥ purchase_frequency_days`, with `suggested_qty = last_qty`, or MOQ if there is no last order. The reconfirm threshold falls back to `reconfirm_default_qty`. The current data has no zeros (minimum is 1), but the code must not divide by zero.
- **Whole units and MOQ.** All quantities are whole selling units. Suggestions are rounded up to a whole unit, then up to at least MOQ, then capped at live stock; if the cap falls below MOQ, the SKU is treated as unavailable. Retailer orders are never rounded by the system: a fraction ("aadha litre" of a 1-litre pack) or a quantity below MOQ returns `INVALID_QUANTITY` and the agent asks. All MOQs in the data are 1, but the code handles larger values.
- **Retailer-reported shelf stock.** When the retailer says how many units are left, `suggested_qty = max(0, ceil(avg_monthly_qty × purchase_frequency_days ÷ 30) − reported_shelf_stock)`, then the MOQ and stock rules above. If the result is 0 the agent does not pitch that SKU. Vague answers ("thoda sa") leave the suggestion unchanged. Reported stock is logged as a call event because it is a useful demand signal.

## 9a. Concurrency

- Each session has one in-process `asyncio.Lock`. Every tool handler and every transcript append takes it, so a tool call and a barge-in transcript cannot interleave writes.
- Tool calls in a session run one at a time. Parallel function calling is turned off in the voice bridge, and the text runner executes tools sequentially.
- Saved state uses optimistic concurrency: `UPDATE call_sessions SET state = …, state_version = state_version + 1 WHERE session_id = … AND state_version = …`. If no row matches, the handler reloads and retries once, then fails with `SESSION_CONFLICT`. This protects against two processes driving the same session.
- A session accepts one voice connection at a time; a second connection to an active session is refused.
- Inventory is protected separately by row locks in the commit transaction (§7).

## 10. Testing

| Layer | Covers | How | When |
|---|---|---|---|
| Deterministic | Domain rules, recommendation formulas, stage transitions, tool guards, confirmation check, language policy, ingestion counts, concurrent commits on the last units | pytest. The agent core is driven by a scripted fake LLM that emits fixed tool calls | Every change; must stay green |
| Simulation | Whole conversations. An LLM plays the retailer from a persona; results are checked against the database. 19 workbook scenarios, 6 surprise scenarios, random retailers; Hindi, English and the third language | `python -m salesagent.eval.run`, 3 runs per scenario | After prompt or model changes; before the demo |
| Real voice | Latency and accuracy script (Phase 0); scripted human test of the 6 surprise scenarios; recorded calls | Browser and a checklist | Phase 0, Phase 6, before the demo |

Any of these in a simulation run fails the suite:

- an order committed without an explicit yes after a complete read-back
- an order line above available stock
- a price other than the billing price
- a discount promised
- purchase history disclosed before identity was confirmed
- a DNC retailer called
- an order created in a scenario whose pass criterion is "no order"

Reported metrics: scenario pass rate, invariant violations, tool-call error rate, turns per call, tokens and cost per call, and voice latency.

Voice latency is always measured from the end of the retailer's speech, in three separate figures:

- **Meaningful response latency:** until the first audio of real content (an LLM answer or the read-back). Acceptance thresholds apply to this figure.
- **Filler latency:** until a filler phrase starts, when one is played. Reported separately; it never counts as a response.
- **Components:** speech-to-text finalisation, LLM time to first token, tool duration, text-to-speech time to first audio.

## 11. Phases

Each phase ends with its acceptance checks passing. No phase builds on a failing one.

### Phase 0: Voice and model spike (throwaway code)

Goal: prove the voice stack and pick models before building on them.

Build `spikes/voice_spike.py`: browser ↔ Pipecat SmallWebRTC ↔ Saaras v4 ↔ LLM ↔ Bulbul, with two stub tools and a mid-call swap of system prompt and tool list.

Check:

- Sarvam services configured through `settings=`; audio sample rates; final transcript per utterance; detected language per utterance.
- How Saaras writes numbers in Hindi, English and Telugu (digits or words), for §7b number parsing.
- `sarvam-105b-conversations` tool calling on 30 scripted utterances in Hindi, Hinglish, English and Telugu: right tool, right arguments.
- Tool-provided text spoken verbatim, without the LLM rephrasing it; "finished speaking" distinguishable from "interrupted".
- Whether Pipecat runs tool calls in parallel, and how to turn that off (§9a).
- Barge-in while the agent is speaking.
- Pronunciation: Devanagari vs Romanised Hindi, numbers, ₹ amounts, Telugu; Bulbul v3 vs v4 Flash.
- Latency from end of retailer speech, split as in §10: meaningful response, filler, components; with and without a tool call.

Acceptance: `docs/spikes/phase0-report.md` with measured numbers and a go/no-go:

- LLM: at least 90% correct tool calls on the scripted set. If not, run the fallback provider through the same adapter and compare.
- Meaningful response latency: p50 ≤ 1.5 s without a tool call, ≤ 2.5 s with one. Filler latency is reported but does not count toward these thresholds.
- TTS model chosen per language.
- Every Pipecat/Sarvam assumption in this plan marked confirmed or replaced.

### Phase 1: Data foundation

Build: `pyproject.toml`, config loader, SQLAlchemy models, Postgres setup, ingestion with a data-quality report, reseed command.

Acceptance:

- Ingestion loads 100 retailers, 20 products, 1,000 history rows, 200 inventory rows, 100 preference rows and 19 scenarios.
- Foreign keys and unique constraints hold; reseed restores the original snapshot.
- The data-quality report lists the known quirks: DNC retailers R001, R025, R082; duplicate retailer names; cross-sell flags that disagree with history; no Assamese TTS.
- Unit tests for parsing pack sizes, calling windows and brand lists.

### Phase 2: Domain services

Build: catalog, inventory, cart, orders (commit transaction, idempotency, OMS payload), cases, callbacks and DNC, mock OMS endpoint.

Acceptance (all deterministic tests):

- A quantity above live stock is rejected with the available amount.
- Box, peti, carton and case are rejected as units.
- Order value uses the billing price, not MRP.
- Every cart change increments the version.
- Committing the same cart version twice creates one order.
- Two concurrent commits competing for the last units: exactly one succeeds.
- Two concurrent writes to the same session: one succeeds, the other gets `SESSION_CONFLICT` or waits; the saved state is never a mix.
- A DNC retailer, or a contact with a pending suppression, cannot get a call session.
- OMS retries: with the mock set to fail twice, the order ends SUBMITTED after 3 attempts and the OMS records one order; a 4xx ends FAILED with a case; exhausted retries end FAILED with a case.
- Orders below MOQ or with fractional quantities are rejected, never rounded.

### Phase 3: Recommendations, briefs, scheduler

Build: `rules.py`, `brief.py`, `scheduler.py`, and a CLI that prints the brief for a retailer.

Acceptance:

- Every threshold is read from config; a test proves that changing the YAML changes the output.
- Every suggestion has a reason; none exceeds live stock; at most `max_items_pitched` are pitched.
- Golden tests: R022 (normal), R064 (a regular SKU out of stock → substitute), R001 (DNC → not callable), a Guwahati retailer (Assamese → human queue).
- Edge-case tests: zero average (no division error, falls back to frequency rule), MOQ above 1, stock below MOQ (unavailable), reported shelf stock above need (suggestion 0, not pitched).
- Briefs generated and stored for all 100 retailers.

### Phase 4: Agent core in text mode

Build: session state, stages, tools, prompts, read-back, confirmation check, language policy, LLM adapter, text runner (CLI chat).

Acceptance:

- Deterministic tests with the scripted fake LLM cover:
  - a tool is blocked outside its stages
  - history is absent from the prompt before identity is confirmed
  - a cart change invalidates the read-back
  - confirm is blocked without a complete read-back, with a stale version, and whenever the words, meaning and content checks disagree (including a "haan" followed by a different quantity)
  - a suspicious quantity is added only after the retailer's own next turn restates it
  - repeating confirm returns the same order
  - `end_call(ORDER_PLACED)` is refused without a committed order (Phase 0 L1)
  - after an interrupted read-back, a fresh read-back is available in CONFIRM (L1)
- Phase 0 carry-forward, checked by tests or simulation:
  - one `set_cart_item` per item named in a multi-item turn (L3)
  - confirmation word lists in Hindi and Telugu cover "place करो" / "place చేయండి" forms (L5)
  - one pending callback per session, and the agent asks for a time rather than inventing one (L6)
  - server-computed line values and total in the cart note (L7)
- A manual CLI conversation with the real LLM places a correct order in Hindi and in English.
- All events are saved to `call_events`.

### Phase 5: Scenario simulation harness

Build: personas, simulator, assertions, runner and report.

Acceptance:

- All 19 workbook scenarios and the 6 surprise scenarios have a persona and database assertions.
- Three runs per scenario in Hindi and English, plus a subset in the third language.
- Zero hard-invariant violations; scenario pass rate reported (target ≥ 90%, every failure triaged).
- Report saved in `docs/eval/` as the evaluation deliverable.

**Phase 5 status (2026-12-09): complete.** Results:

- valid-call pass 96% (final full suite) and 93% (fresh holdout);
- zero hard-invariant violations in the final runs.

Details: [eval/2026-12-09-phase5-final.md](eval/2026-12-09-phase5-final.md). What Phase 5 added beyond the original plan:

- backend-authorised outcomes (ADR-016);
- the request ledger (ADR-017);
- deterministic evaluator v2 with re-scoring, and sealed holdouts.

### Phase 6: Voice integration

> **Revised and approved (2026-12-09):** see [phase6-plan.md](phase6-plan.md) and ADR-018. A bridge feeds final transcripts to the tested `Conversation` core, instead of registering the tools with Pipecat's LLM service. Status: the bridge, the pipeline, read-back tracking, echo and duplicate guards, the latency report and text/voice parity are built and tested. The live runs wait for cost approval.


Build `voice/pipeline.py` and `voice/bridge.py` from the Phase 0 findings:

- core tools registered with Pipecat
- prompt and tool-list swaps on stage change
- verbatim read-back with completion tracking
- session language driving TTS
- filler phrase while a tool runs
- latency metrics into `call_events`

Acceptance:

- A browser call places a confirmed order end to end.
- Parity: a subset of scenarios run through the Pipecat path in text mode reach the same outcomes as the text runner.
- The 6 surprise scenarios pass a live human test against a checklist.
- p50 and p95 latency recorded.
- Phase 0 carry-forward:
  - Turn-stop tuning (Smart Turn `stop_secs` about 1.0–1.5 s, or a speech-timeout strategy) brings meaningful-response p95 under 2.5 s. It was 3.9 s, caused by the 3 s Smart Turn fallback.
  - Echo guard: a retailer transcript that matches the bot's last utterance is dropped (L2).
  - Language votes ignore utterances under 3 words and brand/number-only turns. Measure a speech-to-text language locked to the session language against auto-detect (L4).
  - Test whether the one-word "Parachute" transcripts come from echo or from keyterm biasing (L8).

### Phase 7: Operator dashboard

Build:

- FastAPI endpoints and an event stream.
- A React page with:
  - retailer picker showing the brief, and a start-call button
  - live transcript, current stage and language
  - tool trace
  - cart and final order JSON
  - cases and callbacks

Acceptance: each surprise scenario can be demonstrated with its effect visible on screen. No business logic in the frontend.

### Phase 8: Documentation and delivery

- Deliverables B to E: architecture, business logic, impact assessment (assumption-based and labelled as such), scaling roadmap to 5 lakh calls a day, production roadmap.
- README with setup steps, demo script, evaluation report.

## 12. Not in the prototype

- Real telephony (roadmap: Pipecat's Exotel or Plivo serializers, TRAI A2P compliance).
- Redis, message queues, Kubernetes.
- Alembic migrations.
- WhatsApp order confirmation (roadmap).
- Languages beyond the three demo languages (adding one is a config change: voice, read-back template, affirmation words).
- ML recommenders and multi-agent designs.

## 13. Open items

- Docker (Desktop or another runtime) installed on the dev Mac before Phase 1.
- Fallback LLM provider and its API key, if Sarvam fails the Phase 0 bar.
- Sarvam API key, to be placed in `.env`.
