"""Calendar recurrence of preventive plans (pure functions)."""

from __future__ import annotations

from datetime import date

import pytest

from app.services import recurrence as r


@pytest.mark.parametrize(("frequency", "interval", "start", "k", "expected"), [
    ("daily", 1, date(2026, 1, 30), 3, date(2026, 2, 2)),
    ("daily", 3, date(2026, 1, 1), 2, date(2026, 1, 7)),
    ("weekly", 2, date(2026, 1, 5), 1, date(2026, 1, 19)),
    ("custom_days", 10, date(2026, 1, 1), 3, date(2026, 1, 31)),
    ("monthly", 1, date(2026, 1, 31), 1, date(2026, 2, 28)),
    ("monthly", 1, date(2028, 1, 31), 1, date(2028, 2, 29)),   # leap year
    ("monthly", 1, date(2026, 1, 31), 2, date(2026, 3, 31)),   # no drift after February
    ("quarterly", 1, date(2026, 11, 30), 1, date(2027, 2, 28)),
    ("annually", 1, date(2028, 2, 29), 1, date(2029, 2, 28)),
    ("monthly", 6, date(2026, 3, 15), 2, date(2027, 3, 15)),
])
def test_occurrence(frequency, interval, start, k, expected):
    assert r.occurrence(frequency, interval, start, k) == expected


def test_first_on_or_after_and_after():
    start = date(2026, 1, 31)
    assert r.first_on_or_after("monthly", 1, start, date(2025, 6, 1)) == start
    assert r.first_on_or_after("monthly", 1, start, date(2026, 2, 28)) == date(2026, 2, 28)
    assert r.first_on_or_after("monthly", 1, start, date(2026, 3, 1)) == date(2026, 3, 31)
    assert r.first_after("monthly", 1, start, date(2026, 2, 28)) == date(2026, 3, 31)
    assert r.first_on_or_after("weekly", 1, date(2026, 1, 5), date(2026, 1, 6)) == date(2026, 1, 12)
    assert r.first_after("daily", 1, date(2026, 1, 1), date(2026, 1, 1)) == date(2026, 1, 2)


def test_is_occurrence():
    assert r.is_occurrence("weekly", 1, date(2026, 1, 5), date(2026, 1, 19))
    assert not r.is_occurrence("weekly", 1, date(2026, 1, 5), date(2026, 1, 20))
    assert not r.is_occurrence("daily", 1, date(2026, 1, 5), date(2026, 1, 4))  # before start
    assert r.is_occurrence("monthly", 1, date(2026, 1, 31), date(2026, 4, 30))


def test_between():
    assert r.between("weekly", 1, date(2026, 1, 5), date(2026, 1, 6), date(2026, 1, 26)) == [
        date(2026, 1, 12), date(2026, 1, 19), date(2026, 1, 26)]
    assert r.between("monthly", 1, date(2026, 1, 31), date(2026, 1, 1), date(2026, 4, 1)) == [
        date(2026, 1, 31), date(2026, 2, 28), date(2026, 3, 31)]
    assert r.between("daily", 1, date(2026, 1, 1), date(2026, 1, 5), date(2026, 1, 4)) == []
