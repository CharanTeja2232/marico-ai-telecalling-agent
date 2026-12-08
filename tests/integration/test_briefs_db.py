"""Call briefs and the day scheduler against real data (build-plan Phase 3)."""

import datetime as dt
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from salesagent.config import load_business_rules, settings
from salesagent.db import models as m
from salesagent.domain import cases
from salesagent.domain.clock import IST
from salesagent.recommend.brief import build_all, build_brief, store_brief
from salesagent.recommend.scheduler import plan_day

pytestmark = pytest.mark.db


def alt_rules(tmp_path, old, new):
    """Rules loaded from a modified copy of the real YAML (proves config drives behaviour)."""
    text = settings().business_rules_path.read_text()
    assert old in text
    path = tmp_path / "rules.yaml"
    path.write_text(text.replace(old, new))
    return load_business_rules(path)


def brief(factory, retailer, rules):
    with factory() as s:
        return build_brief(s, retailer, rules)


# =========================================================================== golden retailers


def test_golden_r022_normal_hindi_retailer(factory, rules):
    b = brief(factory, "R022", rules)
    assert b["eligibility"] == {"callable": True, "reasons": []} and b["language"] == "hi-IN"
    assert b["greeting_context"] == {"retailer_name": "National Stores", "city": "Lucknow"}
    assert [(p["sku_id"], p["suggested_qty"]) for p in b["pitch"]] == [("P007", 6), ("P010", 6), ("P020", 7)]
    assert b["pitch"][0]["reason"] == "Last ordered 31 days ago; that order lasts about 24 days"
    assert [p["sku_id"] for p in b["also_due"]] == ["P008", "P018", "P001", "P014", "P017"]
    assert b["cross_sell"]["sku_id"] == "P019" and b["cross_sell"]["source"] == "category_adjacency"
    assert b["trade_up"] is None
    assert (b["pitched_value_inr"], b["priority_inr"], b["pitch_vs_typical"]) == ("8000.00", "9920.00", 6.6)


def test_golden_r064_out_of_stock_regular_gets_substitutes(factory, rules):
    b = brief(factory, "R064", rules)
    [gone] = b["unavailable_regulars"]
    assert gone["sku_id"] == "P002" and gone["due"] is True
    alts = gone["alternatives"]
    assert alts[0]["why"] == "same_product_other_pack" and alts[0]["name"] == "Parachute Coconut Oil"
    assert all(a["available_units"] > 0 for a in alts)
    assert "P002" not in {p["sku_id"] for p in b["pitch"] + b["also_due"]}


def test_golden_r001_do_not_call(factory, rules):
    assert brief(factory, "R001", rules)["eligibility"] == {"callable": False, "reasons": ["DO_NOT_CALL"]}


def test_golden_guwahati_assamese_goes_to_a_person(factory, rules):
    with factory() as s:
        rid = s.scalar(select(m.Retailer.retailer_id).where(m.Retailer.preferred_language == "Assamese"))
    assert brief(factory, rid, rules)["eligibility"]["reasons"] == ["NO_VOICE_AVAILABLE"]
    with factory() as s:
        queue = {h["retailer_id"]: h["reason"] for h in plan_day(s, rules).human_queue}
    assert queue[rid] == "NO_VOICE_AVAILABLE"


# =========================================================================== invariants over all 100


def test_invariants_hold_for_every_retailer(factory, rules):
    with factory() as s:
        briefs = build_all(s, rules)
        moq = dict(s.execute(select(m.Product.sku_id, m.Product.moq_units)).all())
        bought = {(h.retailer_id, h.sku_id) for h in s.scalars(select(m.PurchaseHistory))}
    assert len(briefs) == 100
    for b in briefs:
        assert len(b["pitch"]) <= rules.due.max_items_pitched
        unavailable = {u["sku_id"] for u in b["unavailable_regulars"]}
        for item in b["pitch"] + b["also_due"]:
            assert item["reason"], b["retailer_id"]
            assert moq[item["sku_id"]] <= item["suggested_qty"] <= item["available_units"], b["retailer_id"]
            assert item["sku_id"] not in unavailable
        if b["cross_sell"]:
            assert (b["retailer_id"], b["cross_sell"]["sku_id"]) not in bought and b["cross_sell"]["reason"]
        if b["trade_up"]:
            assert (b["retailer_id"], b["trade_up"]["sku_id"]) not in bought
        Decimal(b["priority_inr"])  # money stays exact


def test_briefs_are_stored_for_all_retailers(factory, rules):
    with factory.begin() as s:
        for b in build_all(s, rules):
            store_brief(s, b)
    with factory() as s:
        assert s.scalar(select(func.count(func.distinct(m.CallBrief.retailer_id)))) == 100
        stored = s.scalar(select(m.CallBrief).where(m.CallBrief.retailer_id == "R022"))
        assert stored.payload["pitch"][0]["sku_id"] == "P007" and stored.rules_version == "v1"


# =========================================================================== config drives behaviour


def test_pitch_size_and_due_threshold_come_from_config(factory, rules, tmp_path):
    assert len(brief(factory, "R022", rules)["pitch"]) == 3
    one = alt_rules(tmp_path, "max_items_pitched: 3", "max_items_pitched: 1")
    assert [p["sku_id"] for p in brief(factory, "R022", one)["pitch"]] == ["P007"]
    strict = alt_rules(tmp_path, "cover_ratio: 1.0", "cover_ratio: 2.0")
    due = lambda r: {p["sku_id"] for p in brief(factory, "R022", r)["pitch"] + brief(factory, "R022", r)["also_due"]}  # noqa: E731
    assert due(strict) < due(rules)  # a stricter threshold makes fewer SKUs due


def test_enabling_a_language_moves_retailers_from_people_to_the_ai(factory, rules, tmp_path):
    with factory() as s:
        before = plan_day(s, rules)
    tamil = alt_rules(tmp_path, "enabled_languages: [Hindi, English, Telugu]",
                      "enabled_languages: [Hindi, English, Telugu, Tamil]")
    with factory() as s:
        after = plan_day(s, tamil)
    assert len(after.calls) > len(before.calls)
    assert all(c.language != "ta-IN" for c in before.calls) and any(c.language == "ta-IN" for c in after.calls)


# =========================================================================== scheduler


def test_plan_respects_hard_stops_windows_and_priority(factory, rules):
    with factory() as s:
        plan = plan_day(s, rules)
    called = {c.retailer_id for c in plan.calls}
    assert not called & {"R001", "R025", "R082"}  # do-not-call
    assert len(called) == len(plan.calls) == 38  # Hindi + Telugu, minus 2 DNC; no one twice
    keys = [(c.start, -c.priority_inr) for c in plan.calls]
    assert keys == sorted(keys)  # by window, then most valuable first


def test_callbacks_take_their_agreed_time_and_people_get_theirs(factory, rules, now):
    with factory.begin() as s:
        cases.schedule_callback(s, session_id=None, retailer_id="R022",
                                due_at=dt.datetime(2026, 11, 20, 17, 30, tzinfo=IST), reason="busy until 5",
                                assignee="ai", now=now, rules=rules)
        cases.schedule_callback(s, session_id=None, retailer_id="R023",
                                due_at=dt.datetime(2026, 11, 20, 16, 0, tzinfo=IST), reason="wants a person",
                                assignee="human", now=now, rules=rules)
    with factory() as s:
        plan = plan_day(s, rules)
    r022 = [c for c in plan.calls if c.retailer_id == "R022"]
    assert len(r022) == 1 and (r022[0].kind, r022[0].start) == ("callback", dt.time(17, 30))
    assert {"retailer_id": "R023", "reason": "HUMAN_CALLBACK"}.items() <= next(
        h for h in plan.human_queue if h["retailer_id"] == "R023").items()


def test_suppressed_contact_is_skipped(factory, rules, now):
    from salesagent.domain import sessions
    with factory.begin() as s:
        sid = sessions.start_session(s, "R022", mode="text", language="hi-IN", now=now).session_id
        cases.request_do_not_call(s, session_id=sid, retailer_id="R022", reason="wrong number?",
                                  identity_confirmed=False, now=now)
    with factory() as s:
        plan = plan_day(s, rules)
    assert "R022" not in {c.retailer_id for c in plan.calls}
    assert {"retailer_id": "R022", "reasons": ["CONTACT_SUPPRESSED"]} in plan.skipped


# =========================================================================== Phase 3 review regressions

BASE = {"ml": 1, "l": 1000, "g": 1, "kg": 1000}


def test_no_real_brief_trades_down(factory, rules):
    """Review T1: 18 of 100 real briefs offered a smaller pack as a 'trade-up'."""
    with factory() as s:
        size = {p.sku_id: p.pack_qty * BASE[p.pack_uom] for p in s.scalars(select(m.Product))}
        briefs = build_all(s, rules)
    trades = [b["trade_up"] for b in briefs if b["trade_up"]]
    assert trades and all(size[t["sku_id"]] > size[t["from_sku"]] for t in trades)


def order_today(factory, rules, now, retailer, items):
    from salesagent.domain import cart as carts
    from salesagent.domain import orders, sessions
    from salesagent.domain.cart import Cart
    with factory.begin() as s:
        sid = sessions.start_session(s, retailer, mode="text", language="hi-IN", now=now).session_id
        dist = s.get(m.Retailer, retailer).distributor_id
        cart = Cart()
        for sku, qty in items.items():
            carts.set_item(s, cart, distributor_id=dist, sku_id=sku, quantity=qty, unit_said="पीस")
        quote = carts.quote(s, cart, dist)
        orders.commit_order(s, session_id=sid, cart=cart, agreed_prices=quote.prices, confirmation_text="हाँ",
                            language="hi-IN", rules=rules, now=now)
        sessions.end_session(s, sid, "ORDER_PLACED", now)
    return sid


def test_what_was_just_ordered_is_no_longer_pitched(factory, rules, now):
    """Review T2: orders taken by the agent feed back into the brief."""
    order_today(factory, rules, now, "R022", {"P007": 6, "P010": 6, "P020": 7})
    b = brief(factory, "R022", rules)
    pitched = {p["sku_id"] for p in b["pitch"] + b["also_due"]}
    assert not pitched & {"P007", "P010", "P020"}
    assert {(p["sku_id"], p["quantity"]) for p in b["placed_through_agent"]} == {("P007", 6), ("P010", 6),
                                                                                  ("P020", 7)}


def test_retailer_who_ordered_today_is_not_called_again(factory, rules, now):
    """Review T2."""
    order_today(factory, rules, now, "R022", {"P001": 1})
    with factory() as s:
        plan = plan_day(s, rules)
    assert "R022" not in {c.retailer_id for c in plan.calls}
    assert {"retailer_id": "R022", "reasons": ["ORDERED_TODAY"]} in plan.skipped


def test_attempt_cap_and_callbacks(factory, rules, now):
    """Review T3: max_attempts_per_day is honoured; a callback the retailer asked for is not capped."""
    from salesagent.domain import sessions
    for retailer in ("R023", "R024"):
        with factory.begin() as s:
            for _ in range(rules.calling.max_attempts_per_day):
                sid = sessions.start_session(s, retailer, mode="text", language="hi-IN", now=now).session_id
                sessions.end_session(s, sid, "DECLINED", now)
    with factory.begin() as s:
        cases.schedule_callback(s, session_id=None, retailer_id="R024", due_at=now.replace(hour=18),
                                reason="call me at 6", assignee="ai", now=now, rules=rules)
    with factory() as s:
        plan = plan_day(s, rules)
    called = {c.retailer_id: c.kind for c in plan.calls}
    assert "R023" not in called and {"retailer_id": "R023", "reasons": ["MAX_ATTEMPTS_REACHED"]} in plan.skipped
    assert called["R024"] == "callback"


def test_do_not_call_cancels_callbacks_and_leaves_every_queue(factory, rules, now):
    """Review T4: 'I want the rep' then 'stop calling me'."""
    from salesagent.domain import sessions
    with factory.begin() as s:
        sid = sessions.start_session(s, "R022", mode="text", language="hi-IN", now=now).session_id
        cases.log_case(s, session_id=sid, retailer_id="R022", case_type="human_request", summary="wants rep",
                       now=now, rules=rules)
        cases.request_do_not_call(s, session_id=sid, retailer_id="R022", reason="stop calling",
                                  identity_confirmed=True, now=now)
    with factory() as s:
        assert s.scalar(select(m.Callback.status)) == "CANCELLED"
        plan = plan_day(s, rules)
    assert "R022" not in {h["retailer_id"] for h in plan.human_queue}
    assert "R022" not in {c.retailer_id for c in plan.calls}


def test_unknown_retailer_is_a_clear_error(factory, rules):
    """Review T5."""
    from salesagent.domain.errors import DomainError
    with pytest.raises(DomainError) as e:
        brief(factory, "R999", rules)
    assert e.value.code == "UNKNOWN_RETAILER"


def test_one_business_clock_for_a_call(factory, rules, now):
    """Review T6: a call ended before it started (wall clock vs business clock)."""
    later = now + dt.timedelta(minutes=3)
    sid = order_today(factory, rules, now, "R022", {"P001": 1})
    with factory.begin() as s:
        call = s.get(m.CallSession, sid)
        call.ended_at = later  # the call ran three minutes
    with factory() as s:
        call = s.get(m.CallSession, sid)
        order = s.scalar(select(m.Order).where(m.Order.session_id == sid))
    assert call.started_at.astimezone(IST).date() == rules.as_of_date
    assert call.started_at <= order.confirmed_at <= call.ended_at
