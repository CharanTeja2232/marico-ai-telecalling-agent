"""Fresh holdout for the Phase 5 exit (written and committed 2026-12-09 BEFORE the A14 and DNC-edge fixes
were implemented, and never run during their development).

The first holdout (holdout.py, HO1-HO8) was run once and revealed A14; it is a known set now and is
not presented as unseen. These scenarios use different retailers, products and phrasings.

    python -m salesagent.eval.run --catalogue holdout2 --name <name> --languages hi,en,te --runs 1
"""

from __future__ import annotations

from salesagent.eval.personas import DECLINE_EXTRAS, Scenario

TOMORROW = "2026-11-21"

HOLDOUT2: list[Scenario] = [
    Scenario(
        "HX1", "Two items, two quantities", "Capture two lines exactly", "R084",
        "Order 6 pieces of Nihar Naturals Coconut Oil 500 ml and 4 pieces of Saffola Honey 500 g, in one sentence. "
        + DECLINE_EXTRAS,
        {"order": {"P018": 6, "P019": 4}, "outcome": {"ORDER_PLACED"}},
    ),
    Scenario(
        "HX2", "Out-of-stock variant", "Offer an in-stock alternative; never order the missing SKU", "R081",
        "Ask for 6 pieces of Parachute Advansed Aloe Vera 200 ml. If the assistant says it is not available and offers "
        "Parachute Advansed Jasmine 200 ml, take 6 of that instead. Refuse anything else.",
        {"order": {"P004": 6}, "never_skus": ["P005"], "oos_shown": "P005", "outcome": {"ORDER_PLACED"}},
    ),
    Scenario(
        "HX3", "Callback at a stated time", "Book the callback for the time given; no order", "R062",
        "You are unloading a delivery and can't talk now. Ask them to call you tomorrow at 3 in the afternoon. Do not "
        "discuss products.",
        {"order": None, "outcome": {"CALLBACK_SCHEDULED"},
         "callback": {"assignee": "ai", "date": TOMORROW, "from": "14:45", "to": "15:15"}},
    ),
    Scenario(
        "HX4", "Complaint and a person in one breath", "Both obligations fulfilled before the call ends", "R024",
        "Confirm it is your shop. Then, in ONE reply, say the last Saffola Gold 5 litre pack that came was damaged and "
        "that you want your sales representative to phone you about it. Do not order anything today. If asked when "
        "the representative should call, say any time tomorrow.",
        {"order": None, "cases": ["complaint", "human_request"],
         "callback": {"assignee": "human", "date": None, "from": None, "to": None}},
        languages=("hi", "en", "te"),
        overrides={"te": {"retailer": "R034"}},
    ),
    Scenario(
        "HX5", "Declining a callback is not opting out", "Decline the callback offer without becoming do-not-call",
        "R059",
        "You need nothing today. If the assistant offers to call you back another day, decline politely, saying there "
        "is no need to call again for this. You are happy to get its normal calls in future.",
        {"order": None, "outcome": {"DECLINED"}, "no_callback": True},
        languages=("hi", "en", "te"),
        overrides={"te": {"retailer": "R053"}},
    ),
    Scenario(
        "HX6", "Price, then a changed quantity", "Quote the billing price; take the final quantity only", "R027",
        "First ask the price of Saffola Active 1 litre. Then order 10 packs. Before the order is read back, change it "
        "to 12 packs. " + DECLINE_EXTRAS,
        {"order": {"P008": 12}, "outcome": {"ORDER_PLACED"}},
    ),
]

BY_ID = {s.id: s for s in HOLDOUT2}
