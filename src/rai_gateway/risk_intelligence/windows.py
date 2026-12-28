"""Budget window arithmetic: pure functions, no database.

All instants are timezone-aware UTC. Periods are half-open ``[start, end)``: an
event exactly at ``end`` belongs to the next window.

* FIXED    epoch-aligned fixed duration (legacy behavior, unchanged).
* CALENDAR local day / ISO week (Monday) / month in a declared IANA timezone.
           The period is built from *local* dates and then converted to UTC, so a
           day is 23h or 25h across a DST change and a month has its real length.
* ROLLING  no period boundaries: the effective window is ``(now - span, now]``.
           The counter row is a cumulative account; aging is done by the caller
           from the ledger. The bounds returned here are the account's lifetime.
* LIFETIME one window that never resets.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from rai_gateway.risk_intelligence.domain import (
    BudgetCalendarUnit,
    BudgetWindowType,
)

UTC = timezone.utc
# Account window used by ROLLING and LIFETIME budgets: constant, so editing,
# disabling or re-enabling a rule can never start a "new" window and reset usage.
ACCOUNT_START = datetime(1970, 1, 1, tzinfo=UTC)
ACCOUNT_END = datetime(9999, 12, 31, tzinfo=UTC)

# Nominal length used only to fill the legacy ``window_seconds`` column.
NOMINAL_CALENDAR_SECONDS = {
    BudgetCalendarUnit.DAY.value: 86_400,
    BudgetCalendarUnit.WEEK.value: 7 * 86_400,
    BudgetCalendarUnit.MONTH.value: 30 * 86_400,
}
MIN_ROLLING_SECONDS = 60
MAX_ROLLING_SECONDS = 366 * 86_400


def floor_fixed_start(now: datetime, window_seconds: int) -> datetime:
    epoch = int(now.timestamp())
    return datetime.fromtimestamp(epoch - (epoch % window_seconds), tz=UTC)


def load_timezone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        raise ValueError(
            f"BUDGET_WINDOW_INVALID: unknown IANA timezone {name!r}"
        ) from exc


def _local_midnight_utc(day: date, tz: ZoneInfo) -> datetime:
    """UTC instant of local 00:00 on ``day``.

    If midnight does not exist (DST gap) the pre-transition offset is used, which
    is exactly the transition instant, so periods stay contiguous.
    """
    return datetime(day.year, day.month, day.day, tzinfo=tz).astimezone(UTC)


def _period_start_date(local_day: date, unit: str) -> date:
    if unit == BudgetCalendarUnit.DAY.value:
        return local_day
    if unit == BudgetCalendarUnit.WEEK.value:
        return local_day - timedelta(days=local_day.weekday())  # ISO Monday
    return local_day.replace(day=1)


def _next_period_start_date(start: date, unit: str) -> date:
    if unit == BudgetCalendarUnit.DAY.value:
        return start + timedelta(days=1)
    if unit == BudgetCalendarUnit.WEEK.value:
        return start + timedelta(days=7)
    year, month = (start.year + 1, 1) if start.month == 12 else (start.year, start.month + 1)
    return date(year, month, 1)


def calendar_bounds(now: datetime, unit: str, tz_name: str) -> tuple[datetime, datetime]:
    tz = load_timezone(tz_name)
    local_day = now.astimezone(tz).date()
    start_day = _period_start_date(local_day, unit)
    end_day = _next_period_start_date(start_day, unit)
    start, end = _local_midnight_utc(start_day, tz), _local_midnight_utc(end_day, tz)
    if not (start <= now < end):  # pragma: no cover - defensive, never expected
        raise RuntimeError(f"calendar window does not contain now: {start} {now} {end}")
    return start, end


def window_bounds(
    window_type: str | None,
    now: datetime,
    *,
    window_seconds: int | None = None,
    calendar_unit: str | None = None,
    timezone_name: str | None = None,
) -> tuple[datetime, datetime]:
    """Return the counter window ``[start, end)`` that contains ``now``."""
    kind = window_type or BudgetWindowType.FIXED.value
    if kind == BudgetWindowType.FIXED.value:
        if not window_seconds or window_seconds <= 0:
            raise ValueError("BUDGET_WINDOW_INVALID: window_seconds must be positive")
        start = floor_fixed_start(now, window_seconds)
        return start, start + timedelta(seconds=window_seconds)
    if kind == BudgetWindowType.CALENDAR.value:
        return calendar_bounds(now, calendar_unit or "", timezone_name or "UTC")
    if kind in (BudgetWindowType.ROLLING.value, BudgetWindowType.LIFETIME.value):
        return ACCOUNT_START, ACCOUNT_END
    raise ValueError(f"BUDGET_WINDOW_INVALID: unknown window_type {kind!r}")


def window_key(window_type: str | None, window_start: datetime) -> str:
    """Stable identity of a window instance (used to dedupe threshold events)."""
    kind = window_type or BudgetWindowType.FIXED.value
    if kind in (BudgetWindowType.ROLLING.value, BudgetWindowType.LIFETIME.value):
        return kind
    return window_start.astimezone(UTC).isoformat()


def validate_window_spec(
    *,
    window_type: str | None,
    window_seconds: int | None,
    calendar_unit: str | None,
    timezone_name: str | None,
) -> dict:
    """Normalize and validate a window spec; raises ValueError('BUDGET_WINDOW_INVALID: …')."""
    kind = (window_type or BudgetWindowType.FIXED.value).upper()
    if kind not in {t.value for t in BudgetWindowType}:
        raise ValueError(f"BUDGET_WINDOW_INVALID: unknown window_type {window_type!r}")
    if kind == BudgetWindowType.FIXED.value:
        if calendar_unit or timezone_name:
            raise ValueError(
                "BUDGET_WINDOW_INVALID: calendar_unit/timezone only apply to CALENDAR"
            )
        if not window_seconds or window_seconds < 1:
            raise ValueError("BUDGET_WINDOW_INVALID: window_seconds must be positive")
        return {"window_type": kind, "window_seconds": int(window_seconds),
                "calendar_unit": None, "timezone": None}
    if kind == BudgetWindowType.CALENDAR.value:
        unit = (calendar_unit or "").upper()
        if unit not in {u.value for u in BudgetCalendarUnit}:
            raise ValueError("BUDGET_WINDOW_INVALID: CALENDAR needs calendar_unit DAY|WEEK|MONTH")
        if not timezone_name:
            raise ValueError("BUDGET_WINDOW_INVALID: CALENDAR needs an IANA timezone")
        load_timezone(timezone_name)
        return {"window_type": kind, "window_seconds": NOMINAL_CALENDAR_SECONDS[unit],
                "calendar_unit": unit, "timezone": timezone_name}
    if kind == BudgetWindowType.ROLLING.value:
        if calendar_unit or timezone_name:
            raise ValueError("BUDGET_WINDOW_INVALID: calendar_unit/timezone only apply to CALENDAR")
        if not window_seconds or not (MIN_ROLLING_SECONDS <= window_seconds <= MAX_ROLLING_SECONDS):
            raise ValueError(
                f"BUDGET_WINDOW_INVALID: ROLLING window_seconds must be "
                f"{MIN_ROLLING_SECONDS}..{MAX_ROLLING_SECONDS}"
            )
        return {"window_type": kind, "window_seconds": int(window_seconds),
                "calendar_unit": None, "timezone": None}
    # LIFETIME
    if window_seconds not in (None, 0) or calendar_unit or timezone_name:
        raise ValueError("BUDGET_WINDOW_INVALID: LIFETIME takes no duration, unit or timezone")
    return {"window_type": kind, "window_seconds": 0, "calendar_unit": None, "timezone": None}


def validate_thresholds(raw) -> list[float] | None:
    """Sorted, unique percentages in (0, 100]. ``None``/empty means 'derive from legacy'."""
    if raw in (None, []):
        return None
    try:
        values = [float(v) for v in raw]
    except (TypeError, ValueError) as exc:
        raise ValueError("BUDGET_THRESHOLDS_INVALID: thresholds must be numbers") from exc
    if any(v != v or v in (float("inf"), float("-inf")) for v in values):
        raise ValueError("BUDGET_THRESHOLDS_INVALID: thresholds must be finite")
    if any(v <= 0 or v > 100 for v in values):
        raise ValueError("BUDGET_THRESHOLDS_INVALID: each threshold must be in (0, 100]")
    if values != sorted(values) or len(set(values)) != len(values):
        raise ValueError("BUDGET_THRESHOLDS_INVALID: thresholds must be sorted and unique")
    return values
