"""Callbacks, cases (complaints, escalations, insights) and do-not-call handling."""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from salesagent.config import BusinessRules
from salesagent.db import models as m
from salesagent.domain.clock import next_calling_slot, within_calling_hours
from salesagent.domain.errors import DomainError

CASE_TYPES = {"complaint", "human_request", "discount_request", "market_insight", "other"}
NEEDS_HUMAN = {"complaint", "human_request"}


def schedule_callback(s: Session, *, session_id: uuid.UUID | None, retailer_id: str, due_at: dt.datetime,
                      reason: str, assignee: str, now: dt.datetime, rules: BusinessRules) -> m.Callback:
    """One pending callback per call: a second request in the same call moves the first
    (Phase 0 L6: 'busy', then 'tomorrow evening' created two)."""
    if due_at.tzinfo is None:
        raise DomainError("INVALID_TIME", "Callback time needs a timezone.")
    if due_at <= now:
        raise DomainError("INVALID_TIME", "Callback time is in the past.")
    if not within_calling_hours(due_at, rules):
        start, end = rules.calling.allowed_hours
        raise DomainError("INVALID_TIME", f"Calls are only made between {start:%H:%M} and {end:%H:%M}.",
                          suggested=next_calling_slot(due_at, rules).isoformat())
    if assignee not in ("ai", "human"):
        raise DomainError("INVALID_ASSIGNEE", "Assignee must be ai or human.")
    existing = _pending_callback(s, session_id)
    if existing is not None:
        existing.due_at, existing.reason, existing.assignee = due_at, reason, assignee
        return existing
    callback = m.Callback(session_id=session_id, retailer_id=retailer_id, due_at=due_at, reason=reason,
                          assignee=assignee, status="PENDING")
    s.add(callback)
    s.flush()
    return callback


def log_case(s: Session, *, session_id: uuid.UUID | None, retailer_id: str, case_type: str, summary: str,
             sku_ids: list[str] | None = None, verified_party: bool = True, now: dt.datetime,
             rules: BusinessRules) -> m.Case:
    """Complaints and requests for a person go to a human. A person-request hands the call's
    callback to a human: it keeps a time the retailer already chose, and only books the next
    calling slot when there is none (review S1: it used to move the retailer's chosen time)."""
    if case_type not in CASE_TYPES:
        raise DomainError("INVALID_CASE_TYPE", f"Unknown case type {case_type}.", allowed=sorted(CASE_TYPES))
    case = m.Case(session_id=session_id, retailer_id=retailer_id, type=case_type, summary=summary,
                  sku_ids=sku_ids or [], needs_human=case_type in NEEDS_HUMAN, verified_party=verified_party)
    s.add(case)
    if case_type == "human_request":
        reason = f"Retailer asked for a person: {summary}"
        existing = _pending_callback(s, session_id)
        if existing is not None:
            existing.assignee, existing.reason = "human", f"{existing.reason}; {reason}"
        else:
            schedule_callback(s, session_id=session_id, retailer_id=retailer_id, due_at=next_calling_slot(now, rules),
                              reason=reason, assignee="human", now=now, rules=rules)
    s.flush()
    return case


def _pending_callback(s: Session, session_id: uuid.UUID | None) -> m.Callback | None:
    if session_id is None:
        return None
    return s.scalar(select(m.Callback).where(m.Callback.session_id == session_id, m.Callback.status == "PENDING"))


def request_do_not_call(s: Session, *, session_id: uuid.UUID, retailer_id: str, reason: str,
                        identity_confirmed: bool, now: dt.datetime) -> str:
    """Verified retailer: set their DNC flag. Unverified person: suppress the contact until a
    human reviews it, without touching the retailer's record (ADR-009). Returns which happened."""
    retailer = s.get(m.Retailer, retailer_id)
    if retailer is None:
        raise DomainError("UNKNOWN_RETAILER", f"No retailer {retailer_id}.")
    if identity_confirmed:
        pref = s.get(m.RetailerPreference, retailer_id)
        pref.do_not_call, pref.dnc_updated_at, pref.dnc_source = True, now, f"call:{session_id}"
        _cancel_pending_callbacks(s, retailer_id)
        return "dnc"
    already = s.scalar(select(m.ContactSuppression).where(m.ContactSuppression.contact_id == retailer.contact_id,
                                                          m.ContactSuppression.status == "pending_review"))
    if already is None:
        s.add(m.ContactSuppression(contact_id=retailer.contact_id, retailer_id=retailer_id, session_id=session_id,
                                   reason=reason, status="pending_review"))
    s.add(m.Case(session_id=session_id, retailer_id=retailer_id, type="other", needs_human=True,
                 verified_party=False, summary=f"Unverified do-not-call request: {reason}"))
    s.flush()
    return "suppression"


def review_suppression(s: Session, suppression_id: int, *, decision: str, reviewer: str,
                       now: dt.datetime) -> m.ContactSuppression:
    """Only a person resolves a suppression: confirm it as the retailer's DNC, or release it."""
    if decision not in ("confirmed_dnc", "released"):
        raise DomainError("INVALID_DECISION", "Decision must be confirmed_dnc or released.")
    sup = s.get(m.ContactSuppression, suppression_id)
    if sup is None or sup.status != "pending_review":
        raise DomainError("NOT_PENDING", "No pending suppression with that id.")
    sup.status, sup.reviewed_by, sup.reviewed_at = decision, reviewer, now
    if decision == "confirmed_dnc":
        pref = s.get(m.RetailerPreference, sup.retailer_id)
        pref.do_not_call, pref.dnc_updated_at, pref.dnc_source = True, now, f"review:{reviewer}"
        _cancel_pending_callbacks(s, sup.retailer_id)
    return sup


def _cancel_pending_callbacks(s: Session, retailer_id: str) -> None:
    """A do-not-call overrides any callback booked earlier, by the AI or for a person (review T4)."""
    s.execute(update(m.Callback).where(m.Callback.retailer_id == retailer_id, m.Callback.status == "PENDING")
              .values(status="CANCELLED"))
