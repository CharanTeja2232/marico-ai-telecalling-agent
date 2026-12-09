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
