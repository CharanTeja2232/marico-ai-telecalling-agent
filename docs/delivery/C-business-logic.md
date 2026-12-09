# Deliverable C: Business logic

The brief asks how the agent decides five things:

1. when to call a retailer;
2. what to recommend;
3. how much to recommend;
4. when to cross-sell;
5. when to escalate to a person.

In this prototype these decisions are **deterministic rules in code**, not LLM judgement. The LLM converses, but it only offers what the backend computed, and the backend validates everything it records.

- Thresholds live in `config/business_rules.yaml`.
- The rules live in `src/salesagent/recommend/` (`rules.py`, `brief.py`, `scheduler.py`) and in the tool layer (`src/salesagent/agent/tools.py`).
- Status: **implemented and tested**. Unit tests cover the rules (`tests/unit/test_recommend_rules.py`). Database tests cover briefs and scheduling (`tests/integration/test_briefs_db.py`). 165 simulated calls exercised the whole path (`docs/eval/2026-12-09-phase5-final.md`).

The data's reference date is `as_of_date: 2026-11-20` (ADR-008). Every "days since", "today" and "tomorrow" is computed from it, never from the real date.

## 1. When to call a retailer

`scheduler.plan_day()` builds the day's plan from each retailer's precomputed call brief (ADR-005). In the order applied:

| Rule | Effect | Why |
|---|---|---|
| Do-not-call flag, or a contact suppression pending review | **Not called** | Legal and relationship hard stop. An unverified "don't call me" request suppresses the number until a person reviews it (ADR-009) |
| An AI callback booked for today | Called **at the agreed time** | The retailer asked for it; that beats every other priority |
| A human callback booked for today | Goes to the **human queue** | Someone promised a person |
| Preferred language not enabled for the AI (no reviewed templates, or no TTS voice) | **Human queue** | A person can still call. Enabling a language is a config change (§8 of the build plan) |
| Already ordered today | Skipped | Don't call someone who has just ordered |
| `max_attempts_per_day: 2` reached | Skipped | Avoid pestering |
| Nothing due (empty pitch) | Skipped | No reason to call |
| Otherwise | Called in the retailer's **preferred calling window** (`Retailer_Preferences`) | Highest chance of reaching them |

- **Order of calls:** within the day, by window start, then by the **value due** (`priority_inr`: the sum of the suggested order values), highest first.
- **Today's plan on the workbook data** (`/api/plan` on the dashboard):
  - 38 AI calls carrying ₹1,87,588 of due value;
  - 59 in the human queue: 54 languages not enabled, 5 with no TTS voice;
  - 3 skipped for do-not-call.
- **Calling hours:** `allowed_hours: 09:00–20:00` constrains callbacks. A callback requested outside the hours moves to the next slot.

## 2. What products to recommend

`brief.build_brief()` builds the pitch from purchase history, per SKU.

- **Due test** (`rules.due_reason`):
  - *Days of cover* = last order quantity ÷ daily average (average monthly quantity ÷ 30).
  - A SKU is **due** when `days_since_last_order ≥ cover_ratio × days_of_cover`, with `cover_ratio: 1.0`. In words: the last order should have run out by now.
  - Without a monthly average, it falls back to the retailer's usual ordering rhythm (`purchase_frequency_days`).
- **Live stock first:**
  - A due SKU whose distributor stock (mapped through `Retailer_Master`) is below the MOQ goes into `unavailable_regulars`, not the pitch.
  - Its substitutes follow `substitutes.order`: the same product in another pack, then the same category from Marico.
  - The agent says the item is unavailable and offers the substitute, rather than pitching something that can't be delivered.
- **Ranking:** due SKUs are sorted by value, and the top `max_items_pitched: 3` are pitched. The rest are kept as `also_due`, for if the retailer asks.
- **What the agent says** comes from the brief, with its reason in plain words. For example: "last ordered 31 days ago; that order lasts about 24 days".
- **Limits on proactive selling (D3):**
  - At most `max_proactive_pitches: 2` products the retailer didn't ask for, in one call.
  - A product the retailer turned down is never offered again in that call.
  - After a general "nothing else" or "that's all", the agent stops pitching.
  - A deterministic guard removes any over-cap or repeated offer from the LLM's text before it is spoken (`Conversation._guard_offers`). It tracks offers across sentences (A10).

## 3. How much to recommend

`rules.suggest_quantity()`:

1. **Need** = average monthly quantity × `purchase_frequency_days` ÷ 30. That is enough to last until the retailer's next usual order.
2. **Cap:** never more than `cap_multiplier: 1.5` × the larger of the last two orders, so a suggestion never balloons above what they normally buy.
3. **Shelf stock:** if the retailer says how many are still on the shelf, that is subtracted.
4. **At least the MOQ; at most the live distributor stock.** When stock caps the suggestion, the agent says so.

**When the retailer, not the agent, names a quantity,** these checks run:

- **Live stock** (`Available_Stock_Units`): never more than is available. This is a hard rule in the brief.
- **Units** (`check_unit`): units without a conversion, such as "10 boxes" of a piece-sold SKU, are refused with a question, never guessed (surprise scenario 5).
- **Evidence:** the pack size and the quantity must have been said by the retailer, or confirmed in answer to the agent's own question. This is checked against the retailer's own words, not the LLM's arguments (`_require_pack_stated`, `_require_quantity_stated`).
- **Reconfirmation:** an unusually large quantity must be said again before it is accepted. That means above `reconfirm_multiplier: 3.0` × the average monthly quantity, or above `reconfirm_default_qty: 24` for a SKU never bought.

Prices are never the LLM's. Every price, line value and total comes from `Distributor_Billing_Price_INR` through the tools. At commit, the price is re-checked against the price the retailer heard in the read-back.

## 4. When to cross-sell (and upsell)

| | Rule (config `cross_sell`, `upsell`) |
|---|---|
| **Cross-sell: what** | One product the retailer has **never bought**. The workbook's cross-sell flag is used only when history agrees with it. Otherwise the category adjacency in config picks, starting from the category the retailer spends most on (for example, edible-oil buyers → Saffola Oats, Honey, Peanut Butter) |
| **Cross-sell: when** | `max_per_call: 1`, and `only_after_core_order: true`: never before the retailer's own order is captured. Never when the retailer is busy, has complained or has declined (`skip_when`). It must be in stock |
| **Cross-sell: how much** | `starter_qty: 2` (or the MOQ): a trial quantity |
| **Upsell (trade-up)** | A bigger pack of a product bought in volume (average monthly quantity ≥ `trade_up_min_monthly_qty: 10`), if it is in stock and not already bought. For example, Livon Serum 50 ml → 100 ml for R064 |

Both count towards the cap of two proactive pitches per call.

## 5. When to escalate to a person

| Trigger | What happens | Where |
|---|---|---|
| The retailer asks for a person (a person word and a contact word, in Hindi, English or Telugu) | The request goes into the **request ledger**. `log_case(human_request)` books a **human callback**, and the backend says when the sales representative will call. The outcome is ESCALATED | `agent/requests.py`, ADR-017 |
| A complaint (a defect word with an earlier-delivery word, or "only N came") | A complaint case with `needs_human`. The backend acknowledges it from a template, and the order can continue | `domain/cases.py`, ADR-016/017 |
| Three unclear answers to the same read-back | The agent stops asking. **No order is placed**; a person calls to confirm (F8) | `tools._hand_over_unconfirmed` |
| An unverified do-not-call request (identity not confirmed) | The contact is suppressed pending human review, and a case is opened | ADR-009 |
| The call would end with a complaint or person request unhandled | The call can't end that way: every closing path is blocked. On a second attempt the backend logs the request itself. A dropped line logs it too (`hang_up`) | ADR-017 |
| The order is accepted, but the OMS keeps failing after the configured retries | A case for a person (`needs_human`) | `domain/oms.py`, ADR-010 |
| Language not enabled | Human queue, before any call | `scheduler.py` |
| Wrong person on the line (twice unsure) | Close politely, disclose nothing, no order | Stage machine, H6 |

## 6. Rules that are never traded away (build plan §5–§9a)

1. **Identity before disclosure.** Nothing about the account (history, prices, orders) is said until the shop is confirmed (H5).
2. **Live inventory and authoritative prices** are re-checked in the commit transaction (H2, H3).
3. **A verbatim read-back, then an explicit, unconditional yes.**
   - The read-back is a backend template.
   - The yes is checked three ways: the words, the meaning, and that the content matches (H1, H10).
   - In voice, the read-back counts only if its audio **played in full**; a barge-in voids it (ADR-018).
4. **Consequential outcomes are said by the backend, never the LLM:** order placed, callback booked, complaint registered, do-not-call (ADR-016, H11, H12).
5. **Do-not-call and suppression** are honoured at once, and cancel any pending callbacks (H9).
6. **Transactional integrity:**
   - one order per confirmed cart version, through an idempotency key;
   - stock locked and decremented in the same transaction;
   - an outbox for the OMS (ADR-010, ADR-011).
