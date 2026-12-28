"""Window types and thresholds against real PostgreSQL with a controlled clock."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy.orm import sessionmaker

from rai_gateway.core.config import settings
from rai_gateway.finops.budget_health import budget_health
from rai_gateway.models.risk_intelligence import (
    RuntimeBudget,
    RuntimeBudgetCheck,
    RuntimeBudgetLedgerEntry,
    RuntimeBudgetReservation,
    RuntimeBudgetThresholdEvent,
    RuntimeBudgetWindow,
)
from rai_gateway.risk_intelligence.budgets import BudgetService
from rai_gateway.risk_intelligence.domain import RiskScopeType
from rai_gateway.risk_intelligence.service import RiskIntelligenceService

UTC = timezone.utc


def at(*a) -> datetime:
    return datetime(*a, tzinfo=UTC)


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture()
def env(db_session, runtime_stack):
    db_session.query(RuntimeBudget).update({RuntimeBudget.enabled: False})
    db_session.commit()
    clock = Clock(at(2026, 6, 10, 10, 0))
    yield db_session, runtime_stack, clock, BudgetService(db_session, clock=clock)
    db_session.rollback()
    for model in (
        RuntimeBudgetThresholdEvent,
        RuntimeBudgetLedgerEntry,
        RuntimeBudgetCheck,
        RuntimeBudgetReservation,
        RuntimeBudgetWindow,
        RuntimeBudget,
    ):
        db_session.query(model).delete()
    db_session.commit()


def make(svc, rs, metric="ACTION_COUNT", limit=3, **extra):
    extra.setdefault("name", "b")
    extra.setdefault("effect_on_exceed", "DENY")
    return svc.create_budget(
        ai_system_id=rs["system"].id,
        scope_type=RiskScopeType.AI_SYSTEM.value,
        scope_id=str(rs["system"].id),
        metric=metric,
        limit_value=limit,
        enabled=True,
        **extra,
    )


def call(svc, rs, **kw):
    kw.setdefault("tool_name", "t")
    return svc.check_and_consume(
        ai_system_id=rs["system"].id, runtime_identity_id=rs["identity"].id, **kw
    )


def usage(db, budget, svc=None, now=None):
    db.expire_all()
    return svc._current_usage_snapshot(budget)["current_usage"] if svc else None


def events(db, budget, kind=None):
    db.expire_all()
    q = db.query(RuntimeBudgetThresholdEvent).filter_by(budget_id=budget.id)
    if kind:
        q = q.filter_by(event_kind=kind)
    return q.order_by(RuntimeBudgetThresholdEvent.created_at).all()


# ------------------------------------------------------------------ FIXED
def test_new_budgets_default_to_fixed_and_reset_exactly_at_the_boundary(env):
    db, rs, clock, svc = env
    b = make(svc, rs, limit=2, window_seconds=3600)
    assert b.window_type == "FIXED" and b.calendar_unit is None
    clock.now = at(2026, 6, 10, 10, 59, 59)
    assert not call(svc, rs)["deny"] and not call(svc, rs)["deny"]
    assert call(svc, rs)["deny"]  # third in the same window
    clock.now = at(2026, 6, 10, 11, 0, 0)  # [start, end): 11:00:00 is the next window
    assert not call(svc, rs)["deny"]


def test_legacy_thirty_day_fixed_window_is_not_a_calendar_month(env):
    db, rs, clock, svc = env
    b = make(svc, rs, limit=1, window_seconds=30 * 86400)
    clock.now = at(2026, 2, 27, 12)
    call(svc, rs)
    clock.now = at(2026, 2, 28, 12)  # still the same epoch-aligned 30-day window
    assert call(svc, rs)["deny"]


# --------------------------------------------------------------- CALENDAR
def test_calendar_month_resets_at_local_midnight_not_utc(env):
    db, rs, clock, svc = env
    make(svc, rs, limit=3, window_type="CALENDAR", calendar_unit="MONTH", timezone="Africa/Cairo")
    clock.now = at(2026, 1, 31, 21, 59)  # 23:59 Jan 31 in Cairo (UTC+2)
    for _ in range(3):
        assert not call(svc, rs)["deny"]
    assert call(svc, rs)["deny"]
    clock.now = at(2026, 1, 31, 22, 0)  # Feb 1 00:00 local -> new month
    assert not call(svc, rs)["deny"]


def test_calendar_leap_february_has_29_days(env):
    db, rs, clock, svc = env
    b = make(svc, rs, limit=1, window_type="CALENDAR", calendar_unit="MONTH", timezone="UTC")
    clock.now = at(2028, 2, 29, 23, 59, 59)
    assert not call(svc, rs)["deny"]
    clock.now = at(2028, 3, 1, 0, 0, 0)
    assert not call(svc, rs)["deny"]  # March is a fresh month
    snap = svc._current_usage_snapshot(b)
    assert snap["window_start"].startswith("2028-03-01T00:00:00")
    assert snap["reset_at"].startswith("2028-04-01T00:00:00")


def test_calendar_day_across_dst_is_23_hours(env):
    db, rs, clock, svc = env
    b = make(svc, rs, limit=1, window_type="CALENDAR", calendar_unit="DAY", timezone="America/New_York")
    clock.now = at(2026, 3, 9, 3, 59, 59)  # still Mar 8 local (spring-forward day)
    assert not call(svc, rs)["deny"]
    assert call(svc, rs)["deny"]
    snap = svc._current_usage_snapshot(b)
    assert snap["window_start"].startswith("2026-03-08T05:00:00")
    assert snap["reset_at"].startswith("2026-03-09T04:00:00")  # 23h later
    clock.now = at(2026, 3, 9, 4, 0, 0)
    assert not call(svc, rs)["deny"]


def test_calendar_week_starts_monday(env):
    db, rs, clock, svc = env
    make(svc, rs, limit=1, window_type="CALENDAR", calendar_unit="WEEK", timezone="UTC")
    clock.now = at(2026, 12, 27, 23, 59)  # Sunday
    call(svc, rs)
    assert call(svc, rs)["deny"]
    clock.now = at(2026, 12, 28, 0, 0)  # Monday
    assert not call(svc, rs)["deny"]


# ---------------------------------------------------------------- ROLLING
def test_rolling_window_ages_out_event_by_event_not_in_buckets(env):
    db, rs, clock, svc = env
    b = make(svc, rs, limit=3, window_type="ROLLING", window_seconds=3600)
    clock.now = at(2026, 6, 10, 10, 0)
    call(svc, rs)
    call(svc, rs)
    clock.now = at(2026, 6, 10, 10, 30)
    call(svc, rs)
    clock.now = at(2026, 6, 10, 10, 45)
    assert call(svc, rs)["deny"]
    snap = svc._current_usage_snapshot(b)
    assert snap["current_usage"] == 3 and snap["reset_at"] is None
    assert snap["next_release_at"].startswith("2026-06-10T11:00:00")  # oldest + span

    clock.now = at(2026, 6, 10, 11, 0, 0)  # the 10:00 events sit exactly on the cutoff
    assert svc._current_usage_snapshot(b)["current_usage"] == 1  # excluded: (now-span, now]
    assert not call(svc, rs)["deny"] and not call(svc, rs)["deny"]
    assert call(svc, rs)["deny"]  # a fixed bucket would have reset to 0 and allowed 3


def test_rolling_pending_reservation_counts_regardless_of_age_and_late_settle_binds_to_origin(env):
    db, rs, clock, svc = env
    b = make(svc, rs, "COST", 10, window_type="ROLLING", window_seconds=3600, currency_code="USD")
    clock.now = at(2026, 6, 10, 10, 0)
    call(svc, rs, tool_name=None, cost=6, currency="USD", idempotency_key="r1")
    clock.now = at(2026, 6, 10, 10, 30)
    call(svc, rs, tool_name=None, cost=4, currency="USD", idempotency_key="r2")
    clock.now = at(2026, 6, 10, 11, 30)  # r1 is older than the span but still unsettled
    assert call(svc, rs, tool_name=None, cost=1, currency="USD", idempotency_key="r3")["deny"]
    # Settling r1 late stamps its usage at the ORIGINAL 10:00 -> already aged out.
    svc.reconcile_reservations(logical_operation_id="r1", settled_cost=6)
    db.commit()
    snap = svc._current_usage_snapshot(b)
    assert snap["current_usage"] == 0 and snap["reserved"] == 4.0
    assert not call(svc, rs, tool_name=None, cost=1, currency="USD", idempotency_key="r4")["deny"]
    # Cumulative account is intact and consistent with the ledger.
    (w,) = db.query(RuntimeBudgetWindow).filter_by(budget_id=b.id).all()
    assert svc.verify_window(w.id)["consistent"]


def test_rolling_health_uses_derived_usage_and_declines_to_project(env):
    db, rs, clock, svc = env
    b = make(svc, rs, limit=5, window_type="ROLLING", window_seconds=3600)
    clock.now = at(2026, 6, 10, 10, 0)
    for _ in range(3):
        call(svc, rs)
    db.commit()
    later = at(2026, 6, 10, 12, 0)
    (item,) = [i for i in budget_health(db, now=later)["items"] if i["budget_id"] == str(b.id)]
    assert item["window"]["usage"] == 0.0  # cumulative 3, but all aged out
    assert item["window"]["type"] == "ROLLING" and item["window"]["end"] is None
    assert item["projection"]["status"] == "unsupported"


# --------------------------------------------------------------- LIFETIME
def test_lifetime_never_resets_and_survives_edit_disable_and_restart(env):
    db, rs, clock, svc = env
    b = make(svc, rs, limit=3, window_type="LIFETIME")
    assert b.window_seconds == 0
    for year in (2026, 2027, 2028):
        clock.now = at(year, 6, 1)
        call(svc, rs)
    assert call(svc, rs)["deny"]
    db.commit()

    svc.update_budget(b.id, name="renamed", limit_value=4)  # edit: usage kept
    svc.update_budget(b.id, enabled=False)
    svc.update_budget(b.id, enabled=True)
    db.commit()
    fresh = BudgetService(db, clock=clock)  # "restart"
    clock.now = at(2035, 1, 1)
    assert not call(fresh, rs)["deny"]  # 4th of limit 4
    assert call(fresh, rs)["deny"]
    snap = fresh._current_usage_snapshot(b)
    assert snap["never_resets"] is True and snap["reset_at"] is None
    assert snap["window_start"] is None and snap["next_release_at"] is None
    assert db.query(RuntimeBudgetWindow).filter_by(budget_id=b.id).count() == 1


# ------------------------------------------------- spec changes / flag gate
def test_changing_the_period_of_a_used_rule_is_blocked_not_laundered(env):
    db, rs, clock, svc = env
    b = make(svc, rs, limit=3, window_seconds=3600)
    call(svc, rs)
    db.commit()
    with pytest.raises(ValueError, match="BUDGET_WINDOW_CHANGE_BLOCKED"):
        svc.update_budget(b.id, window_type="LIFETIME")
    with pytest.raises(ValueError, match="BUDGET_WINDOW_CHANGE_BLOCKED"):
        svc.update_budget(b.id, window_type="CALENDAR", calendar_unit="DAY", timezone="UTC")
    svc.update_budget(b.id, window_seconds=7200)  # legacy FIXED duration edit still allowed
    # an unused rule can change freely
    fresh = make(svc, rs, limit=3, window_seconds=3600, name="unused")
    out = svc.update_budget(fresh.id, window_type="CALENDAR", calendar_unit="MONTH", timezone="UTC")
    assert (out.window_type, out.calendar_unit) == ("CALENDAR", "MONTH")


def test_new_window_types_can_be_gated_off(env, monkeypatch):
    db, rs, clock, svc = env
    monkeypatch.setattr(settings, "budget_windows_v2_enabled", False)
    with pytest.raises(ValueError, match="BUDGET_FEATURE_DISABLED"):
        make(svc, rs, window_type="ROLLING", window_seconds=3600)
    assert make(svc, rs, window_seconds=3600).window_type == "FIXED"


@pytest.mark.parametrize(
    "kw, code",
    [
        (dict(window_type="CALENDAR", calendar_unit="DAY"), "BUDGET_WINDOW_INVALID"),
        (dict(window_type="ROLLING", window_seconds=5), "BUDGET_WINDOW_INVALID"),
        (dict(window_type="LIFETIME", window_seconds=3600), "BUDGET_WINDOW_INVALID"),
        (dict(window_seconds=3600, warning_thresholds=[80, 50]), "BUDGET_THRESHOLDS_INVALID"),
        (dict(window_seconds=3600, warning_thresholds=[50, 150]), "BUDGET_THRESHOLDS_INVALID"),
    ],
)
def test_invalid_specs_are_rejected_at_create(env, kw, code):
    db, rs, clock, svc = env
    with pytest.raises(ValueError, match=code):
        make(svc, rs, **kw)


# ------------------------------------------------------------- THRESHOLDS
def test_one_event_per_threshold_and_at_capacity_differs_from_exceeded(env):
    db, rs, clock, svc = env
    b = make(svc, rs, limit=10, window_seconds=3600, warning_thresholds=[50, 80, 100])
    for _ in range(10):
        assert not call(svc, rs)["deny"]
    db.commit()
    got = {(e.event_kind, e.threshold_pct) for e in events(db, b)}
    assert got == {("THRESHOLD", 50.0), ("THRESHOLD", 80.0), ("THRESHOLD", 100.0)}
    assert not events(db, b, "EXCEEDED")  # exactly at capacity is not "exceeded"

    for _ in range(5):  # repeated blocked attempts must not spam
        assert call(svc, rs)["deny"]
    db.commit()
    assert len(events(db, b)) == 4
    (exceeded,) = events(db, b, "EXCEEDED")
    assert exceeded.pressure_pct > 100


def test_a_single_large_increment_notifies_every_threshold_it_crossed(env):
    db, rs, clock, svc = env
    b = make(
        svc, rs, "AMOUNT", 100, window_seconds=3600, amount_parameter_path="a",
        currency_code="EGP", warning_thresholds=[50, 80, 100],
    )
    call(svc, rs, parameters={"a": 90}, currency="EGP")
    db.commit()
    assert sorted(e.threshold_pct for e in events(db, b)) == [50.0, 80.0]


def test_reserved_pressure_alerts_before_any_consumption(env):
    db, rs, clock, svc = env
    b = make(svc, rs, "COST", 10, window_seconds=3600, currency_code="USD", warning_thresholds=[80])
    call(svc, rs, tool_name=None, cost=8, currency="USD", idempotency_key="held")
    db.commit()
    (e,) = events(db, b)
    assert (e.used, e.reserved) == (Decimal(0), Decimal(8))


def test_monitor_past_the_limit_emits_exceeded_once_while_usage_keeps_rising(env):
    db, rs, clock, svc = env
    b = make(svc, rs, limit=3, window_seconds=3600, effect_on_exceed="MONITOR")
    for _ in range(7):
        assert not call(svc, rs)["deny"]
    db.commit()
    assert svc._current_usage_snapshot(b)["current_usage"] == 7
    assert svc._current_usage_snapshot(b)["overrun"] == 4
    assert len(events(db, b, "EXCEEDED")) == 1


def test_legacy_single_threshold_is_derived_and_new_window_gets_new_events(env):
    db, rs, clock, svc = env
    b = make(svc, rs, limit=10, window_seconds=3600, warning_threshold=0.8)
    assert svc.serialize_budget(b)["warning_thresholds"] == [80.0]
    assert svc.serialize_budget(b)["warning_thresholds_configured"] is False
    for _ in range(8):
        call(svc, rs)
    clock.now = at(2026, 6, 10, 11, 0)  # next fixed window
    for _ in range(8):
        call(svc, rs)
    db.commit()
    assert len(events(db, b, "THRESHOLD")) == 2  # once per window instance


def test_rolling_threshold_rearms_after_pressure_recedes(env):
    db, rs, clock, svc = env
    b = make(svc, rs, limit=10, window_type="ROLLING", window_seconds=3600, warning_thresholds=[80])
    for _ in range(8):
        call(svc, rs)
    for _ in range(2):
        call(svc, rs)  # stays above: still one event
    db.commit()
    assert len(events(db, b)) == 1
    clock.now = at(2026, 6, 10, 11, 30)  # everything aged out
    for _ in range(8):
        call(svc, rs)
    db.commit()
    evs = events(db, b)
    assert len(evs) == 2 and evs[0].rearmed_at is not None and evs[1].rearmed_at is None


def test_concurrent_crossings_produce_exactly_one_event_per_threshold(env):
    db, rs, clock, svc = env
    b = make(svc, rs, limit=10, window_seconds=86400, warning_thresholds=[50, 80, 100])
    db.commit()
    factory = sessionmaker(autocommit=False, autoflush=False, bind=db.get_bind())
    n = 30
    barrier = threading.Barrier(n)

    def one(_):
        s = factory()
        try:
            barrier.wait(timeout=30)
            r = BudgetService(s).check_and_consume(
                ai_system_id=rs["system"].id, runtime_identity_id=rs["identity"].id, tool_name="t"
            )
            s.commit()
            return r["deny"]
        finally:
            s.close()

    with ThreadPoolExecutor(max_workers=n) as pool:
        denied = list(pool.map(one, range(n)))
    assert denied.count(False) == 10
    got = sorted((e.event_kind, e.threshold_pct) for e in events(db, b))
    assert got == [("EXCEEDED", 100.0), ("THRESHOLD", 50.0), ("THRESHOLD", 80.0), ("THRESHOLD", 100.0)]


# --------------------------------------------------------------- DELIVERY
def test_delivery_is_persisted_retried_and_never_duplicated(env, monkeypatch):
    db, rs, clock, svc = env
    b = make(svc, rs, limit=2, window_seconds=3600, warning_thresholds=[50])
    import rai_gateway.risk_intelligence.service as risk_service

    real = risk_service.project_operational_event
    state = {"fail": True, "calls": 0}

    def flaky(*a, **kw):
        state["calls"] += 1
        if state["fail"]:
            raise RuntimeError("webhook down")
        return real(*a, **kw)

    monkeypatch.setattr(risk_service, "project_operational_event", flaky)
    risk = RiskIntelligenceService(db)
    risk._budgets = BudgetService(db, clock=clock)
    risk.check_budgets(
        ai_system_id=rs["system"].id, runtime_identity_id=rs["identity"].id, tool_name="t"
    )
    db.commit()
    (ev,) = events(db, b)
    assert ev.delivery_status == "FAILED" and ev.delivery_attempts == 1
    assert "webhook down" in ev.delivery_error

    state["fail"] = False
    assert risk.deliver_threshold_events()["delivered"] == 1
    assert risk.deliver_threshold_events()["delivered"] == 0  # already delivered: no duplicate
    db.commit()
    (ev,) = events(db, b)
    assert ev.delivery_status == "DELIVERED" and ev.delivered_at is not None
    listed, total = svc.list_threshold_events(b.id, delivery_status="DELIVERED")
    assert total == 1 and "action" not in str(listed[0]).lower().replace("action_count", "")
