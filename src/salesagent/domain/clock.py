"""Business time. The data is anchored to AS_OF_DATE (ADR-008), so "now" for business
rules is today's wall-clock time on that date, in IST. Tests pass `now` explicitly."""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

from salesagent.config import BusinessRules

IST = ZoneInfo("Asia/Kolkata")


def business_now(rules: BusinessRules, wall: dt.datetime | None = None) -> dt.datetime:
    wall = (wall or dt.datetime.now(IST)).astimezone(IST)
    return dt.datetime.combine(rules.as_of_date, wall.timetz())


def within_calling_hours(moment: dt.datetime, rules: BusinessRules) -> bool:
    start, end = rules.calling.allowed_hours
    local = moment.astimezone(IST).time()
    return start <= local < end


def next_calling_slot(now: dt.datetime, rules: BusinessRules,
                      lead: dt.timedelta = dt.timedelta(minutes=30)) -> dt.datetime:
    """Earliest moment at least `lead` from now that falls inside calling hours."""
    candidate = (now + lead).astimezone(IST)
    start, _ = rules.calling.allowed_hours
    if within_calling_hours(candidate, rules):
        return candidate
    day = candidate.date() if candidate.time() < start else candidate.date() + dt.timedelta(days=1)
    return dt.datetime.combine(day, start, tzinfo=IST)
