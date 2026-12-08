"""Submitting committed orders to the distributor's order-management system (ADR-010).

The order row is the outbox. `process_outbox` claims due orders one at a time with
FOR UPDATE SKIP LOCKED (two workers never send the same order), submits with the
order's idempotency key (a retry after a lost response cannot duplicate the order at
the OMS), and records the result:

    2xx                      -> SUBMITTED
    timeout / network / 5xx  -> RETRY after the configured backoff, until max_attempts
    4xx, or retries exhausted-> FAILED, plus a case for a person

Trade-off: the HTTP call runs while the row lock is held. That keeps the prototype
simple and correct; at scale you would claim (mark IN_FLIGHT) and release the lock
before calling out.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Protocol

import httpx
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, sessionmaker

from salesagent.config import BusinessRules
from salesagent.db import models as m


@dataclass
class OmsResult:
    status_code: int  # 0 = no response (timeout, connection error)
    reference: str | None = None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return 200 <= self.status_code < 300

    @property
    def retryable(self) -> bool:
        return self.status_code == 0 or self.status_code == 429 or self.status_code >= 500


class OmsClient(Protocol):
    def submit(self, payload: dict, idempotency_key: str) -> OmsResult: ...


class HttpOmsClient:
    def __init__(self, base_url: str, client: httpx.Client | None = None, timeout: float = 5.0):
        self._base = base_url.rstrip("/")
        self._client = client or httpx.Client(timeout=timeout)

    def submit(self, payload: dict, idempotency_key: str) -> OmsResult:
        try:
            r = self._client.post(f"{self._base}/orders", json=payload, headers={"Idempotency-Key": idempotency_key})
        except httpx.HTTPError as e:
            return OmsResult(0, error=f"{type(e).__name__}: {e}")
        try:
            body = r.json()
            if not isinstance(body, dict):
                raise ValueError("response body is not a JSON object")
        except ValueError:
            if 200 <= r.status_code < 300:
                # It may have been accepted, but we can't read the reference. Retrying is safe:
                # the same idempotency key returns the same order.
                return OmsResult(0, error=f"unreadable {r.status_code} response")
            body = {}
        return OmsResult(r.status_code, reference=body.get("reference"),
                         error=body.get("error") or (None if r.is_success else r.reason_phrase))


def process_outbox(factory: sessionmaker[Session], client: OmsClient, *, now: dt.datetime, rules: BusinessRules,
                   limit: int = 50) -> list[tuple[str, str]]:
    """Submit every order that is due. Returns (order_id, new oms_status) per attempt."""
    results: list[tuple[str, str]] = []
    for _ in range(limit):
        with factory.begin() as s:
            order = s.scalars(
                select(m.Order)
                .where(m.Order.oms_status.in_(("PENDING", "RETRY")),
                       or_(m.Order.oms_next_retry_at.is_(None), m.Order.oms_next_retry_at <= now))
                .order_by(m.Order.confirmed_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            ).first()
            if order is None:
                break
            try:
                result = client.submit(order.oms_payload, order.idempotency_key)
            except Exception as e:  # noqa: BLE001
                # Any client failure is a retryable attempt. If it escaped instead, this order would
                # stay first in line forever and silently block every other order (review S2).
                result = OmsResult(0, error=f"client error {type(e).__name__}: {e}")
            _apply(s, order, result, now, rules)
            results.append((str(order.order_id), order.oms_status))
    return results


def _apply(s: Session, order: m.Order, result: OmsResult, now: dt.datetime, rules: BusinessRules) -> None:
    order.oms_attempts += 1
    if result.ok:
        order.oms_status, order.status, order.oms_reference = "SUBMITTED", "SUBMITTED", result.reference
        order.oms_next_retry_at, order.oms_last_error = None, None
        return
    order.oms_last_error = f"HTTP {result.status_code}: {result.error}" if result.status_code else result.error
    if result.retryable and order.oms_attempts < rules.oms.max_attempts:
        backoff = rules.oms.retry_backoff_seconds
        order.oms_status = "RETRY"
        order.oms_next_retry_at = now + dt.timedelta(seconds=backoff[min(order.oms_attempts, len(backoff)) - 1])
        return
    order.oms_status, order.oms_next_retry_at = "FAILED", None
    why = "rejected" if not result.retryable else f"failed after {order.oms_attempts} attempts"
    s.add(m.Case(session_id=order.session_id, retailer_id=order.retailer_id, type="other", needs_human=True,
                 summary=f"Order {order.order_id} {why} by the distributor OMS: {order.oms_last_error}"))
