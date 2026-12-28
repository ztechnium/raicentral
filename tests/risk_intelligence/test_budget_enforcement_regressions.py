"""Regression tests for verified budget-engine defects (V1-V9 in the enhanced plan).

docs/specs/budget-rules-finops-enhanced-plan.md
"""

from __future__ import annotations

import uuid

import pytest

from rai_gateway.models.risk_intelligence import (
    RuntimeBudget,
    RuntimeBudgetCheck,
    RuntimeBudgetLedgerEntry,
    RuntimeBudgetReservation,
    RuntimeBudgetThresholdEvent,
    RuntimeBudgetWindow,
)
from rai_gateway.risk_intelligence.budgets import BudgetService
from rai_gateway.risk_intelligence.domain import (
    BudgetEffect,
    BudgetMetric,
    BudgetReservationStatus,
    RiskScopeType,
)


@pytest.fixture()
def svc(db_session, runtime_stack):
    db_session.query(RuntimeBudget).update({RuntimeBudget.enabled: False})
    db_session.commit()
    yield BudgetService(db_session)
    # Leave no committed budgets behind for suites that enumerate all budgets.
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


def _system_budget(svc, system, name, metric, limit, effect="DENY", **extra):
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


def _usage(db, budget) -> float:
    db.expire_all()
    rows = (
        db.query(RuntimeBudgetWindow)
        .filter(RuntimeBudgetWindow.budget_id == budget.id)
        .all()
    )
    return sum(float(w.usage_value or 0) for w in rows)


def _check(svc, runtime_stack, **kw):
    return svc.check_and_consume(
        ai_system_id=runtime_stack["system"].id,
        runtime_identity_id=runtime_stack["identity"].id,
        **kw,
    )


# V1 / M01 -----------------------------------------------------------------
def test_tool_count_ignores_model_calls(db_session, runtime_stack, svc):
    system = runtime_stack["system"]
    action = _system_budget(svc, system, "actions", "ACTION_COUNT", 100)
    tools = _system_budget(svc, system, "tools", "TOOL_COUNT", 100)
    db_session.commit()

    for _ in range(2):  # model calls: no tool identity
        _check(svc, runtime_stack, model="gpt-x", operation_kind="MODEL_CALL")
    for _ in range(3):
        _check(svc, runtime_stack, tool_name="refund", operation_kind="TOOL_CALL")
    db_session.commit()

    assert _usage(db_session, action) == 5
    assert _usage(db_session, tools) == 3


def test_tool_count_not_applicable_is_not_unavailable(db_session, runtime_stack, svc):
    system = runtime_stack["system"]
    _system_budget(svc, system, "tools", "TOOL_COUNT", 1, enforcement_mode="MANDATORY")
    db_session.commit()
    res = _check(svc, runtime_stack, model="gpt-x", operation_kind="MODEL_CALL")
    assert res["deny"] is False
    assert res["checks"][0]["status"] == "NOT_APPLICABLE"


# V2 / E02 -----------------------------------------------------------------
def test_monitor_keeps_counting_past_limit(db_session, runtime_stack, svc):
    b = _system_budget(svc, runtime_stack["system"], "mon", "ACTION_COUNT", 2, "MONITOR")
    db_session.commit()
    for _ in range(4):
        res = _check(svc, runtime_stack, tool_name="t")
        assert res["deny"] is False
    db_session.commit()
    assert _usage(db_session, b) == 4
    assert res["checks"][0]["decision"] == "ALLOW_FLAGGED"
    assert res["monitor"] is True


def test_exact_boundary_allowed_then_exceeds(db_session, runtime_stack, svc):
    b = _system_budget(svc, runtime_stack["system"], "cap", "ACTION_COUNT", 2)
    db_session.commit()
    assert _check(svc, runtime_stack, tool_name="t")["deny"] is False
    assert _check(svc, runtime_stack, tool_name="t")["deny"] is False  # == limit
    assert _check(svc, runtime_stack, tool_name="t")["deny"] is True  # > limit
    db_session.commit()
    assert _usage(db_session, b) == 2


# V3 / E04 / E10 -----------------------------------------------------------
def test_denial_by_one_budget_leaves_no_phantom_usage(db_session, runtime_stack, svc):
    system = runtime_stack["system"]
    roomy = _system_budget(svc, system, "roomy", "ACTION_COUNT", 100)
    svc.create_budget(
        name="org tiny",
        scope_type=RiskScopeType.ORGANIZATION.value,
        scope_id="ORGANIZATION",
        metric="ACTION_COUNT",
        limit_value=1,
        window_seconds=86400,
        effect_on_exceed=BudgetEffect.DENY.value,
        enabled=True,
    )
    db_session.commit()
    assert _check(svc, runtime_stack, tool_name="t")["deny"] is False
    assert _check(svc, runtime_stack, tool_name="t")["deny"] is True
    db_session.commit()
    assert _usage(db_session, roomy) == 1  # not 2


def test_denial_leaves_no_reservation_on_sibling_budgets(db_session, runtime_stack, svc):
    system = runtime_stack["system"]
    _system_budget(svc, system, "cost roomy", "COST", 100)
    svc.create_budget(
        name="org cost tiny",
        scope_type=RiskScopeType.ORGANIZATION.value,
        scope_id="ORGANIZATION",
        metric="COST",
        limit_value=1,
        window_seconds=86400,
        effect_on_exceed=BudgetEffect.DENY.value,
        enabled=True,
    )
    db_session.commit()
    res = _check(svc, runtime_stack, cost=5.0, idempotency_key="k-deny")
    assert res["deny"] is True
    assert res["reservations"] == []
    db_session.expire_all()
    assert db_session.query(RuntimeBudgetReservation).count() == 0
    assert sum(w.reserved_value for w in db_session.query(RuntimeBudgetWindow)) == 0


def test_require_approval_holds_without_consuming(db_session, runtime_stack, svc):
    b = _system_budget(
        svc, runtime_stack["system"], "appr", "ACTION_COUNT", 1, "REQUIRE_APPROVAL"
    )
    db_session.commit()
    _check(svc, runtime_stack, tool_name="t")
    held = _check(svc, runtime_stack, tool_name="t")
    db_session.commit()
    assert held["require_approval"] is True
    assert _usage(db_session, b) == 1


# V5 / R09 -----------------------------------------------------------------
def test_missing_metered_value_keeps_hold_pending(db_session, runtime_stack, svc):
    b = _system_budget(svc, runtime_stack["system"], "cost", "COST", 50)
    db_session.commit()
    _check(svc, runtime_stack, cost=10.0, idempotency_key="k-pend")
    db_session.commit()
    out = svc.reconcile_reservations(idempotency_key="k-pend", settled_cost=None)
    db_session.commit()
    assert out[0]["status"] == BudgetReservationStatus.PENDING_RECONCILIATION.value
    db_session.expire_all()
    win = db_session.query(RuntimeBudgetWindow).filter_by(budget_id=b.id).one()
    assert win.reserved_value == 10.0  # still counted, not silently released
    # A later settlement still resolves it exactly once.
    svc.reconcile_reservations(idempotency_key="k-pend", settled_cost=7.0)
    svc.reconcile_reservations(idempotency_key="k-pend", settled_cost=7.0)
    db_session.commit()
    db_session.expire_all()
    win = db_session.query(RuntimeBudgetWindow).filter_by(budget_id=b.id).one()
    assert (win.reserved_value, win.usage_value) == (0.0, 7.0)


# V8 / M03 -----------------------------------------------------------------
@pytest.mark.parametrize("bad", ["NaN", "Infinity", "-5", -5, float("nan"), True, "abc"])
def test_invalid_amounts_are_unavailable_and_never_decrease(
    db_session, runtime_stack, svc, bad
):
    b = _system_budget(
        svc,
        runtime_stack["system"],
        "amt",
        "AMOUNT",
        1000,
        amount_parameter_path="refund.amount",
        currency_code="EGP",
        enforcement_mode="MANDATORY",
    )
    db_session.commit()
    ok = _check(
        svc, runtime_stack, tool_name="r",
        parameters={"refund": {"amount": 100}}, currency="EGP",
    )
    assert ok["deny"] is False
    res = _check(
        svc, runtime_stack, tool_name="r",
        parameters={"refund": {"amount": bad}}, currency="EGP",
    )
    db_session.commit()
    assert res["deny"] is True
    assert res["checks"][0]["reason"] == "BUDGET_MEASUREMENT_UNAVAILABLE"
    assert _usage(db_session, b) == 100


def test_zero_amount_is_a_valid_measurement(db_session, runtime_stack, svc):
    b = _system_budget(
        svc, runtime_stack["system"], "amt", "AMOUNT", 10,
        amount_parameter_path="amount", currency_code="EGP",
        enforcement_mode="MANDATORY",
    )
    db_session.commit()
    res = _check(svc, runtime_stack, tool_name="r", parameters={"amount": 0}, currency="EGP")
    assert res["deny"] is False
    assert res["checks"][0]["status"] == "OK"


# V9 / S04 -----------------------------------------------------------------
def test_more_than_500_candidates_do_not_drop_mandatory_budget(
    db_session, runtime_stack, svc
):
    system = runtime_stack["system"]
    other_identity = str(uuid.uuid4())
    db_session.add_all(
        RuntimeBudget(
            ai_system_id=system.id,
            name=f"noise-{i}",
            scope_type=RiskScopeType.RUNTIME_IDENTITY.value,
            scope_id=other_identity,
            metric="ACTION_COUNT",
            limit_value=10,
            window_seconds=3600,
            enabled=True,
        )
        for i in range(600)
    )
    db_session.commit()
    _system_budget(svc, system, "last", "ACTION_COUNT", 0, enforcement_mode="MANDATORY")
    db_session.commit()
    assert _check(svc, runtime_stack, tool_name="t")["deny"] is True


# WP3 currency ---------------------------------------------------------------
def test_currency_mismatch_denies_mandatory_and_skips_best_effort(
    db_session, runtime_stack, svc
):
    system = runtime_stack["system"]
    m = _system_budget(
        svc, system, "m", "AMOUNT", 1000, amount_parameter_path="amount",
        currency_code="EGP", enforcement_mode="MANDATORY",
    )
    res = _check(svc, runtime_stack, tool_name="r", parameters={"amount": 5}, currency="USD")
    assert res["deny"] is True
    assert res["checks"][0]["reason"] == "BUDGET_CURRENCY_MISMATCH"
    m.enforcement_mode = "BEST_EFFORT"
    db_session.commit()
    res = _check(svc, runtime_stack, tool_name="r", parameters={"amount": 5}, currency="USD")
    assert res["deny"] is False
    assert res["checks"][0]["decision"] == "SKIP"
    db_session.commit()
    assert _usage(db_session, m) == 0


def test_new_mandatory_financial_budget_requires_currency(runtime_stack, svc):
    with pytest.raises(ValueError, match="BUDGET_CURRENCY_REQUIRED"):
        _system_budget(
            svc, runtime_stack["system"], "x", "COST", 10, enforcement_mode="MANDATORY"
        )


def test_currency_is_forbidden_on_non_financial_metrics(runtime_stack, svc):
    with pytest.raises(ValueError, match="BUDGET_CURRENCY_NOT_APPLICABLE"):
        _system_budget(
            svc, runtime_stack["system"], "x", "ACTION_COUNT", 10, currency_code="USD"
        )


def test_legacy_currency_less_budget_is_flagged_not_guessed(db_session, runtime_stack, svc):
    b = _system_budget(svc, runtime_stack["system"], "legacy", "COST", 10)
    db_session.commit()
    assert b.currency_code is None
    assert b.currency_state == "LEGACY_UNSPECIFIED"
    payload = svc.serialize_budget(b)
    assert payload["currency_state"] == "LEGACY_UNSPECIFIED"
    assert payload["currency_code"] is None
