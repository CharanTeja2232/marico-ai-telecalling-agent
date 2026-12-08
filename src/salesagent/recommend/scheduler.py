"""Who to call today, when, and in what order (build-plan §9, "when to call").

    python -m salesagent.recommend.scheduler            # plan for the as-of date

For each retailer, in this order:
- do-not-call or a suppressed contact    -> skipped
- a pending AI callback today            -> called at the agreed time (they asked; no attempt cap)
- language with no voice, or not enabled -> human queue
- already ordered today                  -> skipped
- max_attempts_per_day calls made today  -> skipped
- nothing due                            -> skipped (a call would have nothing to offer)
- otherwise                              -> called inside their preferred window,
                                            highest value of due items first
Pending callbacks assigned to a person go to the human queue, unless the retailer is
now do-not-call. "Today" is the business day: all business timestamps use business time.
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from salesagent.config import BusinessRules, business_rules
from salesagent.db import models as m
from salesagent.db.session import session_factory
from salesagent.domain.clock import IST
from salesagent.recommend.brief import build_brief

HARD_STOPS = {"DO_NOT_CALL", "CONTACT_SUPPRESSED", "UNKNOWN_RETAILER"}


@dataclass
class PlannedCall:
    retailer_id: str
    kind: str  # "replenishment" | "callback"
    start: dt.time
    end: dt.time
    priority_inr: Decimal
    language: str


@dataclass
class DayPlan:
    day: dt.date
    calls: list[PlannedCall] = field(default_factory=list)
    human_queue: list[dict] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)


def plan_day(s: Session, rules: BusinessRules, day: dt.date | None = None) -> DayPlan:
    day = day or rules.as_of_date
    plan = DayPlan(day)
    day_start = dt.datetime.combine(day, dt.time(0), tzinfo=IST)
    day_end = day_start + dt.timedelta(days=1)
    dnc = set(s.scalars(select(m.RetailerPreference.retailer_id).where(m.RetailerPreference.do_not_call)))
    callbacks = s.scalars(select(m.Callback).where(m.Callback.status == "PENDING", m.Callback.due_at >= day_start,
                                                   m.Callback.due_at < day_end)).all()
    ai_callback = {}
    for cb in callbacks:
        if cb.retailer_id in dnc:
            continue  # a do-not-call overrides an earlier callback (review T4)
        if cb.assignee == "human":
            plan.human_queue.append({"retailer_id": cb.retailer_id, "reason": "HUMAN_CALLBACK",
                                     "due_at": cb.due_at.isoformat()})
        else:
            ai_callback[cb.retailer_id] = cb
    # Call history for the day (review T3): attempts made and orders taken.
    attempts = Counter(s.scalars(select(m.CallSession.retailer_id).where(m.CallSession.started_at >= day_start,
                                                                         m.CallSession.started_at < day_end)))
    ordered = set(s.scalars(select(m.Order.retailer_id).where(m.Order.confirmed_at >= day_start,
                                                              m.Order.confirmed_at < day_end,
                                                              m.Order.status != "REJECTED")))

    for retailer_id in s.scalars(select(m.Retailer.retailer_id).order_by(m.Retailer.retailer_id)):
        brief = build_brief(s, retailer_id, rules)
        reasons = brief["eligibility"]["reasons"]
        if HARD_STOPS & set(reasons):
            plan.skipped.append({"retailer_id": retailer_id, "reasons": reasons})
        elif retailer_id in ai_callback:
            at = ai_callback[retailer_id].due_at.astimezone(IST).time()
            plan.calls.append(PlannedCall(retailer_id, "callback", at, at, Decimal(brief["priority_inr"]),
                                          brief["language"]))
        elif reasons:  # language: a person can still call
            plan.human_queue.append({"retailer_id": retailer_id, "reason": reasons[0],
                                     "language": brief["language"]})
        elif retailer_id in ordered:
            plan.skipped.append({"retailer_id": retailer_id, "reasons": ["ORDERED_TODAY"]})
        elif attempts[retailer_id] >= rules.calling.max_attempts_per_day:
            plan.skipped.append({"retailer_id": retailer_id, "reasons": ["MAX_ATTEMPTS_REACHED"]})
        elif not brief["pitch"]:
            plan.skipped.append({"retailer_id": retailer_id, "reasons": ["NOTHING_DUE"]})
        else:
            start, end = (dt.time.fromisoformat(t) for t in brief["calling_window"])
            plan.calls.append(PlannedCall(retailer_id, "replenishment", start, end, Decimal(brief["priority_inr"]),
                                          brief["language"]))
    plan.calls.sort(key=lambda c: (c.start, -c.priority_inr, c.retailer_id))
    return plan


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--day", type=dt.date.fromisoformat, help="default: the data's as-of date")
    args = ap.parse_args(argv)
    rules = business_rules()
    with session_factory()() as s:
        plan = plan_day(s, rules, args.day)
    print(f"Call plan for {plan.day}: {len(plan.calls)} AI calls, {len(plan.human_queue)} for people, "
          f"{len(plan.skipped)} skipped")
    by_window = Counter(f"{c.start:%H:%M}-{c.end:%H:%M}" for c in plan.calls)
    for window, n in sorted(by_window.items()):
        print(f"  {window}  {n:3} calls")
    print("Human queue:", dict(Counter(h["reason"] for h in plan.human_queue)))
    print("Skipped:", dict(Counter(r for x in plan.skipped for r in x["reasons"])))
    for c in plan.calls[:5]:
        print(f"  first: {c.retailer_id} {c.kind} {c.start:%H:%M} priority ₹{c.priority_inr} {c.language}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
