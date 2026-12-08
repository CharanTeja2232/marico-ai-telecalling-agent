"""Domain services against Postgres: cart, orders, sessions, cases, DNC (build-plan Phase 2)."""

import datetime as dt
import threading
from decimal import Decimal

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from salesagent.db import models as m
from salesagent.domain import cart as carts
from salesagent.domain import cases, orders, sessions
from salesagent.domain.cart import Cart
from salesagent.domain.clock import IST
from salesagent.domain.errors import DomainError
from tests.conftest import NOW

pytestmark = pytest.mark.db


def start(factory, retailer="R022"):
    with factory.begin() as s:
        return sessions.start_session(s, retailer, mode="text", language="hi-IN", now=NOW).session_id


def distributor_of(factory, retailer):
    with factory() as s:
        return s.get(m.Retailer, retailer).distributor_id


def build_cart(factory, retailer, items):
    cart, dist = Cart(), distributor_of(factory, retailer)
    with factory() as s:
        for sku, qty in items.items():
            carts.set_item(s, cart, distributor_id=dist, sku_id=sku, quantity=qty, unit_said="पीस")
        quote = carts.quote(s, cart, dist)
    return cart, quote


def commit(factory, sid, cart, quote, rules, words="हाँ, कन्फर्म कर दीजिए"):
    with factory.begin() as s:
        return orders.commit_order(s, session_id=sid, cart=cart, agreed_prices=quote.prices,
                                   confirmation_text=words, language="hi-IN", rules=rules, now=NOW).order_id


def stock(factory, dist, sku):
    with factory() as s:
        return s.get(m.DistributorInventory, {"distributor_id": dist, "sku_id": sku}).available_units


def code_of(fn):
    with pytest.raises(DomainError) as e:
        fn()
    return e.value


# =========================================================================== cart


def test_exceeds_stock_reports_live_available(factory):
    e = code_of(lambda: build_cart(factory, "R022", {"P001": 20}))  # D003 has 11
    assert e.code == "EXCEEDS_STOCK" and e.hints["available_units"] == 11


def test_out_of_stock_offers_in_stock_alternatives(factory, rules):
    with factory() as s:
        row = s.scalars(select(m.DistributorInventory).where(m.DistributorInventory.available_units == 0)).first()
        retailer = s.scalars(select(m.Retailer).where(m.Retailer.distributor_id == row.distributor_id)).first()
        e = code_of(lambda: carts.set_item(s, Cart(), distributor_id=row.distributor_id, sku_id=row.sku_id,
                                           quantity=2, unit_said="piece",
                                           substitutes_order=rules.substitutes.order))
    assert retailer is not None and e.code == "OUT_OF_STOCK"
    assert e.hints["alternatives"] and all(a["available_units"] > 0 for a in e.hints["alternatives"])


def test_versions_and_absolute_quantities(factory):
    cart, dist = Cart(), "D003"
    with factory() as s:
        carts.set_item(s, cart, distributor_id=dist, sku_id="P001", quantity=5, unit_said="piece")
        carts.set_item(s, cart, distributor_id=dist, sku_id="P001", quantity=8, unit_said="piece")
        assert (cart.version, cart.lines["P001"].quantity) == (2, 8)  # 8, not 5 + 8
        carts.set_item(s, cart, distributor_id=dist, sku_id="P001", quantity=0)
        assert cart.version == 3 and "P001" not in cart.lines
        carts.set_item(s, cart, distributor_id=dist, sku_id="P001", quantity=0)
        assert cart.version == 3  # removing an absent line changes nothing


def test_quote_uses_billing_price_not_mrp(factory):
    _, quote = build_cart(factory, "R022", {"P001": 2})
    assert quote.total_inr == Decimal("352.00")  # 2 x 176 billing; MRP would be 440


# =========================================================================== orders


def test_commit_records_order_items_movement_and_outbox(factory, rules):
    sid = start(factory)
    cart, quote = build_cart(factory, "R022", {"P001": 3, "P006": 2})
    order_id = commit(factory, sid, cart, quote, rules)
    with factory() as s:
        order = s.get(m.Order, order_id)
        assert order.order_value_inr == Decimal("864.00")  # 3*176 + 2*168
        assert order.oms_status == "PENDING" and order.oms_payload["lines"][0]["sku_id"] == "P001"
        assert order.confirmation_text == "हाँ, कन्फर्म कर दीजिए"
        moves = s.scalar(select(func.sum(m.InventoryMovement.delta)).where(m.InventoryMovement.order_id == order_id))
        assert moves == -5
    assert stock(factory, "D003", "P001") == 8


def test_same_cart_version_commits_once(factory, rules):
    sid = start(factory)
    cart, quote = build_cart(factory, "R022", {"P001": 3})
    assert commit(factory, sid, cart, quote, rules) == commit(factory, sid, cart, quote, rules)
    with factory() as s:
        assert s.scalar(select(func.count()).select_from(m.Order)) == 1
    assert stock(factory, "D003", "P001") == 8  # decremented once


def test_concurrent_commits_of_same_version_create_one_order(factory, rules):
    sid = start(factory)
    cart, quote = build_cart(factory, "R022", {"P001": 3})
    barrier, ids, errors = threading.Barrier(4), [], []

    def worker():
        barrier.wait()
        try:
            ids.append(commit(factory, sid, cart, quote, rules))
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors and len(set(ids)) == 1
    assert stock(factory, "D003", "P001") == 8


def test_race_for_last_units_exactly_one_wins(factory, rules):
    """Two retailers of the same distributor want 8 each of the 11 left."""
    a, b = start(factory, "R022"), start(factory, "R023")
    assert distributor_of(factory, "R023") == "D003"
    cart_a, quote_a = build_cart(factory, "R022", {"P001": 8})
    cart_b, quote_b = build_cart(factory, "R023", {"P001": 8})
    barrier, outcomes = threading.Barrier(2), []

    def worker(sid, cart, quote):
        barrier.wait()
        try:
            commit(factory, sid, cart, quote, rules)
            outcomes.append("ok")
        except DomainError as e:
            outcomes.append(e.code)

    threads = [threading.Thread(target=worker, args=args) for args in ((a, cart_a, quote_a), (b, cart_b, quote_b))]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(outcomes) == ["STOCK_CHANGED", "ok"]
    assert stock(factory, "D003", "P001") == 3


def test_price_change_after_readback_is_refused_and_nothing_written(factory, rules):
    sid = start(factory)
    cart, quote = build_cart(factory, "R022", {"P001": 3})
    with factory.begin() as s:
        s.execute(update(m.Product).where(m.Product.sku_id == "P001").values(billing_price_inr=Decimal("180")))
    assert code_of(lambda: commit(factory, sid, cart, quote, rules)).code == "PRICE_CHANGED"
    with factory() as s:
        assert s.scalar(select(func.count()).select_from(m.Order)) == 0
    assert stock(factory, "D003", "P001") == 11


# =========================================================================== sessions and state


def test_dnc_retailer_cannot_get_a_session(factory):
    e = code_of(lambda: start(factory, "R001"))
    assert e.code == "NOT_CALLABLE" and e.hints["reasons"] == ["DO_NOT_CALL"]


def test_unverified_dnc_suppresses_contact_until_human_review(factory, now):
    sid = start(factory)
    with factory.begin() as s:
        assert cases.request_do_not_call(s, session_id=sid, retailer_id="R022", reason="wrong number?",
                                         identity_confirmed=False, now=now) == "suppression"
    assert code_of(lambda: start(factory)).hints["reasons"] == ["CONTACT_SUPPRESSED"]
    with factory() as s:
        assert s.get(m.RetailerPreference, "R022").do_not_call is False  # retailer record untouched
        sup_id = s.scalar(select(m.ContactSuppression.id))
    with factory.begin() as s:
        cases.review_suppression(s, sup_id, decision="released", reviewer="asm.lucknow", now=now)
    assert start(factory)  # callable again


def test_review_can_confirm_dnc(factory, now):
    sid = start(factory)
    with factory.begin() as s:
        cases.request_do_not_call(s, session_id=sid, retailer_id="R022", reason="asked", identity_confirmed=False,
                                  now=now)
        sup_id = s.scalar(select(m.ContactSuppression.id))
        cases.review_suppression(s, sup_id, decision="confirmed_dnc", reviewer="asm.lucknow", now=now)
    assert "DO_NOT_CALL" in code_of(lambda: start(factory)).hints["reasons"]  # and still suppressed


def test_verified_dnc_sets_retailer_flag(factory, now):
    sid = start(factory)
    with factory.begin() as s:
        assert cases.request_do_not_call(s, session_id=sid, retailer_id="R022", reason="asked",
                                         identity_confirmed=True, now=now) == "dnc"
    with factory() as s:
        pref = s.get(m.RetailerPreference, "R022")
        assert pref.do_not_call and pref.dnc_source == f"call:{sid}"


def test_stale_save_is_refused(factory):
    sid = start(factory)
    with factory() as s:
        state, version = sessions.load_state(s, sid)
    with factory.begin() as s:
        sessions.save_state(s, sid, {**state, "a": 1}, expected_version=version)
    with factory.begin() as s:
        assert code_of(lambda: sessions.save_state(s, sid, {**state, "b": 2},
                                                   expected_version=version)).code == "SESSION_CONFLICT"


def test_concurrent_state_updates_never_lose_a_write(factory):
    """Both writers read version 0; the loser gets SESSION_CONFLICT, reloads and re-applies."""
    sid = start(factory)
    barrier, errors = threading.Barrier(2), []

    def writer(key):
        attempts = []

        def change(state):
            attempts.append(1)
            if len(attempts) == 1:
                barrier.wait(timeout=5)  # make both first attempts read the same version
            state[key] = True

        try:
            sessions.update_state(factory, sid, change)
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=writer, args=(k,)) for k in ("left", "right")]
    [t.start() for t in threads]
    [t.join() for t in threads]
    with factory() as s:
        state, version = sessions.load_state(s, sid)
    assert not errors
    assert state.get("left") and state.get("right") and version == 2  # both survived, nothing mixed


def test_end_session_refuses_outcomes_the_data_contradicts(factory, rules, now):
    """Phase 0 L1: an unplaced order must never be reported as placed."""
    sid = start(factory)
    with factory.begin() as s:
        assert code_of(lambda: sessions.end_session(s, sid, "ORDER_PLACED", now)).code == "OUTCOME_MISMATCH"
        assert code_of(lambda: sessions.end_session(s, sid, "CALLBACK_SCHEDULED", now)).code == "OUTCOME_MISMATCH"
    cart, quote = build_cart(factory, "R022", {"P001": 2})
    commit(factory, sid, cart, quote, rules)
    with factory.begin() as s:
        assert code_of(lambda: sessions.end_session(s, sid, "DECLINED", now)).code == "OUTCOME_MISMATCH"
        assert sessions.end_session(s, sid, "ORDER_PLACED", now).stage == "ENDED"


# =========================================================================== callbacks and cases


def test_second_callback_in_a_call_moves_the_first(factory, rules, now):
    """Phase 0 L6: 'busy', then 'tomorrow evening' must leave one callback."""
    sid = start(factory)
    with factory.begin() as s:
        cases.schedule_callback(s, session_id=sid, retailer_id="R022", due_at=now + dt.timedelta(hours=1),
                                reason="busy", assignee="ai", now=now, rules=rules)
        cases.schedule_callback(s, session_id=sid, retailer_id="R022",
                                due_at=dt.datetime(2026, 11, 21, 18, 0, tzinfo=IST), reason="tomorrow evening",
                                assignee="ai", now=now, rules=rules)
    with factory() as s:
        rows = s.scalars(select(m.Callback)).all()
    assert len(rows) == 1 and rows[0].due_at == dt.datetime(2026, 11, 21, 18, 0, tzinfo=IST)


def test_database_enforces_one_pending_callback_per_call(factory, now):
    sid = start(factory)
    with factory() as s, pytest.raises(IntegrityError):
        for _ in range(2):
            s.add(m.Callback(session_id=sid, retailer_id="R022", due_at=now, reason="x", assignee="ai"))
            s.flush()


def test_callback_time_rules(factory, rules, now):
    sid = start(factory)
    with factory.begin() as s:
        past = code_of(lambda: cases.schedule_callback(s, session_id=sid, retailer_id="R022",
                                                       due_at=now - dt.timedelta(minutes=5), reason="x",
                                                       assignee="ai", now=now, rules=rules))
        late = code_of(lambda: cases.schedule_callback(s, session_id=sid, retailer_id="R022",
                                                       due_at=now.replace(hour=22), reason="x", assignee="ai",
                                                       now=now, rules=rules))
    assert past.code == "INVALID_TIME" and late.code == "INVALID_TIME"
    assert late.hints["suggested"].startswith("2026-11-21T09:00")


def test_person_request_keeps_the_time_the_retailer_chose(factory, rules, now):
    """Review S1: 'call me tomorrow 6 pm', then 'I want the sales rep' must keep 6 pm."""
    sid = start(factory)
    chosen = dt.datetime(2026, 11, 21, 18, 0, tzinfo=IST)
    with factory.begin() as s:
        cases.schedule_callback(s, session_id=sid, retailer_id="R022", due_at=chosen, reason="tomorrow 6 pm",
                                assignee="ai", now=now, rules=rules)
        cases.log_case(s, session_id=sid, retailer_id="R022", case_type="human_request", summary="wants the rep",
                       now=now, rules=rules)
    with factory() as s:
        rows = s.scalars(select(m.Callback)).all()
    assert len(rows) == 1 and rows[0].due_at == chosen and rows[0].assignee == "human"


def test_ending_twice_never_overwrites_the_outcome(factory, now):
    """Review S5."""
    sid = start(factory)
    with factory.begin() as s:
        sessions.end_session(s, sid, "DECLINED", now)
    with factory.begin() as s:
        assert sessions.end_session(s, sid, "DECLINED", now).outcome == "DECLINED"  # repeat is a no-op
        e = code_of(lambda: sessions.end_session(s, sid, "WRONG_PARTY", now))
    assert e.code == "SESSION_ENDED" and e.hints["outcome"] == "DECLINED"


def test_drop_after_an_order_records_order_placed(factory, rules, now):
    """Review S6: the line drops after the order was committed."""
    sid, plain = start(factory), start(factory, "R023")
    cart, quote = build_cart(factory, "R022", {"P001": 2})
    commit(factory, sid, cart, quote, rules)
    with factory.begin() as s:
        call = sessions.end_session(s, sid, "DROPPED", now)
        assert call.outcome == "ORDER_PLACED" and call.state["dropped"] is True
        assert sessions.end_session(s, plain, "DROPPED", now).outcome == "DROPPED"  # no order: stays DROPPED


def test_no_new_order_on_an_ended_call_but_retry_returns_existing(factory, rules, now):
    """Review S7."""
    sid = start(factory)
    cart, quote = build_cart(factory, "R022", {"P001": 2})
    order_id = commit(factory, sid, cart, quote, rules)
    with factory.begin() as s:
        sessions.end_session(s, sid, "ORDER_PLACED", now)
    assert commit(factory, sid, cart, quote, rules) == order_id  # idempotent retry still works
    cart.version += 1  # a different cart version would be a new order
    assert code_of(lambda: commit(factory, sid, cart, quote, rules)).code == "SESSION_ENDED"
    other = start(factory, "R023")
    with factory.begin() as s:
        sessions.end_session(s, other, "DECLINED", now)
    cart_b, quote_b = build_cart(factory, "R023", {"P001": 1})
    assert code_of(lambda: commit(factory, other, cart_b, quote_b, rules)).code == "SESSION_ENDED"
    assert stock(factory, "D003", "P001") == 9  # only the first order took stock


def test_person_request_opens_case_and_books_human_callback(factory, rules, now):
    sid = start(factory)
    with factory.begin() as s:
        case = cases.log_case(s, session_id=sid, retailer_id="R022", case_type="human_request",
                              summary="wants the sales rep", now=now, rules=rules)
        assert case.needs_human
    with factory() as s:
        cb = s.scalar(select(m.Callback))
        assert cb.assignee == "human" and cb.due_at == now + dt.timedelta(minutes=30)
    with factory.begin() as s:
        assert sessions.end_session(s, sid, "ESCALATED", now).outcome == "ESCALATED"
