"""OMS outbox: retries, backoff, idempotency, failures, HTTP, and concurrent workers (ADR-010)."""

import datetime as dt
import json
import threading

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from salesagent.api.oms_mock import MockOms, create_app
from salesagent.db import models as m
from salesagent.domain import cart as carts
from salesagent.domain import orders, sessions
from salesagent.domain.cart import Cart
from salesagent.domain.oms import HttpOmsClient, OmsResult, process_outbox
from tests.conftest import NOW

pytestmark = pytest.mark.db


def place_order(factory, rules, retailer="R022", sku="P001", qty=2):
    with factory.begin() as s:
        call = sessions.start_session(s, retailer, mode="text", language="hi-IN", now=NOW)
        dist = s.get(m.Retailer, retailer).distributor_id
        cart = Cart()
        carts.set_item(s, cart, distributor_id=dist, sku_id=sku, quantity=qty, unit_said="पीस")
        quote = carts.quote(s, cart, dist)
        return orders.commit_order(s, session_id=call.session_id, cart=cart, agreed_prices=quote.prices,
                                   confirmation_text="हाँ", language="hi-IN", rules=rules, now=NOW).order_id


def get(factory, order_id):
    with factory() as s:
        return s.get(m.Order, order_id)


def human_cases(factory):
    with factory() as s:
        return s.scalar(select(func.count()).select_from(m.Case).where(m.Case.needs_human.is_(True)))


def test_two_failures_then_submitted_once(factory, rules, now):
    oms = MockOms(script=[503, 503])
    oid = place_order(factory, rules)
    assert process_outbox(factory, oms, now=now, rules=rules) == [(str(oid), "RETRY")]
    order = get(factory, oid)
    assert order.oms_next_retry_at == now + dt.timedelta(seconds=30)

    assert process_outbox(factory, oms, now=now + dt.timedelta(seconds=10), rules=rules) == []  # not due yet
    t2 = now + dt.timedelta(seconds=31)
    assert process_outbox(factory, oms, now=t2, rules=rules) == [(str(oid), "RETRY")]
    assert get(factory, oid).oms_next_retry_at == t2 + dt.timedelta(seconds=120)  # backoff grows
    process_outbox(factory, oms, now=t2 + dt.timedelta(seconds=121), rules=rules)

    order = get(factory, oid)
    assert (order.oms_status, order.status, order.oms_attempts) == ("SUBMITTED", "SUBMITTED", 3)
    assert order.oms_reference == "OMS-00001" and len(oms.accepted) == 1  # the OMS holds exactly one order


def test_lost_response_retry_does_not_duplicate(factory, rules, now):
    """The OMS accepted the order but the reply was lost: the retry sends the same key."""
    oms = MockOms()
    calls = []

    class FlakyNetwork:
        def submit(self, payload, key):
            calls.append(key)
            result = oms.submit(payload, key)
            return OmsResult(0, error="timeout") if len(calls) == 1 else result

    oid = place_order(factory, rules)
    process_outbox(factory, FlakyNetwork(), now=now, rules=rules)
    process_outbox(factory, FlakyNetwork(), now=now + dt.timedelta(seconds=31), rules=rules)
    assert get(factory, oid).oms_status == "SUBMITTED"
    assert calls[0] == calls[1] and len(oms.accepted) == 1


def test_rejection_fails_immediately_with_case(factory, rules, now):
    oms = MockOms(script=[422])
    oid = place_order(factory, rules)
    process_outbox(factory, oms, now=now, rules=rules)
    order = get(factory, oid)
    assert (order.oms_status, order.oms_attempts) == ("FAILED", 1) and "422" in order.oms_last_error
    assert human_cases(factory) == 1


def test_exhausted_retries_fail_with_case(factory, rules, now):
    oms = MockOms(script=[503] * 10)
    oid = place_order(factory, rules)
    t = now
    for _ in range(rules.oms.max_attempts):
        process_outbox(factory, oms, now=t, rules=rules)
        t += dt.timedelta(hours=3)  # past any backoff
    order = get(factory, oid)
    assert (order.oms_status, order.oms_attempts) == ("FAILED", rules.oms.max_attempts)
    assert human_cases(factory) == 1
    assert process_outbox(factory, oms, now=t, rules=rules) == []  # failed orders are left for a person


def test_http_path_sends_idempotency_key(factory, rules, now):
    oms = MockOms()
    client = HttpOmsClient("http://testserver", client=TestClient(create_app(oms)))
    oid = place_order(factory, rules)
    process_outbox(factory, client, now=now, rules=rules)
    order = get(factory, oid)
    assert order.oms_status == "SUBMITTED" and order.idempotency_key in oms.accepted
    # the mock refuses requests without the header, like a real OMS should
    assert TestClient(create_app(MockOms())).post("/orders", json={"lines": [1]}).status_code == 400


def test_client_exception_is_retried_and_does_not_block_the_queue(factory, rules, now):
    """Review S2: one order whose submission raises must not stall the orders behind it."""
    first = place_order(factory, rules, retailer="R022", sku="P002", qty=1)
    second = place_order(factory, rules, retailer="R023", sku="P002", qty=1)
    oms, poisoned = MockOms(), get(factory, first).idempotency_key

    class Buggy:
        def submit(self, payload, key):
            if key == poisoned:
                raise RuntimeError("bug in client")
            return oms.submit(payload, key)

    process_outbox(factory, Buggy(), now=now, rules=rules)
    a, b = get(factory, first), get(factory, second)
    assert (a.oms_status, a.oms_attempts) == ("RETRY", 1) and "RuntimeError" in a.oms_last_error
    assert b.oms_status == "SUBMITTED"


def test_unreadable_success_response_is_retried_without_duplicate(factory, rules, now):
    """Review S3: a 2xx we can't parse may still have been accepted; retrying with the
    same key is safe and returns the original reference."""
    oms, replies = MockOms(), []

    def handler(request):
        code, body = oms.handle(json.loads(request.content), request.headers.get("Idempotency-Key"))
        replies.append(code)
        if len(replies) == 1:
            return httpx.Response(code, headers={"content-type": "application/json"}, content=b"<html>oops")
        return httpx.Response(code, json=body)

    client = HttpOmsClient("http://oms", client=httpx.Client(transport=httpx.MockTransport(handler)))
    oid = place_order(factory, rules)
    process_outbox(factory, client, now=now, rules=rules)
    assert get(factory, oid).oms_status == "RETRY"
    process_outbox(factory, client, now=now + dt.timedelta(seconds=31), rules=rules)
    order = get(factory, oid)
    assert order.oms_status == "SUBMITTED" and order.oms_reference == "OMS-00001" and len(oms.accepted) == 1


def test_connection_error_is_retried(factory, rules, now):
    def refuse(request):
        raise httpx.ConnectError("connection refused")

    client = HttpOmsClient("http://oms", client=httpx.Client(transport=httpx.MockTransport(refuse)))
    oid = place_order(factory, rules)
    process_outbox(factory, client, now=now, rules=rules)
    order = get(factory, oid)
    assert order.oms_status == "RETRY" and "ConnectError" in order.oms_last_error


def test_concurrent_workers_send_each_order_once(factory, rules, now):
    """SKIP LOCKED: two workers draining the outbox never pick the same order."""
    # (R025 would be refused: it is a do-not-call retailer)
    ids = {place_order(factory, rules, retailer=r, sku="P002", qty=1) for r in ("R022", "R023", "R024", "R026")}
    oms = MockOms()
    barrier = threading.Barrier(2)

    def worker():
        barrier.wait()
        process_outbox(factory, oms, now=now, rules=rules)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert oms.attempts == len(ids) and len(oms.accepted) == len(ids)
    assert all(get(factory, i).oms_status == "SUBMITTED" for i in ids)
