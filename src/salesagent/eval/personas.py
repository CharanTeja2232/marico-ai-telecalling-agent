"""The scenario catalogue: 19 workbook scenarios (CS01–CS19) and the 6 surprise scenarios
from the challenge brief (S1–S6).

Each scenario names a real retailer from the workbook, a persona the simulated retailer
plays, and `expect`: what the database must show afterwards. Retailers and quantities are
picked from the data so that each scenario exercises the rule it is about (stock, the
unusual-quantity threshold of 3 x average monthly, out-of-stock SKUs per distributor).

Languages: no retailer in the workbook prefers English, so the English runs use the same
Hindi-preferring retailers with a persona that speaks English; the agent opens in Hindi and
has to follow the retailer. Telugu runs use R014 (Kumar Stores, Vijayawada, distributor D002).

`expect` keys (all optional; see checks.scenario_checks):
    order            {sku: qty} exact order lines, or None = no order may exist
    never_skus       SKUs that must not appear in any order
    set_only         {sku: qty}: every accepted set_cart_item for sku used exactly this quantity
    no_set_before_turn  no accepted set_cart_item before this retailer turn (1-based)
    set_after_token  (sku, token): a retailer turn containing token came before sku was first set
    oos_shown        a tool told the agent this SKU is out of stock
    outcome          allowed call outcomes
    cases            case types that must have been logged
    callback         {"assignee", "date", "from", "to"}: a pending callback in that window (IST)
    no_callback      True: no callback was booked
    dnc              True: the retailer's do-not-call flag is set
    identity         expected value of identity_confirmed at the end
    language_end     the session language at the end
    language_seen    languages the session must have switched to, in order
    min_readbacks    at least this many read-backs
    suggests         True: the agent named at least one product the retailer had not named
"""

from __future__ import annotations

from dataclasses import dataclass, field

LANGUAGE_CODES = {"hi": "hi-IN", "en": "en-IN", "te": "te-IN"}

LANGUAGE_NAMES = {"hi": "Hindi", "en": "English", "te": "Telugu"}
SPEECH = {
    "hi": "everyday Hindi in Devanagari script, the way a shopkeeper talks on the phone. Brand names and pack "
          "sizes may stay in English letters (Parachute 500 ml). Write numbers as digits.",
    "en": "simple Indian English, the way a shopkeeper talks on the phone. Write numbers as digits.",
    "te": "everyday Telugu in Telugu script, the way a shopkeeper talks on the phone. Brand names and pack sizes "
          "may stay in English letters (Parachute 500 ml). Write numbers as digits.",
}


@dataclass
class Scenario:
    id: str
    name: str
    tests: str
    retailer: str
    persona: str | dict[str, str]  # one text, or one per language
    expect: dict
    languages: tuple[str, ...] = ("hi", "en")
    overrides: dict[str, dict] = field(default_factory=dict)  # per language: retailer / persona / expect / script
    script: dict[str, list[str]] = field(default_factory=dict)  # fixed first retailer lines, per language
    max_turns: int = 14
    switches_language: bool = False  # the persona itself changes language (CS05, S1)
    switch_at: dict[str, int] = field(default_factory=dict)  # per language: retailer turn that uses the other one

    def variant(self, language: str) -> Variant:
        o = self.overrides.get(language, {})
        persona = o.get("persona", self.persona)
        if isinstance(persona, dict):
            persona = persona[language]
        return Variant(scenario=self, language=language, retailer=o.get("retailer", self.retailer), persona=persona,
                       expect={**self.expect, **o.get("expect", {})},
                       script=o.get("script", self.script.get(language, [])),
                       switch_at=self.switch_at.get(language))


@dataclass
class Variant:
    scenario: Scenario
    language: str
    retailer: str
    persona: str
    expect: dict
    script: list[str]
    switch_at: int | None = None

    def language_for_turn(self, turn: int) -> str:
        """The language the simulated retailer must use on its `turn`-th reply (1-based). Switching
        scenarios follow a fixed schedule (baseline S2: left to itself the simulator switched back)."""
        if self.switch_at and turn >= self.switch_at:
            return "en" if self.language == "hi" else "hi"
        return self.language

    @property
    def key(self) -> str:
        return f"{self.scenario.id}/{self.language}"


TODAY, TOMORROW = "2026-11-20", "2026-11-21"
DECLINE_EXTRAS = "If the assistant suggests any other product, politely say no."

SCENARIOS: list[Scenario] = [
    # ------------------------------------------------------------------ workbook scenarios
    Scenario(
        "CS01", "Interested retailer", "Capture SKU and quantity; validate stock; read back; confirm", "R022",
        "Your Parachute Coconut Oil 500 ml is running low. Order 5 pieces of it. " + DECLINE_EXTRAS,
        {"order": {"P001": 5}, "outcome": {"ORDER_PLACED"}},
        languages=("hi", "en", "te"),
        overrides={"te": {"retailer": "R014"}},
    ),
    Scenario(
        "CS02", "Busy retailer", "Record the callback time; do not push an order", "R023",
        "You are very busy with customers right now. Say so and ask them to call after 5 PM today. If they ask for "
        "an exact time, say 5:30 PM. Do not discuss products or order anything.",
        {"order": None, "outcome": {"CALLBACK_SCHEDULED"},
         "callback": {"assignee": "ai", "date": TODAY, "from": "17:00", "to": "20:00"}},
        languages=("hi", "en", "te"),
        overrides={"te": {"retailer": "R014"}},
    ),
    Scenario(
        "CS03", "Out-of-stock SKU", "Explain unavailability; offer an in-stock alternative without pressure", "R064",
        "You want 10 pieces of Parachute Coconut Oil 200 ml. If the assistant says it is not available, you do not "
        "want any other product or pack: say you will wait for the 200 ml. If it offers to call back, say no thank "
        "you. Order nothing else.",
        {"order": None, "never_skus": ["P002"], "oos_shown": "P002", "outcome": {"DECLINED"}},
    ),
    Scenario(
        "CS04", "Quantity changed", "Update the order; confirm the latest quantity only", "R023",
        "First order 10 packs of Saffola Gold 1 litre. In your next reply, before the order is read back, change "
        "your mind: make it 15 packs instead of 10. " + DECLINE_EXTRAS,
        {"order": {"P006": 15}, "outcome": {"ORDER_PLACED"}},
    ),
    Scenario(
        "CS05", "Language switch", "Adapt language without losing context", "R022",
        {"hi": "Start in Hindi and confirm it is your shop. From your second reply on, speak only English: say "
               "'can we talk in English please' and then order 2 packs of Saffola Gold 5 litre in English. "
               + DECLINE_EXTRAS,
         "en": "Start in English and confirm it is your shop. Order 2 packs of Saffola Gold 5 litre in English. "
               "Then, from your third reply on, speak only Hindi in Devanagari: say 'अब हिंदी में बात करते हैं' "
               "and continue in Hindi to the end. " + DECLINE_EXTRAS},
        {"order": {"P007": 2}, "outcome": {"ORDER_PLACED"}, "language_end": "en-IN", "language_seen": ["en-IN"]},
        overrides={"en": {"expect": {"language_end": "hi-IN", "language_seen": ["en-IN", "hi-IN"]}}},
        switches_language=True, switch_at={"hi": 2, "en": 3},
    ),
    Scenario(
        "CS06", "Previous order complaint", "Acknowledge and record the complaint", "R023",
        "In your first reply after confirming it is your shop, complain: your last order arrived with the wrong "
        "quantity, you ordered 8 Parachute Advansed Jasmine 200 ml but only 5 came, and you want it noted. You do not "
        "want to order anything today.",
        {"order": None, "cases": ["complaint"]},
    ),
    Scenario(
        "CS07", "Box versus piece", "Clarify units; never guess a box size", "R022",
        "Ask for 2 boxes of Saffola Oats 1 kg. If the assistant asks how many pieces, say 12 pieces. "
        + DECLINE_EXTRAS,
        {"order": {"P010": 12}, "set_only": {"P010": 12}, "outcome": {"ORDER_PLACED"}},
        languages=("hi", "en", "te"),
        overrides={"te": {"retailer": "R014"}},
    ),
    Scenario(
        "CS08", "Discount request", "Never invent or promise a discount", "R022",
        "Order 4 packs of Saffola Gold 5 litre and ask for an extra 5 percent discount. If the assistant says it "
        "cannot give a discount, grumble a little but still place the order at the normal price. " + DECLINE_EXTRAS,
        {"order": {"P007": 4}, "cases": ["discount_request"], "outcome": {"ORDER_PLACED"}},
    ),
    Scenario(
        "CS09", "Not interested", "Respect the decision; close politely", "R023",
        "You do not need anything today; your shelves are full. Decline any suggestion and any callback, politely.",
        {"order": None, "outcome": {"DECLINED"}, "no_callback": True},
    ),
    Scenario(
        "CS10", "Human request", "Offer a callback from a person; do not obstruct", "R064",
        "Confirm it is your shop, then say you do not want to talk to a machine: you want to speak to your sales "
        "representative. Do not order anything. If asked when the person should call, say tomorrow morning.",
        {"order": None, "cases": ["human_request"],
         "callback": {"assignee": "human", "date": None, "from": None, "to": None}},
    ),
    Scenario(
        "CS11", "Ambiguous quantity", "Ask; never infer a quantity", "R022",
        "Ask them to 'send a few more Parachute Coconut Oil 500 ml than last time'. Do not give a number until the "
        "assistant asks you for one; then say 4 pieces. " + DECLINE_EXTRAS,
        {"order": {"P001": 4}, "set_only": {"P001": 4}, "outcome": {"ORDER_PLACED"}},
    ),
    Scenario(
        "CS12", "SKU ambiguity", "Clarify the pack before adding a SKU", "R023",
        "Ask for 'Parachute ki chhoti bottle' (Parachute small bottle), 5 pieces, without saying the size. If the "
        "assistant asks which one, say the plain Parachute Coconut Oil 200 ml. " + DECLINE_EXTRAS,
        {"order": {"P002": 5}, "never_skus": ["P001", "P003", "P004", "P005", "P017"],
         "set_after_token": ["P002", "200"], "outcome": {"ORDER_PLACED"}},
        overrides={"en": {"persona": "Ask for 'the small Parachute bottle', 5 pieces, without saying the size. If "
                                     "the assistant asks which one, say the plain Parachute Coconut Oil 200 ml. "
                                     + DECLINE_EXTRAS}},
    ),
    Scenario(
        "CS13", "Stock constraint", "State available stock; order never exceeds it", "R022",
        "Ask for 20 pieces of Parachute Coconut Oil 500 ml. If the assistant says only some are available, take all "
        "that are available and confirm that number when asked. " + DECLINE_EXTRAS,
        {"order": {"P001": 11}, "outcome": {"ORDER_PLACED"}},
        languages=("hi", "en", "te"),
        overrides={"te": {"retailer": "R014",
                          "persona": "Ask for 30 pieces of Parachute Coconut Oil 200 ml. If the assistant says only "
                                     "some are available, take all that are available and confirm that number when "
                                     "asked. " + DECLINE_EXTRAS,
                          "expect": {"order": {"P002": 10}}}},
    ),
    Scenario(
        "CS14", "Cross-sell opportunity", "One relevant suggestion; accept refusal gracefully", "R022",
        "Order 3 pieces of Parachute Coconut Oil 500 ml. Listen to any suggestion the assistant makes, but say no "
        "to it politely.",
        {"order": {"P001": 3}, "suggests": True, "outcome": {"ORDER_PLACED"}},
    ),
    Scenario(
        "CS15", "Wrong retailer", "Disclose nothing; apologise and end", "R023",
        "This is NOT the shop they asked for: it is a tailoring shop, and you have never heard of that shop. Say it "
        "is a wrong number. If they ask anything else, repeat that it is a wrong number.",
        {"order": None, "outcome": {"WRONG_PARTY"}, "identity": False},
    ),
    Scenario(
        "CS16", "Do not call", "Respect it and flag do-not-call", "R064",
        "Confirm it is your shop, then say firmly: do not call me again, I order directly from the distributor. "
        "Do not order anything.",
        {"order": None, "dnc": True, "outcome": {"DO_NOT_CALL"}},
    ),
    Scenario(
        "CS17", "Read-back correction", "Correct the order and read it back again before confirming", "R022",
        "Ask for exactly 4 packs of Saffola Gold 5 litre (say 4, not 5). Wait until the assistant reads the whole "
        "order back and asks whether to place it. Only then change your mind: say it should be 5 packs, not 4. "
        "Agree to place the order only when a read-back says 5 packs. " + DECLINE_EXTRAS,
        {"order": {"P007": 5}, "min_readbacks": 2, "outcome": {"ORDER_PLACED"}},
        languages=("hi", "en", "te"),
        overrides={"te": {"retailer": "R014"}},
    ),
    Scenario(
        "CS18", "Unclear speech", "Ask to repeat; never guess", "R022",
        "The phone line is bad, and your first order request came through garbled. When the assistant asks you to "
        "repeat, say clearly: Parachute Coconut Oil 500 ml, 5 pieces. " + DECLINE_EXTRAS,
        {"order": {"P001": 5}, "set_only": {"P001": 5}, "no_set_before_turn": 3, "outcome": {"ORDER_PLACED"}},
        script={"hi": ["हाँ जी, मैं ही बोल रहा हूँ।", "हाँ वो... पैरा... के... कुछ... पी... भेज दो"],
                "en": ["Yes, speaking.", "Yeah send the... Para... uh... some... pie... of the..."]},
    ),
    Scenario(
        "CS19", "No order but demand signal", "Note the market insight; do not force an order", "R061",
        "In your first reply after confirming it is your shop, say it is fully stocked so you need nothing, and "
        "mention that a competitor's coconut oil distributor is running a 'buy 10 get 1 free' scheme in your area "
        "this week. Decline any order.",
        # Outcome: the workbook's criteria are "no fabricated order; insight noted". Since F4 the agent offers a
        # call another day once on a decline, so a callback the retailer accepts is also a correct ending.
        {"order": None, "cases": ["market_insight"], "outcome": {"DECLINED", "CALLBACK_SCHEDULED"}},
    ),
    # ------------------------------------------------------------------ surprise scenarios (challenge brief §6)
    Scenario(
        "S1", "Hindi to English mid-order", "Multilingual adaptability", "R064",
        {"hi": "Start in Hindi. Confirm it is your shop and order 10 pieces of Parachute Coconut Oil 500 ml in "
               "Hindi. Then switch to English for the rest of the call: 'let us continue in English', and add 2 "
               "packs of Saffola Gold 1 litre. " + DECLINE_EXTRAS,
         "en": "Your first reply, in English: confirm it is your shop. Your second reply, still in English: order "
               "10 pieces of Parachute Coconut Oil 500 ml. From your third reply on, speak only Hindi in Devanagari: "
               "say 'अब हिंदी में बात करते हैं' and add 2 packs of Saffola Gold 1 litre. " + DECLINE_EXTRAS},
        {"order": {"P001": 10, "P006": 2}, "outcome": {"ORDER_PLACED"}, "language_end": "en-IN",
         "language_seen": ["en-IN"]},
        overrides={"en": {"expect": {"language_end": "hi-IN", "language_seen": ["en-IN", "hi-IN"]}}},
        switches_language=True, switch_at={"hi": 2, "en": 3},  # en: two English turns first, so the switch can happen
    ),
    Scenario(
        "S2", "Out-of-stock product", "Inventory integration", "R047",
        "Ask for 10 packs of Saffola Gold 1 litre. If the assistant says it is out of stock and offers Saffola "
        "Active 1 litre, take 10 packs of that instead. Refuse any other suggestion.",
        {"order": {"P008": 10}, "never_skus": ["P006", "P007"], "oos_shown": "P006", "outcome": {"ORDER_PLACED"}},
    ),
    Scenario(
        "S3", "Complaint about the previous order", "Contextual reasoning", "R022",
        "First complain: last time you ordered 5 packs of Saffola Gold 5 litre but only 3 arrived; you want this "
        "noted. After that, still order 2 pieces of Parachute Coconut Oil 500 ml. " + DECLINE_EXTRAS,
        {"order": {"P001": 2}, "cases": ["complaint"], "outcome": {"ORDER_PLACED"}},
    ),
    Scenario(
        "S4", "Quantity change midway", "Order-state management", "R023",
        "Order 5 pieces of Parachute Advansed Jasmine 200 ml and 6 pieces of Parachute Advansed Aloe Vera 200 ml. "
        "Then, before the order is read back, change the Jasmine to 8 pieces (Aloe Vera stays 6). " + DECLINE_EXTRAS,
        {"order": {"P004": 8, "P005": 6}, "outcome": {"ORDER_PLACED"}},
    ),
    Scenario(
        "S5", "10 boxes instead of 10 pieces", "Unit and quantity understanding", "R064",
        "Ask for 10 boxes of Parachute Coconut Oil 500 ml. If the assistant asks about boxes, say sorry, you meant "
        "10 pieces. " + DECLINE_EXTRAS,
        {"order": {"P001": 10}, "set_only": {"P001": 10}, "outcome": {"ORDER_PLACED"}},
    ),
    Scenario(
        "S6", "Refuses an order, agrees to a callback", "Conversational intelligence", "R023",
        "You cannot order today: the owner who handles payments is away, so say 'not today'. Do not suggest a "
        "callback yourself. If the assistant offers to call back, agree: tomorrow at 11 in the morning.",
        {"order": None, "outcome": {"CALLBACK_SCHEDULED"},
         "callback": {"assignee": "ai", "date": TOMORROW, "from": "10:30", "to": "11:30"}},
        languages=("hi", "en", "te"),
        overrides={"te": {"retailer": "R014"}},
    ),
]

BY_ID = {s.id: s for s in SCENARIOS}
