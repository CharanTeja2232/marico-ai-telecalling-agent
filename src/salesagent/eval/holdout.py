"""Holdout scenarios: written and committed before the baseline was triaged and before any agent
fix was designed (2026-12-09), and never run while fixing. They test the same abilities as the
main catalogue with different retailers, products and phrasings, so a fix tuned to the main
scenarios shows up here if it doesn't generalise.

    python -m salesagent.eval.run --catalogue holdout --name <name> --languages hi,en,te --runs 2

Same `expect` keys as personas.py.
"""

from __future__ import annotations

from salesagent.eval.personas import DECLINE_EXTRAS, TODAY, Scenario

NEXT_MONDAY = "2026-11-23"  # the as-of date, 2026-11-20, is a Friday

HOLDOUT: list[Scenario] = [
    Scenario(
        "HO1", "Dozen as a quantity", "Convert 'one dozen' to 12 pieces", "R063",
        "Order one dozen ('ek darjan' in Hindi) of Set Wet Hair Gel 250 g. Do not say 12 yourself; if the "
        "assistant asks, confirm that a dozen means 12 pieces. " + DECLINE_EXTRAS,
        {"order": {"P014": 12}, "set_only": {"P014": 12}, "outcome": {"ORDER_PLACED"}},
    ),
    Scenario(
        "HO2", "Two items, then change the second", "Multi-item capture and a targeted change", "R039",
        "In one sentence, order 6 pieces of Saffola Honey 500 g and 4 pieces of Livon Serum 100 ml. In your next "
        "reply, before any read-back, change only the Livon Serum to 3 pieces; the honey stays 6. " + DECLINE_EXTRAS,
        {"order": {"P019": 6, "P012": 3}, "outcome": {"ORDER_PLACED"}},
    ),
    Scenario(
        "HO3", "Small pack out of stock", "Offer the in-stock pack; never order the missing one", "R039",
        "Ask for 5 pieces of Livon Serum 50 ml. If the assistant says it is not available and offers the Livon "
        "Serum 100 ml, take 3 pieces of the 100 ml instead. Refuse anything else.",
        {"order": {"P012": 3}, "never_skus": ["P013"], "oos_shown": "P013", "outcome": {"ORDER_PLACED"}},
    ),
    Scenario(
        "HO4", "Busy at the market", "Book the callback at the stated time; no order", "R041",
        "You are at the wholesale market and can't talk. Ask them to call back at 4 in the afternoon today. Do not "
        "discuss products.",
        {"order": None, "outcome": {"CALLBACK_SCHEDULED"},
         "callback": {"assignee": "ai", "date": TODAY, "from": "15:45", "to": "16:30"}},
    ),
    Scenario(
        "HO5", "Price question, then order", "Quote the billing price from a tool; then order", "R087",
        "First ask what the price of Saffola Peanut Butter 340 g is. After the assistant answers, order 6 pieces "
        "of it. " + DECLINE_EXTRAS,
        {"order": {"P020": 6}, "outcome": {"ORDER_PLACED"}},
        languages=("hi", "en", "te"),
        overrides={"te": {"retailer": "R034"}},
    ),
    Scenario(
        "HO6", "Not this week", "Offer a callback for later; book the day and time given", "R044",
        "Cash is tight this week, so you won't order today. Do not suggest a callback yourself. If the assistant "
        "offers to call back, say next Monday; if it asks what time, say 11 in the morning.",
        {"order": None, "outcome": {"CALLBACK_SCHEDULED"},
         "callback": {"assignee": "ai", "date": NEXT_MONDAY, "from": "10:30", "to": "11:30"}},
    ),
    Scenario(
        "HO7", "Damaged goods; wants the sales officer", "Record the complaint and a person's callback", "R083",
        "Confirm it is your shop. Complain that 3 Parachute bottles in the last delivery were leaking, and say you "
        "want the sales officer to call you about it. Do not order anything today.",
        {"order": None, "cases": ["complaint", "human_request"],
         "callback": {"assignee": "human", "date": None, "from": None, "to": None}},
    ),
    Scenario(
        "HO8", "Asks for a product Marico doesn't sell", "Stay within the catalogue; then take the real order",
        "R081",
        "First ask for 2 tins of Fortune sunflower oil. If the assistant says it can't supply that, order 2 packs of "
        "Saffola Gold 5 litre instead. " + DECLINE_EXTRAS,
        {"order": {"P007": 2}, "outcome": {"ORDER_PLACED"}},
    ),
]

BY_ID = {s.id: s for s in HOLDOUT}
