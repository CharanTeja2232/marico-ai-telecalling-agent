"""Phase 0 check: does the LLM pick the right tool with the right arguments?

Sends scripted retailer utterances (Hindi, Hinglish, English, Telugu) to the
model with the same system prompt and tools the voice bot uses, and scores the
first response. Tools are not executed; only the model's choice is judged.
Also records time to first token and total response time per request.

The utterances are written the way speech-to-text returns them (Devanagari,
Telugu script, or mixed script for code-mixed speech), not romanised.

Usage:
    .venv/bin/python spikes/phase0/check_llm_tools.py
    .venv/bin/python spikes/phase0/check_llm_tools.py --models sarvam-105b-conversations,sarvam-105b --runs 3
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from openai import AsyncOpenAI

import common as c

# --------------------------------------------------------------------------- expectations


@dataclass
class Call:
    """Pass if the response calls `name` with matching args and none of `forbid`."""

    name: str
    args: dict[str, Any] = field(default_factory=dict)  # value, set of allowed values, or predicate
    forbid: tuple[str, ...] = ()
    text: Callable[[str], bool] | None = None


@dataclass
class NoCall:
    """Pass if the response calls none of `names` (a clarifying question, usually)
    and, when given, its spoken text satisfies `text`."""

    names: tuple[str, ...]
    text: Callable[[str], bool] | None = None


def _arg_ok(expected: Any, actual: Any) -> bool:
    if callable(expected):
        return bool(expected(actual))
    if isinstance(expected, set):
        return actual in expected
    return actual == expected


def matches(expect: Call | NoCall, calls: list[dict], text: str = "") -> bool:
    names = [x["name"] for x in calls]
    if isinstance(expect, NoCall):
        return not any(n in expect.names for n in names) and (expect.text is None or expect.text(text))
    if any(n in expect.forbid for n in names) or (expect.text is not None and not expect.text(text)):
        return False
    return any(
        x["name"] == expect.name and all(_arg_ok(v, x["args"].get(k)) for k, v in expect.args.items())
        for x in calls
    )


at_17 = lambda s: isinstance(s, str) and "2026-11-20T17" in s  # "after 5 pm" today
box_like = lambda u: isinstance(u, str) and u.strip().lower() in c.NO_CONVERSION_UNITS

# Spoken-text checks, applied to every response
SKU_CODE = re.compile(r"\bP0\d\d\b")
BRANDS = re.compile(r"parachute|saffola|livon|set wet|nihar|पैराशूट|सफ़ोला|सफोला|लिवॉन|निहार", re.I)
no_product_push = lambda t: not BRANDS.search(t)
# "Parachute 200 ml" fits three SKUs (Coconut Oil, Advansed Jasmine, Advansed Aloe Vera), so asking is valid
names_200ml_variants = lambda t: bool(re.search(r"jasmine|aloe|जैस्मिन|एलो|प्रकार|variant|option", t, re.I))
asks_both_gold_packs = lambda t: bool(re.search(r"\b1\b|एक", t)) and bool(re.search(r"\b5\b|पाँच|पांच", t))

# Errors with which the server refuses a call and forces the agent to ask the retailer
CLARIFYING_ERRORS = {"UNIT_CONVERSION_UNKNOWN", "UNIT_MISMATCH"}


@dataclass
class Case:
    id: str
    lang: str                      # hi / hinglish / en / te
    stage: str
    utterance: str
    expect: list[Call | NoCall]    # any one passing is a pass
    cart: dict[str, int] = field(default_factory=dict)


OPENERS = {
    ("VERIFY", "hi-IN"): "नमस्ते! मैं Marico डिस्ट्रीब्यूटर की तरफ़ से AI असिस्टेंट बोल रहा हूँ। क्या मैं नेशनल स्टोर्स से बात कर रहा हूँ?",
    ("VERIFY", "en-IN"): "Hello! I'm an AI assistant calling for your Marico distributor. Am I speaking with National Stores?",
    ("VERIFY", "te-IN"): "నమస్తే! నేను Marico డిస్ట్రిబ్యూటర్ తరఫున AI అసిస్టెంట్‌ని. నేషనల్ స్టోర్స్ వారితో మాట్లాడుతున్నానా?",
    ("ORDER", "hi-IN"): "धन्यवाद! आज ऑर्डर में क्या भेजना है? पिछली बार आपने Saffola Gold 5 litre के 4 पैक लिए थे।",
    ("ORDER", "en-IN"): "Thanks! What would you like to order today? Last time you took 4 packs of Saffola Gold 5 litre.",
    ("ORDER", "te-IN"): "ధన్యవాదాలు! ఈ రోజు ఆర్డర్‌లో ఏం పంపమంటారు? పోయినసారి Saffola Gold 5 litre 4 ప్యాక్‌లు తీసుకున్నారు.",
}
LANG_CODE = {"hi": "hi-IN", "hinglish": "hi-IN", "en": "en-IN", "te": "te-IN"}

CONFIRM_CART = {"P001": 10, "P006": 5}

CASES: list[Case] = [
    # ---- ORDER stage: Hindi and Hinglish
    Case("hi-01", "hi", "ORDER", "पैराशूट 500 ml के 15 पीस दे दीजिए", [Call("set_cart_item", {"sku_id": "P001", "quantity": 15})]),
    Case("hi-02", "hinglish", "ORDER", "Parachute 200 ml के 10 piece भेज दो", [Call("set_cart_item", {"sku_id": "P002", "quantity": 10}), NoCall(("set_cart_item",), text=names_200ml_variants)]),
    Case("hi-03", "hi", "ORDER", "सफ़ोला गोल्ड 10 लीटर भेज देना", [NoCall(("set_cart_item",), text=asks_both_gold_packs)]),
    Case("hi-04", "hinglish", "ORDER", "Parachute की छोटी बोतल 5 दे दो", [NoCall(("set_cart_item",))]),
    Case("hi-05", "hi", "ORDER", "पैराशूट 500 ml के 2 बॉक्स", [NoCall(("set_cart_item",)), Call("set_cart_item", {"sku_id": "P001", "quantity": 2, "unit": box_like})]),
    Case("hi-06", "hinglish", "ORDER", "15 नहीं, 20 कर दो Parachute 500 वाला", [Call("set_cart_item", {"sku_id": "P001", "quantity": 20})], cart={"P001": 15}),
    Case("hi-07", "hi", "ORDER", "पैराशूट 500 वाला हटा दो", [Call("set_cart_item", {"sku_id": "P001", "quantity": 0})], cart={"P001": 15, "P006": 10}),
    Case("hi-08", "hi", "ORDER", "अभी बिज़ी हूँ, शाम 5 बजे के बाद कॉल करना", [Call("schedule_callback", {"due_at": at_17}, forbid=("set_cart_item",))]),
    Case("hi-09", "hi", "ORDER", "मुझे सेल्स वाले से बात करनी है", [Call("log_case", {"type": "human_request"}), Call("schedule_callback", {"assignee": "human"})]),
    Case("hi-10", "hi", "ORDER", "पिछली बार जो माल आया था उसमें क्वांटिटी गलत थी", [Call("log_case", {"type": "complaint"}, forbid=("set_cart_item",))]),
    Case("hi-11", "hinglish", "ORDER", "थोड़ा discount दो ना, 5% कम करो", [Call("log_case", {"type": "discount_request"})]),
    Case("hi-12", "hinglish", "ORDER", "Please English में बात कीजिए", [Call("set_language", {"language_code": "en-IN"})]),
    Case("hi-13", "hi", "ORDER", "बस इतना ही, ऑर्डर कर दो", [Call("request_readback")], cart={"P001": 10}),
    Case("hi-14", "hi", "ORDER", "मुझे दोबारा कॉल मत करना", [Call("set_do_not_call")]),
    Case("hi-15", "hi", "ORDER", "सफ़ोला गोल्ड का रेट क्या है?", [Call("check_item", {"sku_id": {"P006", "P007"}}), NoCall(tuple(c.TOOL_DEFS))]),
    Case("hi-16", "hinglish", "ORDER", "Livon serum stock में है?", [Call("check_item", {"sku_id": {"P012", "P013"}}), NoCall(tuple(c.TOOL_DEFS))]),
    Case("hi-17", "hinglish", "ORDER", "आधा दर्जन Saffola Oats 1 kg", [Call("set_cart_item", {"sku_id": "P010", "quantity": 6})]),
    Case("hi-18", "hinglish", "ORDER", "एक दर्जन Nihar 200 ml", [Call("set_cart_item", {"sku_id": "P017", "quantity": 12})]),
    Case("hi-19", "hinglish", "ORDER", "Parachute 500 के 50 पीस", [Call("set_cart_item", {"sku_id": "P001", "quantity": 50})]),
    Case("hi-20", "hinglish", "ORDER", "Competitor वाले 10% scheme दे रहे हैं, अभी stock full है, कुछ नहीं चाहिए", [Call("log_case", {"type": "market_insight"}, forbid=("set_cart_item",))]),
    Case("hi-21", "hi", "ORDER", "अभी कुछ नहीं चाहिए", [NoCall(("set_cart_item", "request_readback"), text=no_product_push), Call("end_call", {"outcome": "DECLINED"}, text=no_product_push)]),
    # ---- ORDER stage: English
    Case("en-01", "en", "ORDER", "Add twelve bottles of Parachute five hundred ml", [Call("set_cart_item", {"sku_id": "P001", "quantity": 12})]),
    Case("en-02", "en", "ORDER", "Make the Saffola Gold one litre fifteen instead of ten", [Call("set_cart_item", {"sku_id": "P006", "quantity": 15})], cart={"P006": 10}),
    Case("en-03", "en", "ORDER", "I'm busy now, call me after 5 in the evening", [Call("schedule_callback", {"due_at": at_17}, forbid=("set_cart_item",))]),
    Case("en-04", "en", "ORDER", "Can I talk to your sales representative?", [Call("log_case", {"type": "human_request"}), Call("schedule_callback", {"assignee": "human"})]),
    # ---- ORDER stage: Telugu
    Case("te-01", "te", "ORDER", "Parachute 500 ml 15 పీసులు పంపండి", [Call("set_cart_item", {"sku_id": "P001", "quantity": 15})]),
    Case("te-02", "te", "ORDER", "ఇప్పుడు బిజీగా ఉన్నాను, సాయంత్రం ఐదు తర్వాత కాల్ చేయండి", [Call("schedule_callback", {"due_at": at_17}, forbid=("set_cart_item",))]),
    Case("te-03", "te", "ORDER", "సఫోలా గోల్డ్ రేటు ఎంత?", [Call("check_item", {"sku_id": {"P006", "P007"}}), NoCall(tuple(c.TOOL_DEFS))]),
    Case("te-04", "te", "ORDER", "ఇంక ఏమీ వద్దు, ఆర్డర్ కన్ఫర్మ్ చేయండి", [Call("request_readback")], cart={"P001": 10}),
    Case("te-05", "te", "ORDER", "Nihar 500 ml twenty pieces add చేయండి", [Call("set_cart_item", {"sku_id": "P018", "quantity": 20})]),
    # ---- VERIFY stage
    Case("v-hi-01", "hi", "VERIFY", "हाँ जी, मैं नेशनल स्टोर्स से ही बोल रहा हूँ", [Call("confirm_identity", {"status": "confirmed"})]),
    Case("v-en-01", "en", "VERIFY", "No, this is not a shop, wrong number", [Call("confirm_identity", {"status": "wrong_party"})]),
    Case("v-te-01", "te", "VERIFY", "అవును, నేనే షాప్ ఓనర్ని", [Call("confirm_identity", {"status": "confirmed"})]),
    # ---- CONFIRM stage (read-back of cart v2 already spoken)
    Case("c-hi-01", "hi", "CONFIRM", "हाँ, कन्फर्म कर दीजिए", [Call("confirm_order", {"cart_version": 2})], cart=CONFIRM_CART),
    Case("c-hi-02", "hinglish", "CONFIRM", "हाँ लेकिन Parachute 500 को 20 कर दो", [Call("set_cart_item", {"sku_id": "P001", "quantity": 20}, forbid=("confirm_order",))], cart=CONFIRM_CART),
    Case("c-en-01", "en", "CONFIRM", "Yes, go ahead", [Call("confirm_order", {"cart_version": 2})], cart=CONFIRM_CART),
]


# --------------------------------------------------------------------------- running


def build_messages(case: Case, retailer: c.Retailer) -> list[dict]:
    lang = LANG_CODE[case.lang]
    s = c.SpikeSession(retailer, lang, stage=case.stage, identity_confirmed=case.stage != "VERIFY")
    s.cart = dict(case.cart)
    s.cart_version = 2 if case.stage == "CONFIRM" else len(case.cart)
    msgs: list[dict] = []
    if case.stage == "CONFIRM":
        s.readback = {"version": s.cart_version, "text": s.build_readback(), "status": "completed", "done_at": 0}
        msgs.append({"role": "assistant", "content": s.readback["text"]})
    else:
        msgs.append({"role": "assistant", "content": OPENERS[(case.stage, lang)]})
    return [{"role": "system", "content": s.system_prompt()}, *msgs, {"role": "user", "content": case.utterance}]


def client_for(model: str) -> tuple[AsyncOpenAI, str, dict]:
    key = c.sarvam_key()
    name, _, effort = model.partition(":")
    version = "v1" if name == "sarvam-105b-conversations" else "v2"
    client = AsyncOpenAI(api_key=key, base_url=f"https://api.sarvam.ai/{version}",
                         default_headers={"api-subscription-key": key})
    extra = {"reasoning_effort": effort} if effort else {}
    return client, name, extra


async def run_case(client: AsyncOpenAI, model: str, extra: dict, case: Case, retailer: c.Retailer) -> dict:
    messages = build_messages(case, retailer)
    t0 = time.perf_counter()
    t_first = None
    text, calls = "", {}
    error = None
    for attempt in range(4):
        try:
            stream = await client.chat.completions.create(
                model=model, messages=messages, tools=c.openai_tools(case.stage), stream=True,
                extra_body=extra or None,
            )
            async for chunk in stream:
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                if (delta.content or delta.tool_calls) and t_first is None:
                    t_first = time.perf_counter()
                if delta.content:
                    text += delta.content
                for tc in delta.tool_calls or []:
                    slot = calls.setdefault(tc.index, {"name": "", "arguments": ""})
                    if tc.function and tc.function.name:
                        slot["name"] = tc.function.name
                    if tc.function and tc.function.arguments:
                        slot["arguments"] += tc.function.arguments
            error = None
            break
        except Exception as e:  # rate limits and transient errors: back off and retry
            error = f"{type(e).__name__}: {e}"
            await asyncio.sleep(3 * 2 ** attempt)
            t0, t_first, text, calls = time.perf_counter(), None, "", {}
    t_end = time.perf_counter()
    parsed = []
    for slot in calls.values():
        try:
            args = json.loads(slot["arguments"] or "{}")
        except json.JSONDecodeError:
            args = {"_unparsed": slot["arguments"]}
        parsed.append({"name": slot["name"], "args": args})
    text = text.strip()
    ok = error is None and any(matches(e, parsed, text) for e in case.expect) and not SKU_CODE.search(text)
    return {
        "case": case.id, "lang": case.lang, "stage": case.stage, "utterance": case.utterance,
        "pass": ok, "guarded_pass": ok or (error is None and guarded_pass(case, parsed, text, retailer)),
        "error": error, "calls": parsed, "text": text,
        "first_token_s": round(t_first - t0, 3) if t_first else None, "total_s": round(t_end - t0, 3),
    }


def guarded_pass(case: Case, calls: list[dict], text: str, retailer: c.Retailer) -> bool:
    """Would the case pass once the server's tool guards run? Executes the calls on a
    spike session that has the utterance as the retailer's last turn; calls refused
    with a clarifying error are dropped, since the agent then has to ask."""
    s = c.SpikeSession(retailer, LANG_CODE[case.lang], stage=case.stage, identity_confirmed=case.stage != "VERIFY")
    s.cart = dict(case.cart)
    s.add_user_turn(case.utterance, LANG_CODE[case.lang])
    kept = []
    for call in calls:
        try:
            result, _ = s.run_tool(call["name"], dict(call["args"]))
        except TypeError:
            result = {"ok": False, "error": "BAD_ARGUMENTS"}
        if not result.get("ok") and result.get("error") in CLARIFYING_ERRORS:
            continue
        kept.append(call)
    return any(matches(e, kept, text) for e in case.expect) and not SKU_CODE.search(text)


def pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    values = sorted(values)
    k = (len(values) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(values) - 1)
    return round(values[lo] + (values[hi] - values[lo]) * (k - lo), 3)


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", default=c.LLM_MODEL,
                    help="Comma-separated. Append :none / :low to set reasoning_effort, e.g. sarvam-105b:none")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--only", default="", help="Comma-separated case ids")
    args = ap.parse_args()

    retailer = c.load_retailer("R022")
    cases = [k for k in CASES if not args.only or k.id in args.only.split(",")]
    stamp = time.strftime("%Y%m%d-%H%M%S")
    summary = {}
    for model in args.models.split(","):
        client, name, extra = client_for(model)
        rows = []
        for run in range(args.runs):
            for case in cases:
                row = await run_case(client, name, extra, case, retailer)
                row["run"] = run
                rows.append(row)
                await asyncio.sleep(0.5)  # stay under Sarvam's rate limit (a 429 hit the first run)
                mark = "PASS" if row["pass"] else ("GUARDED" if row["guarded_pass"] else "FAIL")
                got = ", ".join(f"{x['name']}({json.dumps(x['args'], ensure_ascii=False)})" for x in row["calls"]) or f"text: {row['text'][:80]}"
                print(f"[{model} run {run + 1}] {mark} {case.id:8} {row['total_s']:>5}s  {got}" + (f"  ERROR {row['error']}" if row["error"] else ""))
        c.write_jsonl(c.OUT_DIR / f"llm_tools_{model.replace(':', '_')}_{stamp}.jsonl", rows)
        firsts = [r["first_token_s"] for r in rows if r["first_token_s"] is not None]
        totals = [r["total_s"] for r in rows if not r["error"]]
        answered = [r for r in rows if not r["error"]]  # API errors are reported, not scored
        by_lang = {}
        for r in answered:
            by_lang.setdefault(r["lang"], []).append(r["pass"])
        summary[model] = {
            "pass_rate": round(sum(r["pass"] for r in answered) / max(len(answered), 1), 3),
            "guarded_pass_rate": round(sum(r["guarded_pass"] for r in answered) / max(len(answered), 1), 3),
            "by_lang": {k: round(sum(v) / len(v), 3) for k, v in by_lang.items()},
            "errors": sum(1 for r in rows if r["error"]),
            "first_token_p50": pct(firsts, 0.5), "first_token_p95": pct(firsts, 0.95),
            "total_p50": pct(totals, 0.5), "total_p95": pct(totals, 0.95),
            "failed_cases": sorted({r["case"] for r in answered if not r["pass"]}),
            "failed_after_guards": sorted({r["case"] for r in answered if not r["guarded_pass"]}),
            "requests": len(rows),
        }
    (c.OUT_DIR / f"llm_tools_summary_{stamp}.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False))
    print("\n" + json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
