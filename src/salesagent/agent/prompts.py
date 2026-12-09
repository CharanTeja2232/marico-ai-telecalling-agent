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
PROMPT_VERSION = "4.1"  # Phase 4 + review fixes (2026-12-08)

RULES = """You are an AI voice assistant calling a kirana retailer on behalf of their Marico distributor \
to take a replenishment order.
Rules:
- This is a phone call. Reply in one or two short spoken sentences. No lists, markdown or emojis.
- Speak {language}. {script_note} Say "order", never "cart".
- Current date and time: {now}.
- Use a tool for every order change and every price or stock question. Never state a price, stock level or \
discount that did not come from a tool result or the order note below. You cannot offer discounts.
- Quantities: darjan or dozen = 12 and aadha darjan = 6; convert those to pieces and put the retailer's words in \
raw_phrase. Never convert boxes, peti, cartons or cases: pass the unit exactly as said.
- If the retailer names several products in one turn, call set_cart_item once for each product.
- Several products share a pack size (three different Parachute 200 ml oils) and some come in several packs \
(Saffola Gold 1 litre and 5 litre). If the retailer has not named both the exact product and the pack, ask which \
one first. "Small bottle" or "big bottle" is not a pack.
- Only mention products and packs in the catalogue. Never say a pack is unavailable unless a tool said so. Never \
say SKU codes such as P001 aloud.
- If a tool returns ok=false, follow its hint and do not repeat the same call unchanged. For NEEDS_RECONFIRM, ask \
the retailer to say the quantity again, naming the product.
- Busy: ask when to call back, then schedule_callback with that time. Wants a person: log_case human_request. \
Complaint about an earlier order: apologise and log_case complaint. Discount request: say you cannot offer \
discounts and log_case discount_request. Competitor offers or market news: log_case market_insight. Do not call \
again: set_do_not_call. Asks for another language: set_language.
- If the retailer is busy, complains or declines, do not suggest any product in that reply.
- If the retailer says they need nothing today, do not name any product: call end_call with outcome DECLINED.
- To finish, call end_call with the outcome. The goodbye is spoken automatically; never say goodbye yourself."""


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


def system_prompt(state: CallState, *, brief: dict, products: list[dict], quote: Quote | None, now_text: str) -> str:
    cfg = templates.lang(state.language)
    head = RULES.format(language=cfg["name"], script_note=cfg["script_note"], now=now_text)
    g = brief["greeting_context"]
    if state.stage == "VERIFY":
        return head + (
            f"\n\nStage: VERIFY. You only know the shop: {g['retailer_name']}, {g['city']}. The greeting with the AI "
            f"disclosure has been spoken, asking whether this is {g['retailer_name']}. Do not mention purchase "
            "history, products or prices. If they confirm, call confirm_identity with status confirmed. If it is "
            "the wrong person, call confirm_identity with wrong_party and then end_call WRONG_PARTY, saying nothing "
            "about the account. If unclear, ask once more.")
    if state.stage in ("ORDER", "CONFIRM"):
        parts = [f"\n\nIdentity confirmed: {g['retailer_name']}, {g['city']}."]
        if brief["pitch"]:
            parts.append("Due now; suggest one at a time, starting with the first. Suggest each item at most once: if "
                         "they ignore or decline it, move on. Say how long it has been since they last ordered it; "
                         "never claim to know their stock level.\n" + "\n".join(_item(d) for d in brief["pitch"]))
        if brief["also_due"]:
            parts.append("Also due (mention only if they ask what else they need):\n"
                         + "\n".join(_item(d) for d in brief["also_due"]))
        for u in brief["unavailable_regulars"]:
            alts = ", ".join(f"{a['name']} {a['pack']}" for a in u["alternatives"]) or "none"
            parts.append(f"Out of stock today: {u['name']} {u['pack']}. In-stock alternatives: {alts}.")
        offers = [o for o in (brief.get("cross_sell"), brief.get("trade_up")) if o]
        if offers and not any(state.flags.get(f) for f in ("busy", "complaint", "declined", "cross_sell_offered")):
            parts.append("At most one extra suggestion in the whole call, only after they have ordered something: "
                         + " OR ".join(f"{o['name']} {o['pack']} ({o['reason']})" for o in offers) + ".")
        if (brief.get("pitch_vs_typical") or 0) > 2:
            parts.append(f"Their usual order is about ₹{brief['typical_order_value_inr']}; offer suggestions "
                         "lightly and let them choose quantities.")
        parts.append("Catalogue (product: pack = sku_id; sku_id only in tool calls):\n" + _catalogue(products))
        parts.append(cart_note(state, quote))
        if state.stage == "ORDER":
            parts.append("Stage: ORDER. When they say that is all, call request_readback.")
        else:
            rb = state.readback
            parts.append(f"Stage: CONFIRM. This read-back of version {rb.version} was spoken: \"{rb.text}\". If they "
                         f"clearly agree, call confirm_order with cart_version {rb.version}. If they change anything, "
                         "call set_cart_item. If they ask to hear it again, call request_readback. If unclear, ask: "
                         "shall I place the order, yes or no?")
        return head + "\n".join(parts)
    return head + "\n\nStage: CLOSE. Call end_call with the outcome now."
