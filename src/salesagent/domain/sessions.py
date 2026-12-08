"""Call sessions: eligibility, versioned state, and an honest end-of-call outcome.

State is saved with optimistic concurrency (build-plan §9a): every save names the
version it was based on, and the UPDATE only matches if nobody saved in between.
A lost race raises SESSION_CONFLICT instead of silently overwriting the other write.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable

from sqlalchemy import exists, select, update
from sqlalchemy.orm import Session, sessionmaker

from salesagent.db import models as m
from salesagent.domain.cart import Cart
from salesagent.domain.errors import DomainError

OUTCOMES = {"ORDER_PLACED", "DECLINED", "CALLBACK_SCHEDULED", "ESCALATED", "WRONG_PARTY", "DO_NOT_CALL", "DROPPED"}


def not_callable_reasons(s: Session, retailer_id: str) -> list[str]:
    """Why this retailer must not get an automated call right now (empty list = callable).
    Calling windows and language support are scheduler concerns (Phase 3)."""
    retailer = s.get(m.Retailer, retailer_id)
    if retailer is None:
        return ["UNKNOWN_RETAILER"]
    reasons = []
    pref = s.get(m.RetailerPreference, retailer_id)
    if pref is not None and pref.do_not_call:
        reasons.append("DO_NOT_CALL")
    suppressed = s.scalar(select(exists().where(m.ContactSuppression.contact_id == retailer.contact_id,
                                                m.ContactSuppression.status.in_(("pending_review", "confirmed_dnc")))))
    if suppressed:
        reasons.append("CONTACT_SUPPRESSED")
    return reasons


def start_session(s: Session, retailer_id: str, *, mode: str, language: str, now: dt.datetime) -> m.CallSession:
    """`now` is business time (clock.business_now): every business timestamp uses one clock,
    so a call can't 'end before it starts' (review T6)."""
    reasons = not_callable_reasons(s, retailer_id)
    if reasons:
        raise DomainError("NOT_CALLABLE", f"{retailer_id} must not be called: {', '.join(reasons)}.", reasons=reasons)
    call = m.CallSession(session_id=uuid.uuid4(), retailer_id=retailer_id, mode=mode, stage="VERIFY",
                         language=language, state={"cart": Cart().model_dump(), "identity_confirmed": False},
                         state_version=0, started_at=now)
    s.add(call)
    s.flush()
    return call


# --------------------------------------------------------------------------- state


def load_state(s: Session, session_id: uuid.UUID) -> tuple[dict, int]:
    call = s.get(m.CallSession, session_id)
    if call is None:
        raise DomainError("UNKNOWN_SESSION", f"No call session {session_id}.")
    return dict(call.state), call.state_version


def save_state(s: Session, session_id: uuid.UUID, state: dict, *, expected_version: int,
               stage: str | None = None) -> int:
    """Write state only if it is still at `expected_version`. Returns the new version."""
    values = {"state": state, "state_version": expected_version + 1}
    if stage is not None:
        values["stage"] = stage
    result = s.execute(update(m.CallSession)
                       .where(m.CallSession.session_id == session_id,
                              m.CallSession.state_version == expected_version)
                       .values(**values))
    if result.rowcount != 1:
        raise DomainError("SESSION_CONFLICT", "The session changed underneath this update; reload and retry.")
    return expected_version + 1


def update_state(factory: sessionmaker[Session], session_id: uuid.UUID, change: Callable[[dict], None],
                 retries: int = 1) -> dict:
    """Load, apply `change` to the state, save. On a conflict, reload and re-apply once
    (so both writers' changes survive), then give up with SESSION_CONFLICT."""
    for attempt in range(retries + 1):
        with factory.begin() as s:
            state, version = load_state(s, session_id)
            change(state)
            try:
                save_state(s, session_id, state, expected_version=version)
                return state
            except DomainError:
                if attempt == retries:
                    raise
    raise AssertionError("unreachable")


# --------------------------------------------------------------------------- end of call


def end_session(s: Session, session_id: uuid.UUID, outcome: str, now: dt.datetime) -> m.CallSession:
    """Close the call, refusing an outcome the database contradicts. Phase 0 finding L1:
    the agent ended a call as ORDER_PLACED when no order existed, and the retailer
    believed they had ordered.

    Ending twice with the same outcome is a no-op; with a different one it is refused, so
    a recorded outcome is never overwritten (review S5). DROPPED comes from the system when
    the line drops; it records what the data shows, so a call that dropped after its order
    was committed ends as ORDER_PLACED (review S6)."""
    if outcome not in OUTCOMES:
        raise DomainError("INVALID_OUTCOME", f"Unknown outcome {outcome}.", allowed=sorted(OUTCOMES))
    call = s.get(m.CallSession, session_id)
    if call is None:
        raise DomainError("UNKNOWN_SESSION", f"No call session {session_id}.")
    has = lambda model, *conds: s.scalar(select(exists().where(model.session_id == session_id, *conds)))  # noqa: E731
    has_order = has(m.Order)
    dropped = outcome == "DROPPED"
    if dropped and has_order:
        outcome = "ORDER_PLACED"
    if call.stage == "ENDED":
        if call.outcome == outcome:
            return call
        raise DomainError("SESSION_ENDED", f"The call already ended as {call.outcome}.", outcome=call.outcome)
    if outcome == "ORDER_PLACED" and not has_order:
        raise DomainError("OUTCOME_MISMATCH", "No order was committed in this call; it cannot end as ORDER_PLACED.")
    if has_order and outcome != "ORDER_PLACED":
        raise DomainError("OUTCOME_MISMATCH", "An order was committed in this call; the outcome is ORDER_PLACED.")
    if outcome == "CALLBACK_SCHEDULED" and not has(m.Callback, m.Callback.status == "PENDING"):
        raise DomainError("OUTCOME_MISMATCH", "No callback was scheduled in this call.")
    if outcome == "ESCALATED" and not has(m.Case, m.Case.needs_human.is_(True)):
        raise DomainError("OUTCOME_MISMATCH", "Nothing was escalated to a person in this call.")
    if outcome == "DO_NOT_CALL":
        dnc = s.scalar(select(exists().where(m.RetailerPreference.retailer_id == call.retailer_id,
                                             m.RetailerPreference.dnc_source == f"call:{session_id}")))
        if not (dnc or has(m.ContactSuppression)):
            raise DomainError("OUTCOME_MISMATCH", "No do-not-call request was recorded in this call.")
    call.outcome, call.ended_at, call.stage = outcome, now, "ENDED"
    if dropped:
        call.state = {**call.state, "dropped": True}
    return call
