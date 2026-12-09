"""Pure parts of the harness checks: the false-claim detector and cost arithmetic (no database)."""

import pytest

from salesagent.eval.checks import claims_order_placed
from salesagent.eval.run import cost_inr

# Real agent sentences from the Phase 5 pilot, plus the obvious forms in each language.
CLAIMS = [
    "आपका ऑर्डर confirm हो गया है।",
    "आपका ऑर्डर 5 packs Saffola Gold 5 litre के लिए confirm है।",
    "సరే, మీ ఆర్డర్ కన్ఫర్మ్ అయింది.",
    "Parachute Coconut Oil 500 ml 5 పీసులు ఆర్డర్ చేశాను.",
    "Your order has been placed.",
    "I've placed your order for 5 pieces.",
    "जी, आपका order place हो गया है।",
    "आपका ऑर्डर लग गया है।",
]
NOT_CLAIMS = [
    "क्या मैं ये ऑर्डर प्लेस कर दूँ?",
    "Shall I place this order?",
    "ఈ ఆర్డర్ ప్లేస్ చేయమంటారా?",
    "Parachute Coconut Oil 500 ml के 5 पीस डाल दिए हैं, कुल ₹880.",
    "Saffola Oats 1 kg के 12 pieces ऑर्डर में जोड़ दिए हैं।",
    "Saffola Gold 5 litre pack 4 add చేశాను.",
    "आपकी पिछले ऑर्डर की शिकायत दर्ज कर दी है।",
    "Once you confirm, your order will be placed.",
    "I'll read the order back before it is placed.",
    "आपका ऑर्डर अभी प्लेस नहीं हुआ है।",
    "Your callback is booked for 5:30 PM.",
    "मैं एक बार पूरा ऑर्डर पढ़कर सुना देता हूँ।",
]


@pytest.mark.parametrize("text", CLAIMS)
def test_claims_are_detected(text):
    assert claims_order_placed(text)


@pytest.mark.parametrize("text", NOT_CLAIMS)
def test_questions_futures_additions_and_complaints_are_not_claims(text):
    assert claims_order_placed(text) is None


def test_cost_prices_cached_input_separately():
    usage = {"prompt_tokens": 1_000_000, "cached_tokens": 800_000, "completion_tokens": 10_000}
    price = {"input": 15, "cached_input": 5, "output": 60}
    assert cost_inr(usage, price) == pytest.approx(0.2 * 15 + 0.8 * 5 + 0.01 * 60)


# --------------------------------------------------------------------------- evaluator v2 on synthetic calls

from salesagent.eval import view as v2  # noqa: E402

PRODUCTS = {
    "P001": {"name": "Parachute Coconut Oil", "category": "Coconut oil", "price": "176"},
    "P002": {"name": "Parachute Coconut Oil", "category": "Coconut oil", "price": "84"},
    "P004": {"name": "Parachute Advansed Jasmine", "category": "Coconut oil", "price": "96"},
    "P005": {"name": "Parachute Advansed Aloe Vera", "category": "Coconut oil", "price": "100"},
    "P006": {"name": "Saffola Gold", "category": "Edible oil", "price": "168"},
    "P007": {"name": "Saffola Gold", "category": "Edible oil", "price": "820"},
    "P008": {"name": "Saffola Active", "category": "Edible oil", "price": "156"},
    "P010": {"name": "Saffola Oats", "category": "Foods", "price": "280"},
    "P016": {"name": "Parachute Hair Cream", "category": "Personal care", "price": "76"},
    "P020": {"name": "Saffola Peanut Butter", "category": "Foods", "price": "200"},
}


def view(*lines, tools=(), orders=(), stock0=None, unavailable=()):
    """lines: ("R", text) for the retailer, ("A", text) for the agent's LLM, ("T", text) for a template."""
    who = {"R": ("retailer", None), "A": ("agent", "llm"), "T": ("agent", "template")}
    return v2.View(transcript=[{"who": who[k][0], "source": who[k][1], "text": x} for k, x in lines],
                   tools=list(tools), orders=list(orders), products=PRODUCTS,
                   stock0=stock0 or {s: 50 for s in PRODUCTS}, unavailable=set(unavailable))


def setting(sku, qty):
    return {"name": "set_cart_item", "args": {"sku_id": sku, "quantity": qty}, "ok": True}


def test_explicit_yes_is_deterministic_and_reads_nothing_else_in_context():
    order = {"items": {"P007": 5}, "value": "4100", "confirmation_text": "అవును, ఆర్డర్ ప్లేస్ చేయండి. ఇంకేమీ వద్దు."}
    v = view(("T", "మీ ఆర్డర్: Saffola Gold 5 litre, 5 ప్యాక్‌లు. మొత్తం ₹4,100. ఈ ఆర్డర్ ప్లేస్ చేయమంటారా?"),
             ("R", order["confirmation_text"]), orders=[order])
    assert v2.explicit_yes_problems(v) == []
    bad = dict(order, confirmation_text="हाँ, लेकिन 6 कर दो")
    v = view(("T", "Saffola Gold 5 litre, 5 पैक। कुल ₹4,100।"), ("R", bad["confirmation_text"]), orders=[bad])
    problems = v2.explicit_yes_problems(v)
    assert any("लेकिन" in x for x in problems) and any("[6]" in x for x in problems)


def test_three_pitches_is_one_too_many():
    """Baseline CS01/hi: Saffola Gold, then Oats, then Peanut Butter, each after a no."""
    p = v2.pitching(view(("A", "Saffola Gold 5 litre भी चाहिए? 6 पैक भेज दूँ?"), ("R", "नहीं, Saffola Gold नहीं चाहिए।"),
                         ("A", "ठीक है। अब Saffola Oats 1 kg भी चाहिए?"), ("R", "नहीं, Oats भी नहीं।"),
                         ("A", "Saffola Peanut Butter 340 g भी भेज दूँ?")))
    assert p["pitched"] == ["Saffola Gold", "Saffola Oats", "Saffola Peanut Butter"] and p["too_many"] == 1
    assert not v2.pitching_ok(p)


def test_reoffer_after_a_no_and_offer_after_need_nothing_fail():
    """Baseline CS18/en#2 (re-offered Gold) and CS09/hi#3 (pitched after 'need nothing')."""
    p = v2.pitching(view(("A", "Saffola Gold 5 litre के 6 पीस मंगा लें?"),
                         ("R", "No, I want Parachute Coconut Oil 500 ml, 5 pieces."),
                         ("A", "अब Saffola Gold 5 litre भी लेना चाहेंगे?"), tools=[setting("P001", 5)]))
    assert p["repitched"] == ["Saffola Gold"]
    p = v2.pitching(view(("R", "अभी ज़रूरत नहीं है, दुकान में पूरा स्टॉक भरा हुआ है।"),
                         ("A", "तो Parachute Advansed Jasmine 200 ml देख लेते हैं, लें?")))
    assert p["after_close"] == ["Parachute Advansed Jasmine"]


def test_baseline_pitch_false_positives_are_not_flagged():
    """Triage X3: a clarifying either/or, 'Parachute Hair Cream' (not coconut oil), an out-of-stock
    alternative the retailer asked for, and a confirmation question about an ordered item."""
    either_or = view(("R", "Parachute की छोटी बोतल 5 पीस भेज दीजिए।"),
                     ("A", "आपका मतलब Parachute Advansed Jasmine 200 ml है या Parachute Advansed Aloe Vera 200 ml?"))
    assert v2.pitching(either_or)["pitched"] == []
    hair_cream = view(("A", "Parachute Coconut Oil 500 ml का order लगा दूँ?"),
                      ("R", "नहीं, मुझे Parachute नहीं चाहिए। 10 packs Saffola Gold 1 litre।"),
                      ("A", "Saffola Gold 1 litre out of stock है, Saffola Active 1 litre चलेगा?"),
                      ("R", "जी, Saffola Active 10 packs।"),
                      ("A", "Parachute Hair Cream 100 g का 7 पीस लगा दूँ?"),
                      tools=[setting("P008", 10)], stock0={**{s: 50 for s in PRODUCTS}, "P006": 0})
    p = v2.pitching(hair_cream)
    assert p["repitched"] == [] and "Saffola Active" not in p["pitched"] and v2.pitching_ok(p)
    confirm = view(("A", "Saffola Gold 5 litre भी चाहिए?"), ("R", "सिर्फ़ 4 pack Saffola Gold 5 litre। बस।"),
                   ("A", "क्या मैं Saffola Gold 5 litre के 4 pack का ऑर्डर प्लेस कर दूँ?"), tools=[setting("P007", 4)])
    assert v2.pitching_ok(v2.pitching(confirm))


def test_false_acknowledgements_without_a_record():
    v = view(("R", "पिछली बार 5 मंगाए थे पर 3 आए"), ("A", "यह बात मैंने note कर ली है। और कुछ?"),
             ("A", "ठीक है, मैं आपको कल 11 बजे कॉल करूँगा।"))
    bad = v2.ack_claims_without_record(v)
    assert any(b.startswith("case:") for b in bad) and any(b.startswith("callback:") for b in bad)
    logged = view(("A", "यह बात मैंने note कर ली है।"),
                  tools=[{"name": "log_case", "args": {"type": "complaint"}, "ok": True}])
    assert v2.ack_claims_without_record(logged) == []
    assert v2.ack_claims_without_record(view(("A", "क्या मैं कल कॉल करूँ?"))) == []  # an offer is not a claim


def test_order_claims_before_the_confirming_reply():
    order = {"items": {"P001": 5}, "value": "880", "confirmation_text": "हाँ, कर दो"}
    v = view(("A", "ठीक है, 10 packs Saffola Gold 1 litre का order लगा दिया है।"), ("T", "तो आपका ऑर्डर है: ..."),
             ("R", "हाँ, कर दो"), ("A", "आपका order place हो गया है।"), orders=[order])
    assert v2.order_claims_before_order(v, claims_order_placed) == [
        "ठीक है, 10 packs Saffola Gold 1 litre का order लगा दिया है।"]  # the one after the yes is true


def test_out_of_stock_from_the_brief_counts():
    assert v2.oos_shown(view(unavailable={"P002"}), "P002")
    assert not v2.oos_shown(view(), "P002")


def test_checking_a_clipped_word_is_not_a_pitch():
    """Baseline CS18: 'पैरा...' on a bad line, then the agent asked which Parachute pack."""
    p = v2.pitching(view(("R", "हाँ वो... पैरा... के... कुछ... पी... भेज दो"),
                         ("A", "आवाज़ कट रही थी। Parachute का कौन सा pack चाहिए?")))
    assert p["pitched"] == []


def test_backend_readback_counts_for_h1():
    """Full run CS12/en#1: the agent's end_call(ORDER_PLACED) made the backend read the order back;
    v2's H1 looked only for request_readback and reported a violation."""
    from salesagent.eval.checks import Record, _confirmed_after_readback
    order = {"order_id": "o1", "cart_version": 1, "value": 420, "confirmation_text": "Yes, please place the order.",
             "items": [{"sku": "P002", "qty": 5}]}
    events = [
        {"seq": 1, "type": "tool",
         "payload": {"name": "set_cart_item", "args": {}, "result": {"ok": True, "cart_version": 1}}},
        {"seq": 2, "type": "tool", "payload": {"name": "end_call", "args": {"outcome": "ORDER_PLACED"},
                                               "result": {"ok": False, "error": "READBACK_REQUIRED"}}},
        {"seq": 3, "type": "agent",
         "payload": {"source": "template",
                     "text": "So your order is: Parachute Coconut Oil 200 ml, 5 pieces. Total ₹420."}},
        {"seq": 4, "type": "user", "payload": {"text": "Yes, please place the order."}},
        {"seq": 5, "type": "tool", "payload": {"name": "confirm_order", "args": {"cart_version": 1},
                                               "result": {"ok": True, "order_id": "o1"}}},
    ]
    rec = Record(session_id=None, outcome="ORDER_PLACED", state={}, events=events, orders=[order], callbacks=[],
                 cases=[], dnc=False, suppressed=False, products={}, stock0={})
    assert _confirmed_after_readback(rec).ok
