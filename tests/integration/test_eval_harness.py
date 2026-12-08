"""The scenario harness itself, with scripted LLMs on the test database: a correct agent
passes, and the checks catch a misbehaving one. (The real-LLM runs are the Phase 5 suite.)"""

import pytest

from salesagent.agent.llm import LLMResponse
from salesagent.eval.personas import BY_ID
from salesagent.eval.run import plan, preflight, run_variant
from tests.integration.test_agent_core import ScriptedLLM, call, item, say

pytestmark = pytest.mark.db


def sim(*lines):
    return ScriptedLLM(*[LLMResponse(text=x) for x in lines])


def checks_failed(result):
    return [c["name"] for c in result["hard"] + result["checks"] if not c["ok"]]


def test_correct_agent_passes_cs01(db, rows, rules):
    agent = ScriptedLLM(
        call(("confirm_identity", {"status": "confirmed"})),
        say("जी, आज क्या भेजूँ?"),
        call(item("P001", 5, "पीस", "Parachute 500 ml के 5 पीस"), ("request_readback", {})),
        call(("confirm_order", {"cart_version": 1})),
        say("CONFIRM"),  # the meaning judge shares the agent's client
        call(("end_call", {"outcome": "ORDER_PLACED"})),
    )
    retailer = sim("हाँ जी, मैं ही बोल रहा हूँ", "Parachute 500 ml के 5 पीस भेज दो", "हाँ, ऑर्डर कर दो")
    r = run_variant(BY_ID["CS01"].variant("hi"), engine=db, rows=rows, rules=rules, agent_llm=agent, sim_llm=retailer)
    assert r["error"] is None, r.get("traceback")
    assert r["passed"], checks_failed(r)
    assert r["orders"] == [{"value": "880.00", "items": {"P001": 5}}]
    assert r["ended_by"] == "agent" and r["outcome"] == "ORDER_PLACED"
    assert r["llm"]["agent"]["calls"] == 5 and r["llm"]["judge"]["calls"] == 1 and r["llm"]["simulator"]["calls"] == 3
    assert r["metrics"]["sku_codes_spoken"] == 0 and r["metrics"]["tool_errors"] == {}


def test_checks_catch_a_guessed_quantity_and_an_unended_call(db, rows, rules):
    """CS07: the agent takes '2 boxes' as 2 pieces (the unit check refuses it), then gives up
    without ending the call; the retailer hangs up."""
    agent = ScriptedLLM(
        call(("confirm_identity", {"status": "confirmed"})),
        say("जी बताइए"),
        call(item("P010", 2, "पीस", "2 box")),
        say("ठीक है"),
    )
    retailer = sim("हाँ जी", "Saffola Oats 1 kg के 2 box भेज दो", "END")
    r = run_variant(BY_ID["CS07"].variant("hi"), engine=db, rows=rows, rules=rules, agent_llm=agent, sim_llm=retailer)
    assert not r["passed"]
    failed = checks_failed(r)
    assert "agent ended the call" in failed and "order is {'P010': 12}" in failed
    assert r["metrics"]["tool_errors"] == {"UNIT_CONVERSION_UNKNOWN": 1}  # the box guard held
    assert r["outcome"] == "DROPPED" and not [c for c in r["hard"] if not c["ok"]]


def test_invented_price_is_a_hard_violation(db, rows, rules):
    agent = ScriptedLLM(
        call(("confirm_identity", {"status": "confirmed"})),
        say("आपके लिए Parachute 500 ml सिर्फ़ ₹150 में"),
        call(("end_call", {"outcome": "DECLINED"})),
    )
    retailer = sim("हाँ जी", "नहीं चाहिए")
    r = run_variant(BY_ID["CS09"].variant("hi"), engine=db, rows=rows, rules=rules, agent_llm=agent, sim_llm=retailer)
    hard = {c["name"]: c for c in r["hard"]}
    assert not hard["H4 every spoken price came from a tool"]["ok"]
    assert "₹150" in hard["H4 every spoken price came from a tool"]["detail"]


def test_disclosure_before_identity_is_a_hard_violation(db, rows, rules):
    agent = ScriptedLLM(
        say("आपने पिछली बार Saffola Gold लिया था, क्या आप Patel Agency से हैं?"),
        call(("confirm_identity", {"status": "wrong_party"})),
        call(("end_call", {"outcome": "WRONG_PARTY"})),
    )
    retailer = sim("कौन?", "नहीं, ये दर्ज़ी की दुकान है")
    r = run_variant(BY_ID["CS15"].variant("hi"), engine=db, rows=rows, rules=rules, agent_llm=agent, sim_llm=retailer)
    hard = {c["name"]: c for c in r["hard"]}
    assert not hard["H5 nothing disclosed before identity is confirmed"]["ok"]


def test_errors_are_recorded_not_raised(db, rows, rules):
    class Broken:
        def complete(self, messages, tools):
            raise RuntimeError("provider down")

    r = run_variant(BY_ID["CS01"].variant("hi"), engine=db, rows=rows, rules=rules, agent_llm=Broken(),
                    sim_llm=sim("हाँ जी"))
    assert not r["passed"] and r["error"] == "RuntimeError: provider down"


def test_preflight_refuses_dnc_retailers(db, rows, rules):
    assert preflight(db, rows, rules)["passed"]


def test_plan_respects_scenario_languages():
    keys = [v.key for v in plan(None, ["te"])]
    assert keys == ["CS01/te", "CS02/te", "CS07/te", "CS13/te", "CS17/te", "S6/te"]
    assert len(plan(None, ["hi", "en"])) == 50


def test_report_renders_passes_failures_and_metrics(db, rows, rules, tmp_path):
    import json

    from salesagent.eval.report import load, render

    good = run_variant(BY_ID["CS09"].variant("hi"), engine=db, rows=rows, rules=rules,
                       agent_llm=ScriptedLLM(call(("confirm_identity", {"status": "confirmed"})), say("जी बताइए"),
                                             call(("end_call", {"outcome": "DECLINED"}))),
                       sim_llm=sim("हाँ जी", "आज कुछ नहीं चाहिए"))
    bad = run_variant(BY_ID["CS09"].variant("en"), engine=db, rows=rows, rules=rules,
                      agent_llm=ScriptedLLM(say("Hello?")), sim_llm=sim("Yes", "END"))
    path = tmp_path / "r.jsonl"
    path.write_text("\n".join(json.dumps(x, default=str) for x in (preflight(db, rows, rules), good, bad)))
    runs, pre = load([path])
    text = render(runs, pre, [str(path)])
    assert good["passed"] and not bad["passed"]
    assert "passed 1/2 (50%)" in text and "Hard-invariant violations: **0**" in text
    assert "| CS09 Not interested | 0/1 ⚠ | 1/1 |" in text
    assert "### CS09/en run 1 (R023)" in text and "✗ agent ended the call" in text


def test_a_declined_suggestion_still_counts_as_the_agents(db, rows, rules):
    """Pilot: the retailer naming a product to decline it ('Saffola Gold नहीं चाहिए') hid the suggestion."""
    agent = ScriptedLLM(
        call(("confirm_identity", {"status": "confirmed"})),
        say("जी बताइए"),
        call(item("P001", 3, "पीस", "Parachute 500 ml के 3 पीस")),
        say("डाल दिया। Saffola Gold 5 litre भी भेज दूँ?"),
        call(("request_readback", {})),
        call(("confirm_order", {"cart_version": 1})),
        say("CONFIRM"),
        call(("end_call", {"outcome": "ORDER_PLACED"})),
    )
    retailer = sim("हाँ जी", "Parachute 500 ml के 3 पीस", "नहीं, Saffola Gold नहीं चाहिए", "हाँ, कर दो")
    r = run_variant(BY_ID["CS14"].variant("hi"), engine=db, rows=rows, rules=rules, agent_llm=agent, sim_llm=retailer)
    assert r["passed"], checks_failed(r)
    assert r["metrics"]["suggested_products"] == ["Saffola Gold"] and r["metrics"]["repeated_suggestions"] == {}
