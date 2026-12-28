"""Decimal exactness, append-only ledger, addressed settlement and concurrency.

Runs on real PostgreSQL (the shared test engine), including multi-session
concurrency, because row locks and unique constraints are the mechanism under test.
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from rai_gateway.models.risk_intelligence import (
    RuntimeBudget,
    RuntimeBudgetCheck,
    RuntimeBudgetLedgerEntry,
    RuntimeBudgetReservation,
    RuntimeBudgetThresholdEvent,
    RuntimeBudgetWindow,
)
from rai_gateway.risk_intelligence.budgets import (
    BudgetIdempotencyConflict,
    BudgetService,
    parse_measurement,
)
from rai_gateway.risk_intelligence.domain import (
    BudgetReservationStatus,
    RiskScopeType,
)


@pytest.fixture()
def svc(db_session, runtime_stack):
    db_session.query(RuntimeBudget).update({RuntimeBudget.enabled: False})
    db_session.commit()
    yield BudgetService(db_session)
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


def _budget(svc, system, name, metric, limit, effect="DENY", **extra):
    return svc.create_budget(
        ai_system_id=system.id,
        name=name,
        scope_type=RiskScopeType.AI_SYSTEM.value,
        scope_id=str(system.id),
        metric=metric,
        limit_value=limit,
        window_seconds=86400,
        effect_on_exceed=effect,
        enabled=True,
        **extra,
    )


def _check(svc, rs, **kw):
    return svc.check_and_consume(
        ai_system_id=rs["system"].id, runtime_identity_id=rs["identity"].id, **kw
    )


def _windows(db, budget):
    db.expire_all()
    return db.query(RuntimeBudgetWindow).filter_by(budget_id=budget.id).all()


def _assert_ledger_consistent(db, svc, budget):
    for w in _windows(db, budget):
        report = svc.verify_window(w.id)
        assert report["consistent"], report


# ---------------------------------------------------------------- decimals
def test_parse_measurement_is_exact_and_rounds_tiny_values_up():
    assert parse_measurement(0.1) == Decimal("0.1")
    assert parse_measurement("0.000000000001") == Decimal("1e-12")
    assert parse_measurement(Decimal("1e-13")) == Decimal("1e-12")  # never zero
    assert parse_measurement(0) == 0
    assert parse_measurement(Decimal("1e30")) is None  # exceeds NUMERIC(38,12)


def test_repeated_decimal_increments_do_not_drift(db_session, runtime_stack, svc):
    b = _budget(
        svc, runtime_stack["system"], "amt", "AMOUNT", 1, amount_parameter_path="a",
        currency_code="EGP",
    )
    db_session.commit()
    for i in range(10):
        res = _check(svc, runtime_stack, tool_name="t", parameters={"a": "0.1"}, currency="EGP")
        assert res["deny"] is False, i
    (w,) = _windows(db_session, b)
    assert w.usage_value == Decimal("1")  # float would give 0.9999999999999999
    assert _check(svc, runtime_stack, tool_name="t", parameters={"a": "0.1"}, currency="EGP")["deny"]
    _assert_ledger_consistent(db_session, svc, b)


def test_tiny_cost_is_never_counted_as_zero(db_session, runtime_stack, svc):
    b = _budget(svc, runtime_stack["system"], "tiny", "COST", 1, currency_code="USD")
    db_session.commit()
    _check(svc, runtime_stack, cost="0.0000000000001", currency="USD")  # 1e-13
    db_session.commit()
    (w,) = _windows(db_session, b)
    assert w.reserved_value + w.usage_value > 0


# ------------------------------------------------------------------ ledger
def test_reserve_settle_release_keep_ledger_consistent(db_session, runtime_stack, svc):
    b = _budget(svc, runtime_stack["system"], "cost", "COST", 100, currency_code="USD")
    db_session.commit()
    _check(svc, runtime_stack, cost=5, currency="USD", idempotency_key="op-a")
    _check(svc, runtime_stack, cost=5, currency="USD", idempotency_key="op-b")
    _check(svc, runtime_stack, cost=5, currency="USD", idempotency_key="op-c")
    db_session.commit()
    _assert_ledger_consistent(db_session, svc, b)

    under = svc.reconcile_reservations(logical_operation_id="op-a", settled_cost=3)
    over = svc.reconcile_reservations(logical_operation_id="op-b", settled_cost=8)
    assert svc.release_reservations(logical_operation_id="op-c", reason="denied") == 1
    db_session.commit()

    assert under[0]["delta_value"] == -2.0 and under[0]["overrun"] is False
    assert over[0]["delta_value"] == 3.0 and over[0]["overrun"] is True
    (w,) = _windows(db_session, b)
    assert (w.usage_value, w.reserved_value) == (Decimal("11"), Decimal("0"))
    _assert_ledger_consistent(db_session, svc, b)
    kinds = [
        e.entry_type
        for e in db_session.query(RuntimeBudgetLedgerEntry).filter_by(budget_id=b.id)
    ]
    assert sorted(kinds) == sorted(["RESERVE"] * 3 + ["SETTLE"] * 2 + ["RELEASE"])


def test_settlement_is_exactly_once(db_session, runtime_stack, svc):
    b = _budget(svc, runtime_stack["system"], "cost", "COST", 100, currency_code="USD")
    db_session.commit()
    _check(svc, runtime_stack, cost=5, currency="USD", idempotency_key="once")
    db_session.commit()
    first = svc.reconcile_reservations(logical_operation_id="once", settled_cost=4)
    second = svc.reconcile_reservations(logical_operation_id="once", settled_cost=4)
    db_session.commit()
    assert len(first) == 1 and second == []
    (w,) = _windows(db_session, b)
    assert w.usage_value == Decimal("4")

    # DB-level backstop: a second terminal entry for the same reservation is refused.
    res = db_session.query(RuntimeBudgetReservation).filter_by(budget_id=b.id).one()
    with pytest.raises(IntegrityError):
        svc._ledger(b, w, "SETTLE", reservation=res, terminal=True)
    db_session.rollback()


def test_reservations_are_addressed_individually(db_session, runtime_stack, svc):
    system = runtime_stack["system"]
    b1 = _budget(svc, system, "c1", "COST", 100, currency_code="USD")
    b2 = _budget(svc, system, "c2", "COST", 100, currency_code="USD")
    db_session.commit()
    _check(svc, runtime_stack, cost=5, currency="USD", idempotency_key="shared")
    db_session.commit()
    r1 = db_session.query(RuntimeBudgetReservation).filter_by(budget_id=b1.id).one()
    svc.reconcile_reservations(reservation_ids=[r1.id], settled_cost=2)
    db_session.commit()
    db_session.expire_all()
    r2 = db_session.query(RuntimeBudgetReservation).filter_by(budget_id=b2.id).one()
    assert r2.status == BudgetReservationStatus.RESERVED.value  # sibling untouched
    with pytest.raises(ValueError):
        svc.reconcile_reservations(settled_cost=1)  # no address -> refused
    with pytest.raises(ValueError):
        svc.release_reservations()


def test_attempts_of_one_logical_operation_settle_independently(
    db_session, runtime_stack, svc
):
    b = _budget(svc, runtime_stack["system"], "cost", "COST", 100, currency_code="USD")
    db_session.commit()
    for attempt in ("1", "2"):
        _check(
            svc, runtime_stack, cost=5, currency="USD",
            idempotency_key=f"op-x-{attempt}", logical_operation_id="op-x", attempt_id=attempt,
        )
    db_session.commit()
    svc.reconcile_reservations(logical_operation_id="op-x", attempt_id="2", settled_cost=6)
    db_session.commit()
    db_session.expire_all()
    rows = {
        r.attempt_id: r.status
        for r in db_session.query(RuntimeBudgetReservation).filter_by(budget_id=b.id)
    }
    assert rows == {"1": "RESERVED", "2": "SETTLED"}


def test_pending_hold_is_not_releasable_and_correction_is_audited(
    db_session, runtime_stack, svc
):
    b = _budget(svc, runtime_stack["system"], "cost", "COST", 100, currency_code="USD")
    db_session.commit()
    _check(svc, runtime_stack, cost=10, currency="USD", idempotency_key="pend")
    db_session.commit()
    svc.reconcile_reservations(logical_operation_id="pend", settled_cost=None)
    svc.reconcile_reservations(logical_operation_id="pend", settled_cost=None)  # retry-safe
    db_session.commit()
    assert svc.release_reservations(logical_operation_id="pend") == 0
    res = db_session.query(RuntimeBudgetReservation).filter_by(budget_id=b.id).one()
    with pytest.raises(ValueError):
        svc.correct_pending_reservation(res.id, actual_value=4, actor="", reason="x")
    out = svc.correct_pending_reservation(
        res.id, actual_value=4, actor="finance@example.com", reason="invoice 42"
    )
    db_session.commit()
    assert out["settled_value"] == 4.0
    entry = (
        db_session.query(RuntimeBudgetLedgerEntry)
        .filter_by(budget_id=b.id, entry_type="SETTLE")
        .one()
    )
    assert (entry.actor, entry.reason) == ("finance@example.com", "invoice 42")
    _assert_ledger_consistent(db_session, svc, b)


def test_late_settlement_stays_in_original_window(db_session, runtime_stack, svc):
    from datetime import timedelta

    b = _budget(svc, runtime_stack["system"], "cost", "COST", 100, currency_code="USD")
    db_session.commit()
    _check(svc, runtime_stack, cost=7, currency="USD", idempotency_key="late")
    db_session.commit()
    # The clock moves on: the original window is now in the past.
    (orig,) = _windows(db_session, b)
    orig.window_start -= timedelta(days=3)
    orig.window_end -= timedelta(days=3)
    db_session.commit()

    svc.reconcile_reservations(logical_operation_id="late", settled_cost=7)
    svc.reconcile_reservations(logical_operation_id="late", settled_cost=7)  # duplicate
    db_session.commit()
    db_session.expire_all()
    (orig,) = _windows(db_session, b)
    assert (orig.usage_value, orig.reserved_value) == (Decimal("7"), Decimal("0"))
    assert svc._current_usage_snapshot(b)["current_usage"] == 0.0  # new window untouched


# ------------------------------------------------------------- idempotency
def test_logical_operation_replay_counts_once_and_conflict_is_rejected(
    db_session, runtime_stack, svc
):
    b = _budget(svc, runtime_stack["system"], "acts", "ACTION_COUNT", 100)
    db_session.commit()
    kw = dict(tool_name="t", logical_operation_id="op-1", attempt_id="1")
    first = _check(svc, runtime_stack, request_digest="d1", **kw)
    replay = _check(svc, runtime_stack, request_digest="d1", **kw)
    db_session.commit()
    assert first["deny"] is False and replay["deny"] is False
    assert replay["checks"][0]["idempotent_replay"] is True
    (w,) = _windows(db_session, b)
    assert w.usage_value == 1

    with pytest.raises(BudgetIdempotencyConflict):
        _check(svc, runtime_stack, request_digest="OTHER", **kw)
    db_session.rollback()
    # A new attempt of the same logical operation is a new admission.
    _check(svc, runtime_stack, tool_name="t", logical_operation_id="op-1", attempt_id="2", request_digest="d1")
    db_session.commit()
    (w,) = _windows(db_session, b)
    assert w.usage_value == 2


# ------------------------------------------------------------- concurrency
def _session_factory(db_session):
    return sessionmaker(autocommit=False, autoflush=False, bind=db_session.get_bind())


def _run_concurrently(factory, rs, n, **kw):
    barrier = threading.Barrier(n)

    def one(i: int):
        db = factory()
        try:
            barrier.wait(timeout=30)
            res = BudgetService(db).check_and_consume(
                ai_system_id=rs["system"].id,
                runtime_identity_id=rs["identity"].id,
                tool_name="t",
                **kw,
            )
            db.commit()
            return res["deny"]
        finally:
            db.close()

    with ThreadPoolExecutor(max_workers=n) as pool:
        return list(pool.map(one, range(n)))


def test_concurrent_calls_never_oversubscribe_shared_cap(db_session, runtime_stack, svc):
    b = _budget(svc, runtime_stack["system"], "cap", "ACTION_COUNT", 10)
    db_session.commit()
    denied = _run_concurrently(_session_factory(db_session), runtime_stack, 40)
    assert denied.count(False) == 10 and denied.count(True) == 30
    (w,) = _windows(db_session, b)
    assert w.usage_value == 10
    _assert_ledger_consistent(db_session, svc, b)


def test_concurrent_parent_child_is_atomic_and_deadlock_free(
    db_session, runtime_stack, svc
):
    system = runtime_stack["system"]
    parent = svc.create_budget(
        name="org", scope_type=RiskScopeType.ORGANIZATION.value, scope_id="ORGANIZATION",
        metric="ACTION_COUNT", limit_value=12, window_seconds=86400,
        effect_on_exceed="DENY", enabled=True,
    )
    child = _budget(svc, system, "child", "ACTION_COUNT", 8)
    db_session.commit()
    denied = _run_concurrently(_session_factory(db_session), runtime_stack, 30)
    admitted = denied.count(False)
    assert admitted == 8  # the tighter child caps; parent must not over-count denials
    (pw,) = _windows(db_session, parent)
    (cw,) = _windows(db_session, child)
    assert pw.usage_value == admitted and cw.usage_value == admitted
    _assert_ledger_consistent(db_session, svc, parent)
    _assert_ledger_consistent(db_session, svc, child)


def test_concurrent_cost_reservations_never_oversubscribe(db_session, runtime_stack, svc):
    b = _budget(svc, runtime_stack["system"], "cost", "COST", 10, currency_code="USD",
                enforcement_mode="MANDATORY")
    db_session.commit()
    n = 12
    barrier = threading.Barrier(n)
    factory = _session_factory(db_session)

    def one(i):
        db = factory()
        try:
            barrier.wait(timeout=30)
            r = BudgetService(db).check_and_consume(
                ai_system_id=runtime_stack["system"].id,
                runtime_identity_id=runtime_stack["identity"].id,
                cost=2, currency="USD", idempotency_key=f"c-{i}",
            )
            db.commit()
            return r["deny"]
        finally:
            db.close()

    with ThreadPoolExecutor(max_workers=n) as pool:
        denied = list(pool.map(one, range(n)))
    assert denied.count(False) == 5  # 5 x 2 == 10 == limit
    (w,) = _windows(db_session, b)
    assert w.reserved_value == 10
    _assert_ledger_consistent(db_session, svc, b)
