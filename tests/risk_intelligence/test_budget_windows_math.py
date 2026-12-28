"""Window arithmetic: boundaries are [start, end), DST and leap years are real."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from rai_gateway.risk_intelligence.windows import (
    ACCOUNT_END,
    ACCOUNT_START,
    validate_thresholds,
    validate_window_spec,
    window_bounds,
    window_key,
)

UTC = timezone.utc


def utc(*a):
    return datetime(*a, tzinfo=UTC)


def cal(now, unit, tz):
    return window_bounds("CALENDAR", now, calendar_unit=unit, timezone_name=tz)


def test_fixed_is_epoch_aligned_and_half_open():
    start, end = window_bounds("FIXED", utc(2026, 1, 1, 10, 7, 30), window_seconds=3600)
    assert (start, end) == (utc(2026, 1, 1, 10), utc(2026, 1, 1, 11))
    assert window_bounds("FIXED", end, window_seconds=3600)[0] == end  # end is next window
    # legacy 30d is 30 epoch-aligned days, NOT a calendar month
    s, e = window_bounds("FIXED", utc(2026, 2, 10), window_seconds=30 * 86400)
    assert e - s == timedelta(days=30)


def test_calendar_month_end_leap_year_and_year_rollover():
    assert cal(utc(2028, 2, 29, 12), "MONTH", "UTC") == (utc(2028, 2, 1), utc(2028, 3, 1))
    assert cal(utc(2027, 2, 28, 23, 59, 59), "MONTH", "UTC") == (utc(2027, 2, 1), utc(2027, 3, 1))
    assert cal(utc(2026, 12, 31, 23), "MONTH", "UTC") == (utc(2026, 12, 1), utc(2027, 1, 1))
    s, e = cal(utc(2028, 2, 10), "MONTH", "UTC")
    assert (e - s).days == 29  # real period length, not a nominal 30
    # exactly at the boundary belongs to the NEXT month
    assert cal(utc(2026, 3, 1), "MONTH", "UTC")[0] == utc(2026, 3, 1)
    assert cal(utc(2026, 2, 28, 23, 59, 59, ), "MONTH", "UTC")[1] == utc(2026, 3, 1)


def test_calendar_week_is_iso_monday():
    # 2026-12-23 is a Wednesday
    assert cal(utc(2026, 12, 23, 9), "WEEK", "UTC") == (utc(2026, 12, 21), utc(2026, 12, 28))
    assert cal(utc(2026, 12, 28), "WEEK", "UTC")[0] == utc(2026, 12, 28)  # Monday 00:00
    assert cal(utc(2026, 12, 27, 23, 59), "WEEK", "UTC")[0] == utc(2026, 12, 21)  # Sunday


def test_calendar_day_follows_local_midnight_not_utc():
    # 22:30Z on Jan 1 is already Jan 2 in Cairo (UTC+2 in winter)
    start, end = cal(utc(2026, 1, 1, 22, 30), "DAY", "Africa/Cairo")
    assert (start, end) == (utc(2026, 1, 1, 22), utc(2026, 1, 2, 22))
    fixed = window_bounds("FIXED", utc(2026, 1, 1, 22, 30), window_seconds=86400)
    assert fixed[0] == utc(2026, 1, 1)  # fixed 24h != local calendar day


@pytest.mark.parametrize(
    "tz, day, hours",
    [
        ("America/New_York", datetime(2026, 3, 8, 12, tzinfo=UTC), 23),  # spring forward
        ("America/New_York", datetime(2026, 11, 1, 12, tzinfo=UTC), 25),  # fall back
        ("Europe/Berlin", datetime(2026, 3, 29, 12, tzinfo=UTC), 23),
        ("Europe/Berlin", datetime(2026, 10, 25, 12, tzinfo=UTC), 25),
        ("America/New_York", datetime(2026, 6, 15, 12, tzinfo=UTC), 24),
    ],
)
def test_dst_days_have_real_length(tz, day, hours):
    start, end = cal(day, "DAY", tz)
    assert (end - start) == timedelta(hours=hours)
    assert start <= day < end


def test_dst_gap_at_midnight_keeps_periods_contiguous():
    # Cairo (DST returns in 2023+): local midnight is skipped on the transition date.
    days = []
    t = utc(2026, 4, 20)
    for _ in range(14):
        s, e = cal(t, "DAY", "Africa/Cairo")
        days.append((s, e))
        t = e
    for (s1, e1), (s2, _) in zip(days, days[1:]):
        assert e1 == s2 and s1 < e1  # no gap, no overlap, strictly increasing


def test_month_in_dst_zone_is_contiguous_and_correct_length():
    s, e = cal(utc(2026, 3, 15), "MONTH", "America/New_York")
    assert s == utc(2026, 3, 1, 5)  # EST
    assert e == utc(2026, 4, 1, 4)  # EDT
    assert (e - s) == timedelta(days=31) - timedelta(hours=1)


def test_rolling_and_lifetime_use_constant_account_window():
    for kind in ("ROLLING", "LIFETIME"):
        a = window_bounds(kind, utc(2026, 1, 1), window_seconds=3600)
        b = window_bounds(kind, utc(2031, 6, 1), window_seconds=3600)
        assert a == b == (ACCOUNT_START, ACCOUNT_END)
        assert window_key(kind, a[0]) == kind


def test_window_key_distinguishes_instances():
    s1, _ = cal(utc(2026, 1, 5), "MONTH", "UTC")
    s2, _ = cal(utc(2026, 2, 5), "MONTH", "UTC")
    assert window_key("CALENDAR", s1) != window_key("CALENDAR", s2)


@pytest.mark.parametrize(
    "spec",
    [
        dict(window_type="NOPE"),
        dict(window_type="FIXED", window_seconds=0),
        dict(window_type="FIXED", window_seconds=60, timezone_name="UTC"),
        dict(window_type="CALENDAR", calendar_unit="YEAR", timezone_name="UTC"),
        dict(window_type="CALENDAR", calendar_unit="DAY"),
        dict(window_type="CALENDAR", calendar_unit="DAY", timezone_name="Mars/Base"),
        dict(window_type="ROLLING", window_seconds=10),
        dict(window_type="ROLLING", window_seconds=3600, calendar_unit="DAY"),
        dict(window_type="LIFETIME", window_seconds=3600),
    ],
)
def test_invalid_window_specs_are_rejected(spec):
    base = dict(window_type=None, window_seconds=None, calendar_unit=None, timezone_name=None)
    with pytest.raises(ValueError, match="BUDGET_WINDOW_INVALID"):
        validate_window_spec(**{**base, **spec})


def test_valid_specs_normalize():
    base = dict(window_type=None, window_seconds=None, calendar_unit=None, timezone_name=None)
    assert validate_window_spec(**{**base, "window_seconds": 3600})["window_type"] == "FIXED"
    c = validate_window_spec(**{**base, "window_type": "calendar", "calendar_unit": "month",
                                "timezone_name": "Africa/Cairo"})
    assert c["calendar_unit"] == "MONTH" and c["window_seconds"] == 30 * 86400
    assert validate_window_spec(**{**base, "window_type": "LIFETIME"})["window_seconds"] == 0


@pytest.mark.parametrize("bad", [[80, 50], [50, 50], [0, 50], [101], [float("nan")], ["x"]])
def test_invalid_thresholds(bad):
    with pytest.raises(ValueError, match="BUDGET_THRESHOLDS_INVALID"):
        validate_thresholds(bad)


def test_valid_thresholds():
    assert validate_thresholds([50, 80, 100]) == [50.0, 80.0, 100.0]
    assert validate_thresholds(None) is None and validate_thresholds([]) is None
