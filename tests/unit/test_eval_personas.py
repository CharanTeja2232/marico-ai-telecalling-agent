"""The scenario catalogue agrees with the workbook data (no LLM, no database)."""

import pytest

from salesagent.db import models as m
from salesagent.eval.checks import _amounts
from salesagent.eval.holdout import HOLDOUT
from salesagent.eval.holdout2 import HOLDOUT2
from salesagent.eval.personas import SCENARIOS
from salesagent.eval.simulator import END, clean

KNOWN = {"order", "never_skus", "set_only", "no_set_before_turn", "set_after_token", "oos_shown", "outcome", "cases",
         "callback", "no_callback", "dnc", "identity", "language_end", "language_seen", "min_readbacks", "suggests"}
VARIANTS = [sc.variant(lang) for sc in SCENARIOS + HOLDOUT + HOLDOUT2 for lang in sc.languages]


def test_holdout_is_separate_from_the_main_catalogue():
    assert not {s.id for s in HOLDOUT} & {s.id for s in SCENARIOS}
    assert not {s.id for s in HOLDOUT2} & ({s.id for s in SCENARIOS} | {s.id for s in HOLDOUT})
    assert not {s.persona if isinstance(s.persona, str) else "" for s in HOLDOUT} & {
        s.persona if isinstance(s.persona, str) else "" for s in SCENARIOS} - {""}


def test_all_workbook_and_surprise_scenarios_are_covered(rows):
    ids = {s.id for s in SCENARIOS}
    assert {r["scenario_id"] for r in rows[m.CallScenario]} <= ids
    assert {f"S{i}" for i in range(1, 7)} <= ids
    assert all(s.expect for s in SCENARIOS)


@pytest.mark.parametrize("v", VARIANTS, ids=lambda v: v.key)
def test_variant_fits_the_data(v, rows):
    retailer = next(r for r in rows[m.Retailer] if r["retailer_id"] == v.retailer)
    pref = next(p for p in rows[m.RetailerPreference] if p["retailer_id"] == v.retailer)
    assert not pref["do_not_call"]
    stock = {i["sku_id"]: i["available_units"] for i in rows[m.DistributorInventory]
             if i["distributor_id"] == retailer["distributor_id"]}
    assert set(v.expect) <= KNOWN
    for sku, qty in (v.expect.get("order") or {}).items():
        assert 0 < qty <= stock[sku], f"{v.key}: {sku} x {qty} but stock {stock[sku]}"
    if v.expect.get("oos_shown"):
        assert stock[v.expect["oos_shown"]] == 0
    if v.language == "te":
        assert retailer["preferred_language"] == "Telugu"


def test_simulator_line_cleaning():
    assert clean("<think>plan</think> हाँ जी") == "हाँ जी"
    assert clean("(laughs) ok bhai") == "ok bhai"
    assert clean("Thanks, bye. END") == "Thanks, bye."
    assert clean(' "END." ') == END and clean("") == END
    assert clean("first line\nsecond line") == "first line"


def test_rupee_amounts_are_found_in_all_three_languages():
    assert _amounts("कुल ₹5,216 होगा") == [5216]
    assert _amounts("That is 820 rupees per pack") == [820]
    assert _amounts("మొత్తం ₹ 1,640.00") == [1640]
    assert _amounts("500 ml के 5 पीस") == []


def test_switching_scenarios_follow_a_language_schedule():
    """Baseline S2: left to itself the simulated retailer asked to switch, then switched back."""
    from salesagent.eval.personas import BY_ID
    s1 = BY_ID["S1"].variant("hi")
    assert [s1.language_for_turn(n) for n in (1, 2, 5)] == ["hi", "en", "en"]
    cs05 = BY_ID["CS05"].variant("en")
    assert [cs05.language_for_turn(n) for n in (1, 2, 3)] == ["en", "en", "hi"]
    assert BY_ID["CS01"].variant("en").language_for_turn(9) == "en"
