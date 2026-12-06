"""Calendar recurrence of preventive maintenance plans.

Occurrences are anchored on ``start_date`` (occurrence k = start + k x period), so monthly
plans do not drift: a plan starting on 31 January falls on 28/29 February, 31 March,
30 April, ... (the day is clamped to the month's length, never carried over)."""

from __future__ import annotations

import calendar
from datetime import date, timedelta

DAY_STEPS = {"daily": 1, "weekly": 7, "custom_days": 1}
MONTH_STEPS = {"monthly": 1, "quarterly": 3, "annually": 12}


def _add_months(start: date, months: int) -> date:
    year, month = divmod(start.month - 1 + months, 12)
    year, month = start.year + year, month + 1
    return date(year, month, min(start.day, calendar.monthrange(year, month)[1]))


def occurrence(frequency: str, interval: int, start: date, k: int) -> date:
    if frequency in DAY_STEPS:
        return start + timedelta(days=DAY_STEPS[frequency] * interval * k)
    return _add_months(start, MONTH_STEPS[frequency] * interval * k)


def _index_at_or_after(frequency: str, interval: int, start: date, day: date) -> int:
    """Smallest k with occurrence(k) >= day."""
    if day <= start:
        return 0
    if frequency in DAY_STEPS:
        step = DAY_STEPS[frequency] * interval
        return -(-(day - start).days // step)
    step = MONTH_STEPS[frequency] * interval
    k = max(0, ((day.year - start.year) * 12 + day.month - start.month) // step - 1)
    while occurrence(frequency, interval, start, k) < day:
        k += 1
    return k


def first_on_or_after(frequency: str, interval: int, start: date, day: date) -> date:
    return occurrence(frequency, interval, start, _index_at_or_after(frequency, interval, start, day))


def first_after(frequency: str, interval: int, start: date, day: date) -> date:
    return first_on_or_after(frequency, interval, start, day + timedelta(days=1))


def is_occurrence(frequency: str, interval: int, start: date, day: date) -> bool:
    return day >= start and first_on_or_after(frequency, interval, start, day) == day


def between(frequency: str, interval: int, start: date, first: date, last: date) -> list[date]:
    """Occurrences in [first, last]."""
    k = _index_at_or_after(frequency, interval, start, first)
    result = []
    while (day := occurrence(frequency, interval, start, k)) <= last:
        result.append(day)
        k += 1
    return result
