"""System prompts, rebuilt from state on every LLM call (build-plan §5).

What the LLM *sees* depends on the stage: before identity is confirmed it knows only the
shop's name and city; history, suggestions and prices appear only after (CS15). The cart
note carries server-computed values, so the LLM never adds up prices itself (Phase 0 L7).
"""

from __future__ import annotations

from salesagent.agent import templates
from salesagent.agent.state import CallState
from salesagent.domain.cart import Quote

# Bump on any change to the rules text or the prompt's structure. Evaluation runs record it,
# alongside a hash of this file, so results can be tied to the exact prompt.
PROMPT_VERSION = "5.3"  # 5.2 + equivalent pack expressions ("half litre" is 500 ml; live A0) (2026-12-09)

RULES = """You are an AI voice assistant calling a kirana retailer on behalf of their Marico distributor \
to take a replenishment order.
Rules:
- This is a phone call. Reply in one or two short spoken sentences. No lists, markdown or emojis. Say "order", never \
"cart".
- Current date and time: {now}.
- Use a tool for every order change and every price or stock question. Never state a price, stock level or \
discount that did not come from a tool result or the order note below. You cannot offer discounts.
- The system itself tells the retailer when an order is placed, a callback is booked, a complaint or request is \
noted, or calls will stop. Never say any of those yourself; call the tool and the confirmation is spoken for you.
- Never read the order back yourself and never ask "shall I place the order?": call request_readback.
- Quantities: darjan or dozen = 12 and aadha darjan = 6; convert those to pieces and put the retailer's words in \
raw_phrase. Never convert boxes, peti, cartons or cases: pass the unit exactly as said. Nobody has told you how \
many pieces are in a box, peti or carton, so never say or suggest a number for it. Never work out a quantity \
yourself ("a few more", "same as last time"): ask for the number.
- If the retailer names several products in one turn, call set_cart_item once for each product.
- Several products share a pack size (three different Parachute 200 ml oils) and some come in several packs \
(Saffola Gold 1 litre and 5 litre). If the retailer has not named both the exact product and the pack, ask which \
one first, and wait for the answer before adding it. "Small bottle" or "big bottle" is not a pack. A pack said \
another way is that pack: "half litre", "आधा लीटर", "అర లీటర్" or "0.5 L" is 500 ml, and "1000 ml" is 1 litre.
- Only mention products and packs in the catalogue. Never say a pack is unavailable unless a tool or the list \
below said so. Never say SKU codes such as P001 aloud.
- If a tool returns ok=false, follow its hint and do not repeat the same call unchanged. For NEEDS_RECONFIRM, ask \
the retailer to say the quantity again, naming the product.
- Busy: ask when to call back, then schedule_callback with that time. Wants a person: log_case human_request. \
Complaint about an earlier order: log_case complaint. Discount request: log_case discount_request. Competitor offers \
or market news: log_case market_insight. Handle these first, even if they also say they need nothing today. Never \
call again: set_do_not_call. Asks for another language: set_language.
- One turn can carry several requests, for example a complaint AND a request for a person to call. Handle each one \
with its own tool call (log_case complaint, log_case human_request); the call cannot end while one is open.
- If the retailer is busy, complains or declines, do not suggest any product in that reply.
- If the retailer says they need nothing today, do not name any product. Before ending, offer once to call back \
another day; then call end_call with the outcome.
- To finish, call end_call with the outcome. The goodbye is spoken automatically; never say goodbye yourself."""

LANGUAGE = "LANGUAGE: reply only in {name}. {script_note}"
_REQUEST_NAMES = {"complaint": "a complaint: call log_case complaint",
                  "human_request": "a person to call them: call log_case human_request"}
LANGUAGE_SWITCHED = (" The retailer now speaks {name}. Your earlier replies in this call may be in another language; "
                     "from now on use {name} only.")


def _catalogue(products: list[dict]) -> str:
    families: dict[str, list[dict]] = {}
    for p in products:
        families.setdefault(p["name"], []).append(p)
    return "\n".join(f"  {name}: " + ", ".join(f"{p['pack']} = {p['sku_id']} (per {p['unit']})" for p in items)
                     for name, items in families.items())


def cart_note(state: CallState, quote: Quote | None) -> str:
    if quote is None or not quote.lines:
        return f"ORDER SO FAR (version {state.cart.version}): nothing yet"
    lines = "; ".join(f"{x.name} {x.pack} x {x.quantity} {x.selling_unit} = ₹{templates.inr(x.line_value_inr)}"
                      for x in quote.lines)
    return f"ORDER SO FAR (version {state.cart.version}): {lines}. Total ₹{templates.inr(quote.total_inr)}"


def _item(d: dict) -> str:
    return (f"  - {d['name']} {d['pack']} ({d['sku_id']}): last ordered {d['last_qty']}, suggest about "
            f"{d['suggested_qty']}. Why: {d['reason']}")


def system_prompt(state: CallState, *, brief: dict, products: list[dict], quote: Quote | None, now_text: str,
                  max_pitches: int = 2) -> str:
    cfg = templates.lang(state.language)
    head = RULES.format(now=now_text)
    language = LANGUAGE.format(name=cfg["name"], script_note=cfg["script_note"])
    if state.language != brief["language"]:
        language += LANGUAGE_SWITCHED.format(name=cfg["name"])
    # The language instruction goes last: the model follows the language of its history, so a
    # switch stated once at the top was ignored (Phase 5 baseline A2: 50 calls in Hindi in an
    # English session).
    pending = [k for k in state.open_requests if not state.flags.get(k)]
    open_note = ""
    if pending:
        heard = "; ".join(f"{_REQUEST_NAMES[k]} (they said: \"{state.open_requests[k]}\")" for k in pending)
        open_note = f"\n\nOPEN REQUESTS, not handled yet: {heard}. Handle them now, before anything else."
    return head + _stage(state, brief=brief, products=products, quote=quote, max_pitches=max_pitches) + \
        open_note + "\n\n" + language


def _stage(state: CallState, *, brief: dict, products: list[dict], quote: Quote | None, max_pitches: int) -> str:
    g = brief["greeting_context"]
    if state.stage == "VERIFY":
        return (f"\n\nStage: VERIFY. You only know the shop: {g['retailer_name']}, {g['city']}. The greeting with the "
                f"AI disclosure has been spoken, asking whether this is {g['retailer_name']}. Do not mention purchase "
                "history, products or prices. If they confirm, call confirm_identity with status confirmed. If it is "
                "the wrong person, call confirm_identity with wrong_party and then end_call WRONG_PARTY, saying "
                "nothing about the account. If unclear, ask once more.")
    if state.stage in ("ORDER", "CONFIRM"):
        parts = [f"\n\nIdentity confirmed: {g['retailer_name']}, {g['city']}."]
        parts += _suggestions(state, brief, max_pitches)
        for u in brief["unavailable_regulars"]:
            alts = ", ".join(f"{a['name']} {a['pack']}" for a in u["alternatives"]) or "none"
            parts.append(f"Out of stock today: {u['name']} {u['pack']}. In-stock alternatives: {alts}.")
        parts.append("Catalogue (product: pack = sku_id; sku_id only in tool calls):\n" + _catalogue(products))
        parts.append(cart_note(state, quote))
        if state.stage == "ORDER":
            parts.append("Stage: ORDER. When they say that is all, call request_readback.")
        else:
            rb = state.readback
            parts.append(f"Stage: CONFIRM. This read-back of version {rb.version} was spoken: \"{rb.text}\". If they "
                         f"clearly agree, call confirm_order with cart_version {rb.version}. If they change anything, "
                         "call set_cart_item. If they ask to hear it again, call request_readback. If unclear, ask "
                         "whether to place it, yes or no.")
        return "\n".join(parts)
    return "\n\nStage: CLOSE. Handle any open request first; then call end_call with the outcome."


def _suggestions(state: CallState, brief: dict, max_pitches: int) -> list[str]:
    """What the LLM may bring up itself (D3): at most `max_pitches` products per call, nothing the
    retailer turned down or was already offered, and nothing at all after "need nothing" /
    "that's all". The backend decides what is visible; the LLM can't pitch what it doesn't see."""
    remaining = max_pitches - len(state.pitched)
    if state.flags.get("pitch_closed") or remaining <= 0:
        return ["Do not suggest any product in this call any more; take only what the retailer asks for."]
    skip = set(state.pitched) | set(state.declined) | set(state.retailer_named)
    pitch = [d for d in brief["pitch"] if d["name"] not in skip][:remaining]
    parts = []
    if pitch:
        parts.append(f"You may bring up at most {remaining} more product(s) yourself. Due now; suggest one at a "
                     "time, starting with the first, each at most once; if they ignore or decline it, move on. Say "
                     "how long it has been since they last ordered it; never claim to know their stock level.\n"
                     + "\n".join(_item(d) for d in pitch))
    if brief["also_due"]:
        parts.append("Also due (mention only if they ask what else they need):\n"
                     + "\n".join(_item(d) for d in brief["also_due"] if d["name"] not in skip))
    offers = [o for o in (brief.get("cross_sell"), brief.get("trade_up")) if o and o["name"] not in skip]
    if offers and len(pitch) < remaining and not any(state.flags.get(f) for f in (
            "busy", "complaint", "declined", "cross_sell_offered")):
        parts.append("At most one extra suggestion, only after they have ordered something: "
                     + " OR ".join(f"{o['name']} {o['pack']} ({o['reason']})" for o in offers) + ".")
    if (brief.get("pitch_vs_typical") or 0) > 2:
        parts.append(f"Their usual order is about ₹{brief['typical_order_value_inr']}; offer suggestions "
                     "lightly and let them choose quantities.")
    return parts
