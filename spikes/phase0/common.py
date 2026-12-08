"""Shared pieces for the Phase 0 spike.

Throwaway code. It holds just enough catalogue, prompts, tools and session
state to test the voice stack and the LLM. From Phase 1 the real versions live
in src/salesagent/.

The module is deliberately free of Pipecat imports: the text check
(check_llm_tools.py) and the voice bot (voice_bot.py) both use it, which is a
small-scale rehearsal of the planned split between the agent core and the
voice bridge.
"""

from __future__ import annotations

import json
import math
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd
from dotenv import load_dotenv

SPIKE_DIR = Path(__file__).resolve().parent
ROOT = SPIKE_DIR.parents[1]
OUT_DIR = SPIKE_DIR / "out"
WORKBOOK_NAME = "Marico_Synthetic_Data.xlsx"

load_dotenv(ROOT / ".env")

# The workbook's data is anchored to this date (see docs/build-plan.md §1).
AS_OF = "2026-11-20"
NOW_TEXT = "Friday 20 November 2026, 11:00 IST"

LLM_MODEL = os.getenv("SPIKE_LLM_MODEL", "sarvam-105b-conversations")
STT_MODEL = os.getenv("SPIKE_STT_MODEL", "saaras:v4")
STT_MODE = os.getenv("SPIKE_STT_MODE", "codemix")
TTS_MODEL = os.getenv("SPIKE_TTS_MODEL", "bulbul:v3")
TTS_VOICE = os.getenv("SPIKE_TTS_VOICE", "shubh")
RETAILER_ID = os.getenv("SPIKE_RETAILER_ID", "R022")
START_LANGUAGE = os.getenv("SPIKE_LANGUAGE", "hi-IN")
FILLER_DELAY_MS = int(os.getenv("SPIKE_FILLER_DELAY_MS", "700"))
LANGUAGE_SWITCH_TURNS = 2
RECONFIRM_MULTIPLIER = 3.0
RECONFIRM_DEFAULT_QTY = 24


def sarvam_key() -> str:
    key = os.environ.get("SARVAM_API_KEY")
    if not key:
        raise SystemExit("SARVAM_API_KEY is not set. Copy .env.example to .env and add the key.")
    return key


# --------------------------------------------------------------------------- languages

LANGUAGES: dict[str, dict[str, Any]] = {
    "hi-IN": {
        "name": "Hindi",
        "script": (
            "Write Hindi in Devanagari script. Keep brand names and pack sizes in "
            "English letters, for example: Parachute 500 ml के 15 पीस."
        ),
        "filler": "बस एक सेकंड।",
        "units": {"piece": "पीस", "1-litre pack": "पैक", "5-litre pack": "पैक", "sachet": "सैशे"},
        "readback": "तो आपका ऑर्डर है: {lines}। कुल ₹{total}। क्या मैं ये ऑर्डर प्लेस कर दूँ?",
        "opening": "नमस्ते! मैं Marico डिस्ट्रीब्यूटर की तरफ़ से एक AI असिस्टेंट बोल रहा हूँ। क्या मेरी बात {shop} से हो रही है?",
        "closing_order": "धन्यवाद! आपका ₹{value} का ऑर्डर दर्ज हो गया है और डिस्ट्रीब्यूटर को भेज दिया जाएगा। आपका दिन शुभ हो!",
        "closing": "धन्यवाद, आपका दिन शुभ हो!",
        "affirm": ["हाँ", "हां", "हा", "जी हाँ", "ठीक है", "कर दो", "कर दीजिए", "भेज दो", "कन्फर्म",
                   "haan", "han", "theek hai", "kar do", "kar dijiye", "bhej do", "confirm", "ok", "okay"],
        "negate": ["नहीं", "नही", "रुको", "रुकिए", "लेकिन", "मगर", "बदल", "nahi", "nahin", "ruko",
                   "lekin", "magar", "badal", "change", "wait"],
    },
    "en-IN": {
        "name": "English",
        "script": "Write in simple Indian English.",
        "filler": "One moment, please.",
        "units": {"piece": "pieces", "1-litre pack": "packs", "5-litre pack": "packs", "sachet": "sachets"},
        "readback": "So your order is: {lines}. Total ₹{total}. Shall I place this order?",
        "opening": "Hello! This is an AI assistant calling for your Marico distributor. Am I speaking with {shop}?",
        "closing_order": "Thank you! Your order of ₹{value} is recorded and will be sent to your distributor. Have a good day!",
        "closing": "Thank you, have a good day!",
        "affirm": ["yes", "yeah", "yep", "confirm", "go ahead", "place it", "ok", "okay", "sure", "done"],
        "negate": ["no", "not", "wait", "change", "but", "hold on", "stop"],
    },
    "te-IN": {
        "name": "Telugu",
        "script": (
            "Write Telugu in Telugu script. Keep brand names and pack sizes in "
            "English letters, for example: Parachute 500 ml 15 పీసులు."
        ),
        "filler": "ఒక్క సెకను.",
        "units": {"piece": "పీసులు", "1-litre pack": "ప్యాక్‌లు", "5-litre pack": "ప్యాక్‌లు", "sachet": "సాషేలు"},
        "readback": "మీ ఆర్డర్: {lines}. మొత్తం ₹{total}. ఈ ఆర్డర్ ప్లేస్ చేయమంటారా?",
        "opening": "నమస్తే! నేను Marico డిస్ట్రిబ్యూటర్ తరఫున AI అసిస్టెంట్‌ని. నేను {shop} వారితో మాట్లాడుతున్నానా?",
        "closing_order": "ధన్యవాదాలు! మీ ₹{value} ఆర్డర్ నమోదైంది, డిస్ట్రిబ్యూటర్‌కు పంపబడుతుంది. శుభదినం!",
        "closing": "ధన్యవాదాలు, శుభదినం!",
        "affirm": ["అవును", "సరే", "చేయండి", "ఓకే", "కన్ఫర్మ్", "avunu", "sare", "cheyandi", "ok", "okay", "confirm"],
        "negate": ["వద్దు", "కాదు", "ఆగండి", "కానీ", "మార్చండి", "vaddu", "kaadu", "aagandi", "kaani", "maarchandi", "wait", "change"],
    },
}


# --------------------------------------------------------------------------- data

def load_workbook() -> dict[str, pd.DataFrame]:
    for path in (ROOT / "data" / WORKBOOK_NAME, ROOT / WORKBOOK_NAME):
        if path.exists():
            return pd.read_excel(path, sheet_name=None)
    raise SystemExit(f"{WORKBOOK_NAME} not found in {ROOT} or {ROOT / 'data'}")


@dataclass
class Retailer:
    retailer_id: str
    shop: str
    city: str
    distributor_id: str
    language: str
    purchase_frequency_days: int
    catalogue: dict[str, dict]       # sku_id -> product + live stock at this distributor
    history: dict[str, dict]         # sku_id -> purchase history row
    due: list[dict]                  # top due items with suggested quantity


def load_retailer(retailer_id: str = RETAILER_ID) -> Retailer:
    wb = load_workbook()
    rm = wb["Retailer_Master"].set_index("Retailer_ID")
    pref = wb["Retailer_Preferences"].set_index("Retailer_ID")
    r = rm.loc[retailer_id]
    p = pref.loc[retailer_id]

    inv = wb["Distributor_Inventory"]
    inv = inv[inv.Distributor_ID == r.Distributor_ID].set_index("SKU_ID")
    catalogue = {}
    for row in wb["Product_Master"].itertuples():
        stock = inv.loc[row.SKU_ID] if row.SKU_ID in inv.index else None
        catalogue[row.SKU_ID] = {
            "sku_id": row.SKU_ID,
            "brand": row.Brand,
            "name": row.Product_Name,
            "pack": row.Pack_Size,
            "unit": row.Selling_Unit,
            "price": int(row.Distributor_Billing_Price_INR),
            "mrp": int(row.MRP_INR),
            "moq": int(row.MOQ_Units),
            "stock": int(stock.Available_Stock_Units) if stock is not None else 0,
            "status": stock.Stock_Status if stock is not None else "Out of stock",
        }

    ph = wb["Purchase_History"]
    history = {
        row.SKU_ID: {
            "last_qty": int(row.Last_Order_Quantity_Units),
            "prev_qty": int(row.Previous_Order_Quantity_Units),
            "avg_monthly": int(row.Average_Monthly_Quantity_Units),
            "days_since": int(row.Days_Since_Last_Order),
        }
        for row in ph[ph.Retailer_ID == retailer_id].itertuples()
    }

    freq = int(p.Purchase_Frequency_Days)
    due = []
    for sku, h in history.items():
        if h["avg_monthly"] <= 0:
            continue
        cover = h["last_qty"] / (h["avg_monthly"] / 30)
        if h["days_since"] < cover:
            continue
        item = catalogue[sku]
        suggested = math.ceil(h["avg_monthly"] * freq / 30)
        suggested = min(suggested, math.ceil(1.5 * max(h["last_qty"], h["prev_qty"])), item["stock"])
        if suggested < item["moq"]:
            continue
        due.append({"sku_id": sku, "last_qty": h["last_qty"], "suggested_qty": suggested,
                    "days_since": h["days_since"], "value": suggested * item["price"]})
    due.sort(key=lambda d: d["value"], reverse=True)

    return Retailer(
        retailer_id=retailer_id,
        shop=r.Retailer_Name,
        city=r.City,
        distributor_id=r.Distributor_ID,
        language=f"{_LANG_CODES.get(r.Preferred_Language, 'hi')}-IN",
        purchase_frequency_days=freq,
        catalogue=catalogue,
        history=history,
        due=due[:3],
    )


_LANG_CODES = {"Hindi": "hi", "English": "en", "Telugu": "te", "Tamil": "ta", "Gujarati": "gu",
               "Marathi": "mr", "Kannada": "kn", "Malayalam": "ml", "Bengali": "bn",
               "Odia": "od", "Assamese": "as"}


def inr(amount: float) -> str:
    """Indian digit grouping: 123456 -> 1,23,456."""
    whole = str(int(round(amount)))
    if len(whole) <= 3:
        return whole
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join(groups + [tail])


# --------------------------------------------------------------------------- tools

_SKU_ENUM = [f"P{n:03d}" for n in range(1, 21)]

TOOL_DEFS: dict[str, dict] = {
    "confirm_identity": {
        "description": "Record whether the person on the call is from the retailer's shop.",
        "parameters": {
            "type": "object",
            "properties": {"status": {"type": "string", "enum": ["confirmed", "wrong_party", "unsure"]}},
            "required": ["status"],
        },
    },
    "set_cart_item": {
        "description": (
            "Set the quantity of one SKU in the cart to an absolute number. 0 removes it. "
            "Use for every add, change or removal."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "sku_id": {"type": "string", "enum": _SKU_ENUM},
                "quantity": {"type": "integer", "minimum": 0,
                             "description": "Final quantity for this SKU, not a difference."},
                "unit": {"type": "string",
                         "description": "Unit exactly as the retailer said it: piece, bottle, packet, litre, box, peti, carton..."},
                "raw_phrase": {"type": "string", "description": "The retailer's own words for this item."},
            },
            "required": ["sku_id", "quantity", "unit", "raw_phrase"],
        },
    },
    "check_item": {
        "description": "Get live price, pack, stock and in-stock alternatives for one SKU.",
        "parameters": {
            "type": "object",
            "properties": {
                "sku_id": {"type": "string", "enum": _SKU_ENUM},
                "reported_shelf_stock": {"type": "integer", "minimum": 0,
                                         "description": "Units the retailer says are still on the shelf, if they said."},
            },
            "required": ["sku_id"],
        },
    },
    "request_readback": {
        "description": "When the retailer has finished ordering, read the full order back for confirmation.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    "confirm_order": {
        "description": "Place the order after the retailer clearly agreed to the read-back.",
        "parameters": {
            "type": "object",
            "properties": {"cart_version": {"type": "integer"}},
            "required": ["cart_version"],
        },
    },
    "schedule_callback": {
        "description": "Schedule a call back, e.g. when the retailer is busy or asks for a person.",
        "parameters": {
            "type": "object",
            "properties": {
                "due_at": {"type": "string", "description": "ISO 8601 datetime in IST, e.g. 2026-11-20T17:00:00+05:30"},
                "reason": {"type": "string"},
                "assignee": {"type": "string", "enum": ["ai", "human"]},
            },
            "required": ["due_at", "reason", "assignee"],
        },
    },
    "log_case": {
        "description": "Record a complaint, a request for a human, a discount request or market information.",
        "parameters": {
            "type": "object",
            "properties": {
                "type": {"type": "string",
                         "enum": ["complaint", "human_request", "discount_request", "market_insight", "other"]},
                "summary": {"type": "string"},
                "sku_ids": {"type": "array", "items": {"type": "string", "enum": _SKU_ENUM}},
            },
            "required": ["type", "summary"],
        },
    },
    "set_do_not_call": {
        "description": "The person asked not to be called again.",
        "parameters": {"type": "object", "properties": {"reason": {"type": "string"}}, "required": ["reason"]},
    },
    "set_language": {
        "description": "Switch the conversation language when the retailer asks for it.",
        "parameters": {
            "type": "object",
            "properties": {"language_code": {"type": "string", "enum": list(LANGUAGES)}},
            "required": ["language_code"],
        },
    },
    "end_call": {
        "description": "End the call after saying goodbye.",
        "parameters": {
            "type": "object",
            "properties": {
                "outcome": {"type": "string", "enum": ["ORDER_PLACED", "DECLINED", "CALLBACK_SCHEDULED",
                                                       "ESCALATED", "WRONG_PARTY", "DO_NOT_CALL", "DROPPED"]}
            },
            "required": ["outcome"],
        },
    },
}

GLOBAL_TOOLS = ["schedule_callback", "log_case", "set_do_not_call", "set_language", "end_call"]
STAGE_TOOLS = {
    "VERIFY": ["confirm_identity"],
    "ORDER": ["set_cart_item", "check_item", "request_readback"],
    "CONFIRM": ["confirm_order", "set_cart_item", "check_item"],
    "CLOSE": [],
}


def tool_names_for_stage(stage: str) -> list[str]:
    return STAGE_TOOLS[stage] + GLOBAL_TOOLS


def openai_tools(stage: str) -> list[dict]:
    return [{"type": "function", "function": {"name": n, **TOOL_DEFS[n]}} for n in tool_names_for_stage(stage)]


# --------------------------------------------------------------------------- session

UNIT_SYNONYMS = {
    "piece": {"piece", "pieces", "pc", "pcs", "bottle", "bottles", "packet", "packets", "pack", "packs",
              "unit", "units", "पीस", "बोतल", "पैकेट", "पैक", "నగ", "పీస్", "పీసులు", "బాటిల్", "ప్యాకెట్"},
    "1-litre pack": {"1-litre pack", "litre", "litres", "liter", "liters", "l", "pack", "packs", "pouch",
                     "bottle", "लीटर", "पैक", "లీటర్", "ప్యాక్"},
    "5-litre pack": {"5-litre pack", "pack", "packs", "jar", "can", "tin", "डिब्बा", "जार", "ప్యాక్"},
    "sachet": {"sachet", "sachets", "packet", "packets", "सैशे", "पाउच", "సాషే"},
}
NO_CONVERSION_UNITS = {"box", "boxes", "peti", "carton", "cartons", "case", "cases", "crate", "डब्बा",
                       "बॉक्स", "पेटी", "कार्टन", "బాక్స్", "పెట్టె"}


@dataclass
class SpikeSession:
    retailer: Retailer
    language: str
    stage: str = "VERIFY"
    identity_confirmed: bool = False
    cart: dict[str, int] = field(default_factory=dict)
    cart_version: int = 0
    readback: dict | None = None          # {version, text, status, done_at}
    pending_reconfirm: dict | None = None  # {sku_id, quantity, raised_at}
    user_turns: list[dict] = field(default_factory=list)  # {t, text, language}
    lang_streak: tuple[str | None, int] = (None, 0)
    records: list[dict] = field(default_factory=list)     # orders, callbacks, cases...
    ended: bool = False

    # ---- conversation bookkeeping -------------------------------------------------

    def add_user_turn(self, text: str, language: str | None) -> str | None:
        """Record a retailer turn. Returns a new session language if the policy switches."""
        self.user_turns.append({"t": time.time(), "text": text, "language": language})
        if not language or language not in LANGUAGES or language == self.language:
            self.lang_streak = (None, 0)
            return None
        lang, count = self.lang_streak
        count = count + 1 if lang == language else 1
        self.lang_streak = (language, count)
        if count >= LANGUAGE_SWITCH_TURNS:
            self.language = language
            self.lang_streak = (None, 0)
            return language
        return None

    def cart_note(self) -> str:
        if not self.cart:
            return f"CURRENT CART v{self.cart_version}: empty"
        lines = [f"{s} {self.retailer.catalogue[s]['name']} {self.retailer.catalogue[s]['pack']} x {q} "
                 f"{self.retailer.catalogue[s]['unit']}" for s, q in self.cart.items()]
        return f"CURRENT CART v{self.cart_version}: " + "; ".join(lines)

    # ---- prompts ------------------------------------------------------------------

    def system_prompt(self) -> str:
        lang = LANGUAGES[self.language]
        r = self.retailer
        base = (
            "You are an AI voice assistant calling a kirana retailer on behalf of their Marico "
            "distributor to take a replenishment order.\n"
            "Rules:\n"
            "- This is a phone call. Reply in one or two short spoken sentences. No lists, markdown or emojis.\n"
            f"- Speak {lang['name']}. {lang['script']}\n"
            f"- Current date and time: {NOW_TEXT}.\n"
            "- Use a tool for every cart change and every price or stock question. Never state a price, "
            "stock level or discount that did not come from a tool result. You cannot offer discounts.\n"
            "- Quantities: darjan or dozen = 12 and aadha darjan = 6; convert those to pieces and put the "
            "retailer's words in raw_phrase. Never convert boxes, peti, cartons or cases: pass the unit "
            "exactly as said.\n"
            "- Several products share a pack size (three different Parachute 200 ml oils) and some come in "
            "several packs (Saffola Gold 1 litre and 5 litre). If the retailer has not named both the exact "
            "product and the pack, ask which one before calling set_cart_item. 'Small bottle' or 'big bottle' "
            "is not a pack.\n"
            "- Only mention products and packs listed in the catalogue. Never say a pack is unavailable unless "
            "check_item said so. Never say SKU codes such as P001 aloud.\n"
            "- Suggest at most one product per reply. If the retailer is busy or complains, do not suggest any "
            "product in that reply: acknowledge and record it with the right tool.\n"
            "- If the retailer says they need nothing today, respect it: do not name any product, and call "
            "end_call with outcome DECLINED.\n"
            "- To finish the call, call end_call with the outcome. The goodbye is spoken automatically, so do "
            "not say goodbye yourself.\n"
            "- If a tool returns ok=false, follow its hint and do not repeat the same call unchanged.\n"
            "- Busy retailer: schedule_callback. Wants a person: log_case human_request. Complaint: "
            "log_case complaint. Discount request: say you cannot offer discounts and log_case "
            "discount_request. Competitor or market information: log_case market_insight. Do not call "
            "again: set_do_not_call. Asks for another language: set_language.\n"
        )
        if self.stage == "VERIFY":
            stage = (
                f"\nStage: VERIFY. You only know the shop name: {r.shop}, {r.city}. The greeting with the AI "
                f"disclosure has already been spoken, asking whether this is {r.shop}. Do not mention purchase "
                "history, products or prices yet. When they confirm, call confirm_identity with status "
                "confirmed. If it is the wrong person, call confirm_identity with status wrong_party."
            )
        elif self.stage == "ORDER":
            due = "\n".join(
                f"  - {d['sku_id']} {r.catalogue[d['sku_id']]['name']} {r.catalogue[d['sku_id']]['pack']}: "
                f"last order {d['last_qty']}, suggest about {d['suggested_qty']}"
                for d in r.due
            ) or "  - none"
            regular = ", ".join(
                f"{s} (last {h['last_qty']})" for s, h in r.history.items() if s not in {d['sku_id'] for d in r.due}
            )
            families: dict[str, list[dict]] = {}
            for item in r.catalogue.values():
                families.setdefault(item["name"], []).append(item)
            catalogue = "\n".join(
                f"  {name}: " + ", ".join(f"{i['pack']} = {i['sku_id']} (per {i['unit']})" for i in items)
                for name, items in families.items()
            )
            stage = (
                f"\nStage: ORDER. Identity confirmed: {r.shop}, {r.city}.\n"
                f"Items due now (suggest these one at a time, mentioning the last order):\n{due}\n"
                f"Other items they buy: {regular}\n"
                f"Catalogue (product: pack = sku_id; use sku_id only in tool calls):\n{catalogue}\n"
                f"{self.cart_note()}\n"
                "When the retailer says that is all, call request_readback. The read-back is spoken "
                "automatically; do not repeat it."
            )
        elif self.stage == "CONFIRM":
            rb = self.readback or {}
            stage = (
                f"\nStage: CONFIRM. This read-back of cart v{rb.get('version')} was spoken to the retailer: "
                f"\"{rb.get('text')}\"\n{self.cart_note()}\n"
                f"If the retailer clearly agrees, call confirm_order with cart_version {rb.get('version')}. "
                "If they change anything, call set_cart_item. If their answer is unclear, ask: shall I place "
                "the order, yes or no?"
            )
        else:
            stage = "\nStage: CLOSE. Call end_call with the outcome now; the goodbye is spoken automatically."
        return base + stage

    # ---- deterministic utterances --------------------------------------------------

    def opening_line(self) -> str:
        """Fixed template so the AI disclosure is always said (the LLM dropped it in the smoke test)."""
        return LANGUAGES[self.language]["opening"].format(shop=self.retailer.shop)

    # ---- read-back ----------------------------------------------------------------

    def build_readback(self) -> str:
        lang = LANGUAGES[self.language]
        cat = self.retailer.catalogue
        lines, total = [], 0
        for sku, qty in self.cart.items():
            c = cat[sku]
            lines.append(f"{c['name']} {c['pack']}, {qty} {lang['units'][c['unit']]}")
            total += qty * c["price"]
        return lang["readback"].format(lines="; ".join(lines), total=inr(total))

    # ---- tool execution ------------------------------------------------------------

    def run_tool(self, name: str, args: dict) -> tuple[dict, dict]:
        """Execute a tool. Returns (result for the LLM, effects for the voice layer).

        effects keys: stage_changed (bool), speak_verbatim (str), language_changed (str), end_call (bool)
        """
        effects: dict[str, Any] = {}
        if self.ended:
            return _err("CALL_ENDED", "The call has ended."), effects
        if name not in tool_names_for_stage(self.stage):
            return _err("NOT_ALLOWED_IN_STAGE", f"{name} is not available in stage {self.stage}."), effects
        before = self.stage
        handler = getattr(self, f"_tool_{name}")
        result = handler(effects, **args)
        effects["stage_changed"] = self.stage != before
        self.records.append({"t": time.time(), "type": "tool", "name": name, "args": args, "result": result})
        return result, effects

    def _tool_confirm_identity(self, effects, status: str):
        if status == "confirmed":
            self.identity_confirmed = True
            self.stage = "ORDER"
        elif status == "wrong_party":
            self.stage = "CLOSE"
        return {"ok": True, "stage": self.stage}

    def _tool_set_cart_item(self, effects, sku_id: str, quantity: int, unit: str, raw_phrase: str = ""):
        cat = self.retailer.catalogue
        if sku_id not in cat:
            return _err("UNKNOWN_SKU", f"No SKU {sku_id}.")
        item = cat[sku_id]
        u = (unit or "").strip().lower()
        # Judge units on the retailer's own words too, not only the LLM's `unit` argument:
        # in Phase 0 the model logged "2 box" as unit=piece in 3 of 3 runs.
        said = self.user_turns[-1]["text"].lower() if self.user_turns else ""
        heard = next((w for w in NO_CONVERSION_UNITS if re.search(rf"(?<!\w){re.escape(w)}(?!\w)", said)), None)
        if heard and quantity > 0:
            return _err("UNIT_CONVERSION_UNKNOWN",
                        f"The retailer said '{heard}'. There is no conversion to {item['unit']}s. Ask how many "
                        f"{item['unit']}s they want.")
        if u in NO_CONVERSION_UNITS:
            return _err("UNIT_CONVERSION_UNKNOWN",
                        f"No conversion from '{unit}' to {item['unit']} exists. Ask how many {item['unit']}s.")
        if u and u not in UNIT_SYNONYMS.get(item["unit"], set()):
            return _err("UNIT_MISMATCH", f"{item['name']} {item['pack']} is sold per {item['unit']}. Ask the "
                                         f"retailer how many {item['unit']}s.")
        if not isinstance(quantity, int) or quantity < 0:
            return _err("INVALID_QUANTITY", "Quantity must be a whole number of units.")
        if 0 < quantity < item["moq"]:
            return _err("INVALID_QUANTITY", f"Minimum order is {item['moq']}.")
        if quantity > 0 and item["stock"] == 0:
            return _err("OUT_OF_STOCK", "Out of stock at the distributor.", alternatives=self._alternatives(sku_id))
        if quantity > item["stock"]:
            return _err("EXCEEDS_STOCK", f"Only {item['stock']} available.", available_units=item["stock"])
        avg = self.retailer.history.get(sku_id, {}).get("avg_monthly", 0)
        threshold = RECONFIRM_MULTIPLIER * avg if avg > 0 else RECONFIRM_DEFAULT_QTY
        if quantity > threshold and not self._reconfirmed(sku_id, quantity):
            self.pending_reconfirm = {"sku_id": sku_id, "quantity": quantity, "raised_at": time.time()}
            return _err("NEEDS_RECONFIRM",
                        f"{quantity} is much more than usual (about {avg} a month). Ask the retailer to say "
                        "the quantity again, then call set_cart_item again.", typical_monthly=avg)
        self.pending_reconfirm = None
        if quantity == 0:
            self.cart.pop(sku_id, None)
        else:
            self.cart[sku_id] = quantity
        self.cart_version += 1
        self.readback = None
        if self.stage == "CONFIRM":
            self.stage = "ORDER"
        return {"ok": True, "cart_version": self.cart_version, "line": {
            "sku_id": sku_id, "name": item["name"], "pack": item["pack"], "quantity": quantity,
            "unit": item["unit"], "unit_price_inr": item["price"], "line_value_inr": quantity * item["price"]},
            "cart_total_inr": sum(q * cat[s]["price"] for s, q in self.cart.items()),
            "available_units": item["stock"]}

    def _reconfirmed(self, sku_id: str, quantity: int) -> bool:
        """Spike version of plan §7b: the retailer's own next turn must restate the number."""
        p = self.pending_reconfirm
        if not p or p["sku_id"] != sku_id or p["quantity"] != quantity:
            return False
        later = [t for t in self.user_turns if t["t"] > p["raised_at"]]
        return bool(later) and str(quantity) in re.findall(r"\d+", later[-1]["text"])

    def _alternatives(self, sku_id: str) -> list[dict]:
        item = self.retailer.catalogue[sku_id]
        alts = [c for c in self.retailer.catalogue.values()
                if c["sku_id"] != sku_id and c["stock"] > 0
                and (c["name"] == item["name"] or c["brand"] == item["brand"])]
        return [{"sku_id": c["sku_id"], "name": c["name"], "pack": c["pack"]} for c in alts[:3]]

    def _tool_check_item(self, effects, sku_id: str, reported_shelf_stock: int | None = None):
        if sku_id not in self.retailer.catalogue:
            return _err("UNKNOWN_SKU", f"No SKU {sku_id}.")
        c = self.retailer.catalogue[sku_id]
        out = {"ok": True, "sku_id": sku_id, "name": c["name"], "pack": c["pack"], "unit": c["unit"],
               "billing_price_inr": c["price"], "mrp_inr": c["mrp"], "available_units": c["stock"],
               "stock_status": c["status"]}
        if c["stock"] == 0:
            out["alternatives"] = self._alternatives(sku_id)
        return out

    def _tool_request_readback(self, effects):
        if not self.cart:
            return _err("EMPTY_CART", "Nothing has been ordered yet.")
        text = self.build_readback()
        self.readback = {"version": self.cart_version, "text": text, "status": "pending", "done_at": None}
        self.stage = "CONFIRM"
        effects["speak_verbatim"] = text
        return {"ok": True, "cart_version": self.cart_version,
                "note": "The read-back is being spoken to the retailer word for word. Do not repeat it. "
                        "Wait for their answer."}

    def _tool_confirm_order(self, effects, cart_version: int):
        rb = self.readback
        if cart_version != self.cart_version:
            return _err("STALE_CART_VERSION", f"Cart is now v{self.cart_version}.")
        if not rb or rb["version"] != cart_version or rb["status"] != "completed":
            return _err("READBACK_INCOMPLETE", "The full read-back has not been heard. Call request_readback.")
        replies = [t for t in self.user_turns if t["t"] > (rb["done_at"] or 0)]
        if not replies:
            return _err("NO_EXPLICIT_YES", "The retailer has not answered the read-back yet.")
        if not self._is_affirmative(replies[-1]["text"]):
            return _err("NO_EXPLICIT_YES", "Answer was not a clear yes. Ask: shall I place the order, yes or no?")
        cat = self.retailer.catalogue
        order = {"order_id": f"SPIKE-{int(time.time())}", "retailer_id": self.retailer.retailer_id,
                 "distributor_id": self.retailer.distributor_id, "cart_version": cart_version,
                 "items": [{"sku_id": s, "quantity": q, "unit": cat[s]["unit"], "unit_price_inr": cat[s]["price"],
                            "line_value_inr": q * cat[s]["price"]} for s, q in self.cart.items()],
                 "order_value_inr": sum(q * cat[s]["price"] for s, q in self.cart.items()),
                 "confirmation_text": replies[-1]["text"], "status": "CONFIRMED"}
        self.records.append({"t": time.time(), "type": "order", "order": order})
        self.stage = "CLOSE"
        return {"ok": True, "order_id": order["order_id"], "order_value_inr": order["order_value_inr"]}

    def _is_affirmative(self, text: str) -> bool:
        """Spike version of the 'words' check only (plan §7 item 4)."""
        t = f" {text.lower()} "
        words = set(LANGUAGES[self.language]["affirm"]) | set(LANGUAGES["en-IN"]["affirm"])
        negs = set(LANGUAGES[self.language]["negate"]) | set(LANGUAGES["en-IN"]["negate"])
        has = lambda ws: any(re.search(rf"(?<!\w){re.escape(w)}(?!\w)", t) for w in ws)
        return has(words) and not has(negs)

    def _tool_schedule_callback(self, effects, due_at: str, reason: str, assignee: str):
        self.records.append({"t": time.time(), "type": "callback", "due_at": due_at, "reason": reason,
                             "assignee": assignee})
        self.stage = "CLOSE"
        return {"ok": True}

    def _tool_log_case(self, effects, type: str, summary: str, sku_ids: list | None = None):
        self.records.append({"t": time.time(), "type": "case", "case_type": type, "summary": summary,
                             "sku_ids": sku_ids or [], "verified_party": self.identity_confirmed})
        return {"ok": True, "needs_human": type in {"complaint", "human_request"}}

    def _tool_set_do_not_call(self, effects, reason: str):
        kind = "dnc" if self.identity_confirmed else "contact_suppression_pending_review"
        self.records.append({"t": time.time(), "type": kind, "reason": reason})
        self.stage = "CLOSE"
        return {"ok": True}

    def _tool_set_language(self, effects, language_code: str):
        if language_code not in LANGUAGES:
            return _err("UNSUPPORTED_LANGUAGE", "Not enabled.", enabled=list(LANGUAGES))
        self.language = language_code
        self.lang_streak = (None, 0)
        effects["language_changed"] = language_code
        return {"ok": True, "language": language_code}

    def _tool_end_call(self, effects, outcome: str):
        self.ended = True
        effects["end_call"] = True
        effects["speak_verbatim"] = self.closing_line(outcome)
        return {"ok": True}

    def closing_line(self, outcome: str) -> str:
        """Deterministic goodbye: it states the commercial result, so it must not be improvised."""
        lang = LANGUAGES[self.language]
        orders = [r["order"] for r in self.records if r["type"] == "order"]
        if outcome == "ORDER_PLACED" and orders:
            return lang["closing_order"].format(value=inr(orders[-1]["order_value_inr"]))
        return lang["closing"]


def _err(code: str, message: str, **hints) -> dict:
    return {"ok": False, "error": code, "message": message, **hints}


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
