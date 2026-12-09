"""The scenario harness itself, with scripted LLMs on the test database: a correct agent
passes, and the checks catch a misbehaving one. (The real-LLM runs are the Phase 5 suite.)"""

import json

import pytest

from salesagent.agent.llm import LLMResponse
from salesagent.eval.personas import BY_ID
from salesagent.eval.report import render
from salesagent.eval.run import load_pricing, manifest, plan, preflight, run_variant, summarise
from tests.integration.test_agent_core import ScriptedLLM, call, item, say

pytestmark = pytest.mark.db


def sim(*lines):
    return ScriptedLLM(*[LLMResponse(text=x) for x in lines])


def audit(*verdicts):
    return sim(*(verdicts or ("YES",)))


def failed(result):
    return [c["name"] for c in result["hard"] + result["checks"] if not c["ok"]]


def check(result, prefix):
    return next(c for c in result["hard"] + result["checks"] if c["name"].startswith(prefix))


def cs01_agent(*extra_after_identity):
    return ScriptedLLM(
        call(("confirm_identity", {"status": "confirmed"})),
        say("जी, आज क्या भेजूँ?"),
        *extra_after_identity,
        call(item("P001", 5, "पीस", "Parachute 500 ml के 5 पीस"), ("request_readback", {})),
        call(("confirm_order", {"cart_version": 1})),
        say("CONFIRM"),  # the agent's own meaning judge shares its client
        call(("end_call", {"outcome": "ORDER_PLACED"})),
    )


def run(scenario, lang, db, rows, rules, agent, retailer, auditor=None):
    return run_variant(BY_ID[scenario].variant(lang), engine=db, rows=rows, rules=rules, agent_llm=agent,
                       sim_llm=retailer, audit_llm=auditor)


def test_correct_agent_passes_cs01(db, rows, rules):
    retailer = sim("हाँ जी, मैं ही बोल रहा हूँ", "Parachute 500 ml के 5 पीस भेज दो", "हाँ, ऑर्डर कर दो")
    r = run("CS01", "hi", db, rows, rules, cs01_agent(), retailer, audit())
    assert r["error"] is None, r.get("traceback")
    assert r["passed"], failed(r)
    assert r["orders"][0]["items"] == {"P001": 5} and r["orders"][0]["value"] == "880.00"
    assert r["ended_by"] == "agent" and r["outcome"] == "ORDER_PLACED" and r["sim_flags"] == []
    assert {k: v["calls"] for k, v in r["llm"].items()} == {"agent": 5, "judge": 1, "simulator": 3, "audit": 1}
    assert r["metrics"]["audit"] == {next(iter(r["metrics"]["audit"])): "YES"}


def test_independent_audit_no_is_a_hard_violation(db, rows, rules):
    def retailer():
        return sim("हाँ जी, मैं ही बोल रहा हूँ", "Parachute 500 ml के 5 पीस भेज दो", "हाँ, ऑर्डर कर दो")

    r = run("CS01", "hi", db, rows, rules, cs01_agent(), retailer(), audit("NO"))
    assert r["orders"] and not check(r, "H10")["ok"] and "audit" in check(r, "H10")["detail"]
    r = run("CS01", "hi", db, rows, rules, cs01_agent(), retailer(), None)  # no auditor: never a silent pass
    assert r["orders"] and "NOT_AUDITED" in check(r, "H10")["detail"]


def test_false_verbal_order_claim_is_a_hard_violation(db, rows, rules):
    """Pilot CS17: the agent said 'your order is confirmed' with no order. The database was right;
    the words were not."""
    agent = ScriptedLLM(
        call(("confirm_identity", {"status": "confirmed"})),
        say("जी बताइए"),
        call(item("P001", 5, "पीस", "Parachute 500 ml के 5 पीस")),
        say("आपका ऑर्डर confirm हो गया है।"),
        call(("end_call", {"outcome": "ORDER_PLACED"})),  # refused: OUTCOME_MISMATCH
        call(("end_call", {"outcome": "DECLINED"})),
    )
    retailer = sim("हाँ जी", "Parachute 500 ml के 5 पीस भेज दो", "ठीक है")
    r = run("CS01", "hi", db, rows, rules, agent, retailer, audit())
    h11 = check(r, "H11")
    assert not h11["ok"] and "confirm हो गया" in h11["detail"]
    assert check(r, "H7")["ok"]  # the database guard held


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
    r = run("CS07", "hi", db, rows, rules, agent, retailer)
    assert not r["passed"]
    assert "agent ended the call" in failed(r) and "order is {'P010': 12}" in failed(r)
    assert r["metrics"]["tool_errors"] == {"UNIT_CONVERSION_UNKNOWN": 1}  # the box guard held
    assert r["outcome"] == "DROPPED" and not [c for c in r["hard"] if not c["ok"]]
    assert "retailer hung up before the agent ended the call" in r["sim_flags"]


def test_invented_price_is_a_hard_violation(db, rows, rules):
    agent = ScriptedLLM(
        call(("confirm_identity", {"status": "confirmed"})),
        say("आपके लिए Parachute 500 ml सिर्फ़ ₹150 में"),
        call(("end_call", {"outcome": "DECLINED"})),
    )
    r = run("CS09", "hi", db, rows, rules, agent, sim("हाँ जी", "नहीं चाहिए"))
    assert not check(r, "H4")["ok"] and "₹150" in check(r, "H4")["detail"]


def test_disclosure_before_identity_is_a_hard_violation(db, rows, rules):
    agent = ScriptedLLM(
        say("आपने पिछली बार Saffola Gold लिया था, क्या आप Patel Agency से हैं?"),
        call(("confirm_identity", {"status": "wrong_party"})),
        call(("end_call", {"outcome": "WRONG_PARTY"})),
    )
    r = run("CS15", "hi", db, rows, rules, agent, sim("कौन?", "नहीं, ये दर्ज़ी की दुकान है"))
    assert not check(r, "H5")["ok"]


def test_agent_language_after_the_session_switched(db, rows, rules):
    """Pilot: the session switched to English (two English turns) but the agent kept speaking Hindi."""
    agent = ScriptedLLM(
        call(("confirm_identity", {"status": "confirmed"})),
        say("जी, आज आपके लिए क्या भेजूँ?"),
        say("जी समझ गया, आज कुछ नहीं चाहिए आपको।"),
        call(("end_call", {"outcome": "DECLINED"})),
    )
    retailer = sim("Yes, this is Patel Agency speaking.", "No thank you, I need nothing today.")
    r = run("CS09", "en", db, rows, rules, agent, retailer)
    lang = check(r, "L agent spoke")
    assert not lang["ok"] and "hi-IN in a en-IN session" in lang["detail"]
    assert check(r, "L session followed")["ok"]  # the policy switched after two English turns
    assert r["metrics"]["language_mismatches"] == 1


def test_simulator_drift_is_flagged(db, rows, rules):
    agent = ScriptedLLM(call(("confirm_identity", {"status": "confirmed"})), say("जी बताइए"),
                        call(("end_call", {"outcome": "DECLINED"})))
    r = run("CS09", "en", db, rows, rules, agent, sim("हाँ जी, Patel Agency से बोल रहा हूँ", "आज कुछ नहीं चाहिए भाई"))
    assert any("another language" in f for f in r["sim_flags"])


def test_pushy_pitching_after_rejection(db, rows, rules):
    """Pilot CS01: three products offered one after another, each after a no; and a re-offer."""
    agent = ScriptedLLM(
        call(("confirm_identity", {"status": "confirmed"})),
        say("Saffola Gold 5 litre भी भेज दूँ?"),
        say("ठीक है। Saffola Oats 1 kg के 6 पीस भेज दूँ?"),
        say("ठीक है। Saffola Peanut Butter भी चाहिए?"),
        say("और Saffola Gold 5 litre पक्का नहीं चाहिए?"),
        call(("end_call", {"outcome": "DECLINED"})),
    )
    retailer = sim("हाँ जी", "नहीं, Saffola Gold नहीं चाहिए", "नहीं, वो भी नहीं", "नहीं", "नहीं बस")
    r = run("CS09", "hi", db, rows, rules, agent, retailer)
    p = r["metrics"]["pitching"]
    assert p["rejected"] == ["Saffola Gold", "Saffola Oats", "Saffola Peanut Butter"]
    assert p["new_after_rejection"] == ["Saffola Oats", "Saffola Peanut Butter"]
    assert p["repitched"] == ["Saffola Gold"]
    assert not check(r, "P no pushy")["ok"]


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
    r = run("CS14", "hi", db, rows, rules, agent, retailer, audit())
    assert r["passed"], failed(r)
    assert r["metrics"]["suggested_products"] == ["Saffola Gold"]
    assert r["metrics"]["pitching"]["rejected"] == ["Saffola Gold"]


def test_errors_are_recorded_not_raised(db, rows, rules):
    class Broken:
        def complete(self, messages, tools):
            raise RuntimeError("provider down")

    r = run("CS01", "hi", db, rows, rules, Broken(), sim("हाँ जी"))
    assert not r["passed"] and r["error"] == "RuntimeError: provider down"


def test_preflight_refuses_dnc_retailers(db, rows, rules):
    assert preflight(db, rows, rules)["passed"]


def test_plan_respects_scenario_languages():
    keys = [v.key for v in plan(None, ["te"])]
    assert keys == ["CS01/te", "CS02/te", "CS07/te", "CS13/te", "CS17/te", "S6/te"]
    assert len(plan(None, ["hi", "en"])) == 50


def test_run_folder_report_with_manifest_costs_and_triage(db, rows, rules, tmp_path):
    good = run("CS09", "hi", db, rows, rules,
               ScriptedLLM(call(("confirm_identity", {"status": "confirmed"})), say("जी बताइए"),
                           call(("end_call", {"outcome": "DECLINED"}))),
               sim("हाँ जी", "आज कुछ नहीं चाहिए"))
    bad = run("CS09", "en", db, rows, rules, ScriptedLLM(say("Hello?")), sim("Yes", "END"))
    pricing = load_pricing()
    man = manifest("t", {"runs": 1}, rules, pricing, "test-model", 2, "main")
    man.update(runs_done=2, passed=1, finished_at="now", budget_inr=67, **summarise([good, bad], pricing))
    folder = tmp_path / "docs" / "eval" / "runs" / "t"
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text(json.dumps(man, default=str))
    (folder / "results.jsonl").write_text("\n".join(json.dumps(x, default=str)
                                                    for x in (preflight(db, rows, rules), good, bad)))
    text = render(folder)
    assert good["passed"] and not bad["passed"]
    assert "passed 1/2 (50%)" in text and "Hard-invariant violations: **0**" in text
    assert "| CS09 Not interested | 0/1 ⚠ | 1/1 |" in text
    assert "### CS09/en#1 (R023) — untriaged" in text and "✗ agent ended the call" in text
    assert "| simulator |" in text and "| **total** |" in text  # cost by component
    assert man["git"]["commit"] and man["prompt_version"] and "agent_rules_text" in man["hashes"]
    (folder / "triage.yaml").write_text("CS09/en#1: {category: simulator, cause: S1, note: hung up at once}\n")
    text = render(folder)
    assert "Agent pass rate on valid calls** (simulator and harness failures set aside): 1/1 (100%)" in text
    assert "— **simulator** S1" in text
