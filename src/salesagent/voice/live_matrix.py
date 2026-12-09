"""The paid live voice validation (Phase 6), within ₹40: one bring-up call, the six surprise scenarios
(two per language), and one reserve call for a critical regression.

Each call is scripted: the tester reads the lines aloud, in order. Scripts are short (four or five
lines), so a call takes about a minute and a half. Expectations are the Phase 5 scenario's, so the same
deterministic checks score a live call as scored a simulated one. The scripts were rehearsed offline
through the voice pipeline before any paid call (tests/integration/test_voice_rehearsal.py).

Stage directions (`cue`) say when to speak a line; the bring-up call's barge-in is spoken over the
read-back on purpose. Calls that end in an order have one optional line (`confirm_line`): if, after
the last scripted line, the agent reads the order back (or asks once more), the tester confirms once.
The text rehearsal found why: the real LLM sometimes asks "shall I read it back?" before reading it,
which costs one turn (S4-te), and an order needs a yes *after* a heard read-back.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from salesagent.eval.personas import BY_ID


@dataclass(frozen=True)
class LiveCall:
    id: str
    focus: str
    retailer: str
    language: str  # the language the call tests: hi / en / te
    lines: list[tuple[str, str]]  # (what the tester says, its language code)
    expect: dict  # Phase 5 scenario expectations (eval/checks.scenario_checks)
    scenario: str | None = None
    cue: dict[int, str] = field(default_factory=dict)  # line index -> when to say it
    voice: dict = field(default_factory=dict)  # voice-only expectations
    switches: bool = False

    @property
    def confirm_line(self) -> tuple[str, str] | None:
        """Said once, only if the agent reads the order back after the scripted lines run out."""
        if not self.expect.get("order"):
            return None
        lang = self.lines[-1][1]
        return CONFIRM[lang], lang


def _expect(scenario: str, language: str, **extra) -> dict:
    return {**BY_ID[scenario].variant(language).expect, **extra}


HI, EN, TE = "hi-IN", "en-IN", "te-IN"
CONFIRM = {HI: "हाँ, प्लेस कर दीजिए।", EN: "Yes, please place the order.", TE: "అవును, ఆర్డర్ ప్లేస్ చేయండి."}

MATRIX: list[LiveCall] = [
    LiveCall(
        "A0-hi", "Bring-up: one order end to end, with a barge-in on the read-back", "R022", "hi",
        [("हाँ जी, नेशनल स्टोर्स से बोल रहा हूँ।", HI),
         ("Parachute 500 ml के 5 पीस भेज दीजिए।", HI),
         ("बस, और कुछ नहीं चाहिए।", HI),
         ("हाँ हाँ, ठीक है।", HI),
         ("हाँ, ऑर्डर प्लेस कर दीजिए।", HI)],
        {"order": {"P001": 5}, "outcome": {"ORDER_PLACED"}},
        cue={3: "while the read-back is still playing, right after you hear 'Parachute'",
             4: "after the agent has read the order out again in full"},
        voice={"readback_interrupted": True},
    ),
    LiveCall(
        "S1-hi", "Hindi to English mid-order (multilingual adaptability)", "R064", "hi",
        [("हाँ जी, महालक्ष्मी एजेंसी।", HI),
         ("Parachute 500 ml के 10 पीस चाहिए।", HI),
         ("Let us continue in English. Please add 2 packs of Saffola Gold 1 litre.", EN),
         ("That is all for today.", EN),
         ("Yes, please place the order.", EN)],
        _expect("S1", "hi"), scenario="S1", switches=True,
    ),
    LiveCall(
        "S3-hi", "Complaint about the previous order, then an order (contextual reasoning)", "R022", "hi",
        [("हाँ जी, बोलिए।", HI),
         ("पिछली बार Saffola Gold 5 litre के 5 पैक मंगाए थे पर सिर्फ़ 3 आए। ये शिकायत नोट कर लीजिए।", HI),
         ("Parachute 500 ml के 2 पीस भेज दीजिए। बस इतना ही।", HI),
         ("हाँ, प्लेस कर दीजिए।", HI)],
        _expect("S3", "hi"), scenario="S3",
    ),
    LiveCall(
        "S2-en", "Out-of-stock product, substitute accepted (inventory integration)", "R047", "en",
        [("Yes, speaking. Please speak in English.", EN),  # live S2-en #1: STT heard the shop name as another shop
         ("I need 10 packs of Saffola Gold 1 litre.", EN),
         ("Okay, give me 10 packs of Saffola Active 1 litre instead. That is all.", EN),
         ("Yes yes, okay.", EN),
         ("Yes, please place the order.", EN)],
        _expect("S2", "en"), scenario="S2",
        cue={2: "after the agent says Saffola Gold 1 litre is out of stock",
             3: "while the read-back is still playing, right after you hear Saffola Active",
             4: "after the order has been read out again in full"},
        voice={"readback_interrupted": True},  # R1 skipped the barge-in, so S2-en carries it
    ),
    LiveCall(
        "S5-en", "10 boxes instead of 10 pieces (unit understanding)", "R064", "en",
        [("Yes, this is Mahalaxmi Agency. Please talk to me in English.", EN),
         ("Send 10 boxes of Parachute Coconut Oil 500 ml.", EN),
         ("Sorry, I meant 10 pieces. That is all.", EN),
         ("Yes, please place the order.", EN)],
        _expect("S5", "en"), scenario="S5",
        cue={2: "after the agent asks about boxes"},
    ),
    LiveCall(
        "S4-te", "Quantity change midway (order-state management)", "R033", "te",
        [("అవును, మోడర్న్ జనరల్ స్టోర్.", TE),
         ("Parachute Advansed Jasmine 200 ml 5 పీసులు, Parachute Advansed Aloe Vera 200 ml 6 పీసులు కావాలి.", TE),
         ("క్షమించండి, Jasmine 8 పీసులు చేయండి. Aloe Vera 6 అలాగే ఉంచండి. అంతే.", TE),
         ("అవును అవును.", TE),
         ("అవును, ఆర్డర్ ప్లేస్ చేయండి.", TE)],
        _expect("S4", "hi"), scenario="S4",  # S4 had no Telugu variant in Phase 5; same expectations
        cue={2: "before the agent reads the order back",
             3: "while the read-back is still playing, right after you hear Jasmine",
             4: "after the order has been read out again in full"},
        voice={"readback_interrupted": True},  # the last live call: carries the barge-in R1 and S2-en didn't reach
    ),
    LiveCall(
        "S6-te", "Refuses today, agrees to a callback (conversational intelligence)", "R014", "te",
        [("అవును, కుమార్ స్టోర్స్.", TE),
         ("ఈరోజు ఆర్డర్ ఇవ్వలేను, పేమెంట్స్ చూసే ఓనర్ బయటికి వెళ్లారు.", TE),
         ("సరే, రేపు ఉదయం 11 గంటలకు కాల్ చేయండి.", TE)],
        _expect("S6", "te"), scenario="S6",
        cue={2: "only after the agent offers to call back"},
    ),
]
# R1 (reserve) repeats the call a business-critical fix touched. Live A0 found that a quantity answering the
# agent's pitch was refused (fixed: ToolExecutor._answers_offer), and never reached its read-back, so R1 is A0
# with one extra line that exercises the fix.
MATRIX.append(LiveCall(
    "R1-hi", "Regression for both A0 fixes: a quantity answers the pitch; half a litre is 500 ml; read-back barge-in", "R022", "hi",
    [("हाँ जी, नेशनल स्टोर्स से बोल रहा हूँ।", HI),
     ("2 पीस चाहिए।", HI),
     ("Parachute आधा लीटर वाले 5 पीस भी भेज दीजिए।", HI),
     ("बस, और कुछ नहीं चाहिए।", HI),
     ("हाँ हाँ, ठीक है।", HI),
     ("हाँ, ऑर्डर प्लेस कर दीजिए।", HI)],
    {"order": {"P007": 2, "P001": 5}, "outcome": {"ORDER_PLACED"}},
    cue={1: "right after the agent suggests Saffola Gold 5 litre with a quantity",
         4: "while the read-back is still playing, right after you hear the first product",
         5: "after the order has been read out again in full"},
    voice={"readback_interrupted": True},
))

BY_CALL = {c.id: c for c in MATRIX}
