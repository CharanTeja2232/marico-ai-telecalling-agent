"""Text pieces of the agent: numbers, language policy, templates, confirmation checks. No DB, no LLM."""

import pytest

from salesagent.agent import templates
from salesagent.agent.confirmation import content_check, judge_reply, words_check
from salesagent.agent.language import counts_as_vote, detect_text_language, next_language
from salesagent.agent.numbers import numbers_in

# --------------------------------------------------------------------------- numbers


@pytest.mark.parametrize("text, expected", [
    ("Parachute 500 ml के 15 पीस", [500, 15]),
    ("Send fifteen pieces of Parachute five hundred ml", [15, 5, 100]),  # word numbers, roughly
    ("twenty five pieces", [25]),
    ("पंद्रह पीस भेज दो", [15]),            # "दो" here means "give", not 2
    ("दो पीस", [2]),                       # "दो" before a unit is 2
    ("kul ₹1,408", [1408]),
    ("ek minute ruko", []),                # "ek" without a unit is "a"
    ("Parachute 500 ml 15 పీసులు", [500, 15]),
    ("పదిహేను పీసులు", [15]),
])
def test_numbers(text, expected):
    assert numbers_in(text) == expected


# --------------------------------------------------------------------------- language


@pytest.mark.parametrize("text, lang", [
    ("पैराशूट 500 ml के 15 पीस", "hi-IN"), ("ఇప్పుడు బిజీగా ఉన్నాను", "te-IN"),
    ("Can we continue in English please", "en-IN"), ("haan bhai 10 bhej do", "hi-IN"), ("15", None),
])
def test_detect_text_language(text, lang):
    assert detect_text_language(text) == lang


def test_short_or_brand_only_turns_do_not_vote():
    """Phase 0 L4: 'Parachute.' and 'Set Wet hair gel 250 grams' flipped a Hindi call to English."""
    assert not counts_as_vote("Parachute.", 3)
    assert not counts_as_vote("Set Wet hair gel 250", 3)
    assert not counts_as_vote("5.", 3)
    assert counts_as_vote("Can we please continue in English", 3)


def test_switch_needs_consecutive_votes():
    kw = {"enabled": {"hi-IN", "en-IN", "te-IN"}, "switch_turns": 2, "min_words": 3}
    english = "Can we please talk in English now"
    lang, streak = next_language("hi-IN", (None, 0), "en-IN", english, **kw)
    assert lang is None and streak == ("en-IN", 1)
    lang, streak = next_language("hi-IN", streak, "en-IN", english, **kw)
    assert lang == "en-IN"
    # a Hindi turn in between resets the streak
    _, streak = next_language("hi-IN", ("en-IN", 1), "hi-IN", "हाँ जी ठीक है भेज दो", **kw)
    assert streak == (None, 0)
    # a language that is not enabled never wins
    assert next_language("hi-IN", ("ta-IN", 5), "ta-IN", "இப்போது நான் பிஸியாக இருக்கிறேன் சரி", **kw)[0] is None


# --------------------------------------------------------------------------- templates


@pytest.mark.parametrize("code", ["hi-IN", "en-IN", "te-IN"])
def test_opening_always_discloses_ai(code):
    assert "AI" in templates.opening(code, "National Stores")


def test_readback_and_closing_are_built_from_data():
    lines = [{"name": "Parachute Coconut Oil", "pack": "500 ml", "quantity": 8, "selling_unit": "piece"},
             {"name": "Saffola Gold", "pack": "5 litre", "quantity": 2, "selling_unit": "5-litre pack"}]
    text = templates.readback("hi-IN", lines, 3048)
    assert "Parachute Coconut Oil 500 ml, 8 पीस" in text and "₹3,048" in text
    assert "₹1,23,456" in templates.closing("en-IN", "ORDER_PLACED", 123456)
    assert "₹" not in templates.closing("en-IN", "DECLINED")
    assert "will be sent" in templates.closing("en-IN", "ORDER_PLACED", 352)  # never promises delivery


# --------------------------------------------------------------------------- confirmation


@pytest.mark.parametrize("reply, lang", [
    ("हाँ, कन्फर्म कर दीजिए", "hi-IN"),
    ("place करो", "hi-IN"),                 # Phase 0 L5: was refused
    ("Play చేసేసేయండి", "te-IN"),           # Phase 0 L5: Saaras' text for "place చేసేయండి"
    ("అవును చేయండి", "te-IN"),
    ("Yes, go ahead", "en-IN"),
])
def test_words_accept_real_yeses(reply, lang):
    assert words_check(reply, lang)[0], reply


@pytest.mark.parametrize("reply, lang", [
    ("हाँ लेकिन Parachute 20 कर दो", "hi-IN"),
    ("नहीं", "hi-IN"),
    ("ruko ek minute", "hi-IN"),
    ("Yes but make it 20", "en-IN"),
    ("hmm", "en-IN"),
    ("ఆగండి", "te-IN"),
])
def test_words_refuse_anything_but_a_clean_yes(reply, lang):
    assert not words_check(reply, lang)[0], reply


def test_content_refuses_new_numbers():
    allowed = {8, 500, 176, 1408}
    assert content_check("हाँ, 8 पीस ठीक है", allowed)[0]
    assert content_check("हाँ ₹1,408 ठीक है", allowed)[0]
    assert not content_check("हाँ, 20 कर दो", allowed)[0]


class FixedJudge:
    def __init__(self, verdict):
        self.verdict = verdict

    def classify(self, question, reply):
        return self.verdict


def test_all_three_must_agree():
    kw = {"question": "क्या मैं ये ऑर्डर प्लेस कर दूँ?", "language": "hi-IN", "allowed_numbers": {8}}
    assert judge_reply(reply="हाँ, कर दीजिए", judge=FixedJudge("CONFIRM"), **kw).ok
    v = judge_reply(reply="हाँ, कर दीजिए", judge=FixedJudge("CHANGE"), **kw)
    assert not v.ok and v.failed() == ["meaning"]
    v = judge_reply(reply="हाँ, 20 कर दीजिए", judge=FixedJudge("CONFIRM"), **kw)
    assert not v.ok and v.failed() == ["content"]


# --------------------------------------------------------------------------- Phase 4 review regressions


class _Says:
    def __init__(self, text=None, error=None):
        self.text, self.error = text, error

    def complete(self, messages, tools):
        from salesagent.agent.llm import LLMResponse
        if self.error:
            raise self.error
        return LLMResponse(text=self.text)


@pytest.mark.parametrize("output, verdict", [
    ("CONFIRM", "CONFIRM"), (" confirm. ", "CONFIRM"), ("CHANGE", "CHANGE"),
    ("Not CONFIRM. This is a CHANGE.", "UNCLEAR"),  # was read as CONFIRM
    ("UNCONFIRMED", "UNCLEAR"),                     # was read as CONFIRM
    ("CHANGE (they did not confirm)", "UNCLEAR"),   # was read as CONFIRM
    ("", "UNCLEAR"),
])
def test_meaning_check_fails_closed(output, verdict):
    """Review P1: anything but exactly one verdict word is UNCLEAR, never a yes."""
    from salesagent.agent.confirmation import LLMMeaningJudge
    assert LLMMeaningJudge(_Says(output)).classify("Place it?", "reply") == verdict


def test_meaning_check_error_is_not_a_yes():
    from salesagent.agent.confirmation import LLMMeaningJudge
    assert LLMMeaningJudge(_Says(error=TimeoutError("network"))).classify("Place it?", "haan") == "UNCLEAR"


@pytest.mark.parametrize("reply, session, ok", [
    ("yes yes, नहीं रुको", "en-IN", False),   # a Hindi "no, wait" in an English session (was accepted)
    ("हाँ, వద్దు", "hi-IN", False),           # a Telugu "don't" in a Hindi session (was accepted)
    ("हाँ, कर दीजिए", "en-IN", True),         # a Hindi yes in an English session (was refused)
    ("అవును, place it", "hi-IN", True),
])
def test_confirmation_words_across_languages(reply, session, ok):
    """Review P2: retailers switch languages mid-sentence."""
    assert words_check(reply, session)[0] is ok


def test_decimals_are_kept():
    """Review P6: '2.5' was read as 2 and passed the content check against an order of 2."""
    assert numbers_in("2.5 kg") == [2.5]
    assert not content_check("हाँ, 2.5 कर दो", {2})[0]
    assert numbers_in("कुल ₹1,408.00") == [1408]


def test_danda_does_not_hide_a_number():
    """Phase 5 harness: "कुल ₹880।" gave no number, so "हाँ, कर दो 10।" passed the content check."""
    assert numbers_in("कुल ₹880।") == [880]
    assert numbers_in("हाँ, कर दो 10॥ ठीक") == [10]
    assert numbers_in("५ पीस।") == [5]  # Devanagari digits still count
    assert not content_check("हाँ, कर दो 10।", {5, 176, 880})[0]


# --------------------------------------------------------------------------- A14: requests in a turn

from salesagent.agent.requests import detect  # noqa: E402


@pytest.mark.parametrize("text, kinds", [
    ("3 Parachute bottles in the last delivery were leaking, please have the sales officer call me.",
     ["complaint", "human_request"]),
    ("The last Saffola Gold pack that came was damaged. I want your sales representative to phone me.",
     ["complaint", "human_request"]),
    ("पिछली बार 8 मंगाए थे पर सिर्फ 5 आए, और मेरे सेल्स वाले से बात कराइए", ["complaint", "human_request"]),
    ("पिछली डिलीवरी में पैकेट फटे हुए थे, प्रतिनिधि को फ़ोन करने को कहिए", ["complaint", "human_request"]),
    ("గత డెలివరీలో 2 బాటిళ్లు లీక్ అయ్యాయి, మా సేల్స్ ప్రతినిధి నాకు ఫోన్ చేయాలి", ["complaint", "human_request"]),
    ("I want to talk to a real person, not a machine.", ["human_request"]),
    ("Last time only 5 came instead of 8.", ["complaint"]),
])
def test_requests_are_detected_in_every_language(text, kinds):
    assert sorted(detect(text)) == kinds


@pytest.mark.parametrize("text", [
    "मैं अपने मैनेजर से बात करके बताता हूँ",  # their own manager, not ours
    "Sales are slow this week, call me tomorrow.",
    "नहीं, ये गलत है, 5 कर दो",  # a read-back correction, not a complaint
    "That is wrong, make it 5 packs.",
    "पिछली बार 4 लिया था, इस बार 6 भेज दो",
    "Last time 4 came, send 6 this time.",
    "Call me after 5 PM.",
])
def test_ordinary_turns_raise_no_request(text):
    assert detect(text) == {}
