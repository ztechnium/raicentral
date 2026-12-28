"""End-to-end budget wiring through the governed runtime, with a counting fake downstream.

Proves what the unit tests cannot: a denied action never reaches the downstream
(invocation count stays put), admitted actions are counted once, and a retried
logical operation neither double-counts nor can be reused for a different action.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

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
    BudgetReservationStatus,
    RiskScopeType,
)
from rai_gateway.runtime_enforcement.adapters.base import RuntimeAdapterRegistry
from rai_gateway.runtime_enforcement.domain import (
    RuntimeActionRequest,
    RuntimeActionTarget,
    RuntimeEnforcementReasonCode,
)
from rai_gateway.runtime_enforcement.service import RuntimeEnforcementService


@pytest.fixture()
def budgets(db_session, runtime_stack):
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


def _runtime(db_session, fake_adapter):
    return RuntimeEnforcementService(
        db_session, adapter_registry=RuntimeAdapterRegistry([fake_adapter])
    )


def _request(stack, **kw) -> RuntimeActionRequest:
    base = dict(
        integration_type="mcp",
        integration_id=stack["mcp"].id,
        tool_id=stack["submit_tool"].id,
        target=RuntimeActionTarget(type="PurchaseOrder"),
        parameters={"supplier": "SUP-1"},
        delegation_id=stack["delegation"].id,
    )
    base.update(kw)
    return RuntimeActionRequest(**base)


def _budget(svc, stack, name, metric, limit, **extra):
    return svc.create_budget(
        ai_system_id=stack["system"].id,
        name=name,
        scope_type=RiskScopeType.AI_SYSTEM.value,
        scope_id=str(stack["system"].id),
        metric=metric,
        limit_value=limit,
        window_seconds=86400,
        effect_on_exceed="DENY",
        enabled=True,
        **extra,
    )


def _usage(db, budget) -> Decimal:
    db.expire_all()
    return sum(
        (
            w.usage_value
            for w in db.query(RuntimeBudgetWindow).filter_by(budget_id=budget.id)
        ),
        Decimal(0),
    )


def test_denied_actions_never_reach_downstream(
    db_session, runtime_stack, fake_adapter, budgets
):
    actions = _budget(budgets, runtime_stack, "actions", "ACTION_COUNT", 2)
    tools = _budget(budgets, runtime_stack, "tools", "TOOL_COUNT", 3)
    db_session.commit()
    rt = _runtime(db_session, fake_adapter)
    cred = runtime_stack["credential_secret"]

    for _ in range(2):
        res = rt.enforce_and_execute(_request(runtime_stack), credential_secret=cred)
        assert res.allowed is True, res.human_explanation
    assert fake_adapter.invocation_count == 2

    blocked = rt.enforce_and_execute(_request(runtime_stack), credential_secret=cred)
    assert blocked.allowed is False
    assert blocked.reason_code == RuntimeEnforcementReasonCode.BUDGET_EXCEEDED.value
    assert blocked.execution_attempted is False
    assert fake_adapter.invocation_count == 2  # downstream untouched by the denial
    # No phantom usage from the denied call on either budget.
    assert _usage(db_session, actions) == 2
    assert _usage(db_session, tools) == 2


def test_amount_budget_blocks_second_refund_and_mismatched_currency(
    db_session, runtime_stack, fake_adapter, budgets
):
    refunds = _budget(
        budgets, runtime_stack, "refunds", "AMOUNT", 1000,
        currency_code="EGP", enforcement_mode="MANDATORY",
    )
    db_session.commit()
    rt = _runtime(db_session, fake_adapter)
    cred = runtime_stack["credential_secret"]

    def refund(amount, currency="EGP"):
        return rt.enforce_and_execute(
            _request(runtime_stack, parameters={"amount": amount, "currency": currency}),
            credential_secret=cred,
        )

    assert refund(600).allowed is True
    assert refund(500).allowed is False  # 1100 > 1000
    assert refund(5, "USD").allowed is False  # never mixed into an EGP budget
    assert refund("NaN").allowed is False  # invalid amount is unavailable, not zero
    assert refund(-50).allowed is False  # negative can never lower the counter
    assert fake_adapter.invocation_count == 1
    assert _usage(db_session, refunds) == 600
    assert refund(400).allowed is True  # exactly at the limit is allowed
    assert _usage(db_session, refunds) == 1000


def test_retry_with_same_idempotency_key_counts_once_and_other_action_is_refused(
    db_session, runtime_stack, fake_adapter, budgets
):
    actions = _budget(budgets, runtime_stack, "actions", "ACTION_COUNT", 10)
    db_session.commit()
    rt = _runtime(db_session, fake_adapter)
    cred = runtime_stack["credential_secret"]

    first = rt.enforce_and_execute(
        _request(runtime_stack, idempotency_key="po-1"), credential_secret=cred
    )
    retry = rt.enforce_and_execute(
        _request(runtime_stack, idempotency_key="po-1"), credential_secret=cred
    )
    assert first.allowed is True and retry.allowed is True
    assert fake_adapter.invocation_count == 1  # executed at most once
    assert _usage(db_session, actions) == 1

    other = rt.enforce_and_execute(
        _request(runtime_stack, idempotency_key="po-1", parameters={"supplier": "SUP-2"}),
        credential_secret=cred,
    )
    assert other.allowed is False
    assert fake_adapter.invocation_count == 1
    assert _usage(db_session, actions) == 1


def test_budget_digest_conflict_maps_to_duplicate_action(
    db_session, runtime_stack, fake_adapter, budgets
):
    """A logical operation already admitted for another action is refused, no dispatch."""
    actions = _budget(budgets, runtime_stack, "actions", "ACTION_COUNT", 10)
    db_session.commit()
    # Another path admitted logical op "po-9" for a different action digest.
    budgets.check_and_consume(
        ai_system_id=runtime_stack["system"].id,
        runtime_identity_id=runtime_stack["identity"].id,
        tool_name="t",
        logical_operation_id="po-9",
        request_digest="digest-of-some-other-action",
    )
    db_session.commit()
    res = _runtime(db_session, fake_adapter).enforce_and_execute(
        _request(runtime_stack, idempotency_key="po-9"),
        credential_secret=runtime_stack["credential_secret"],
    )
    assert res.allowed is False
    assert res.reason_code == RuntimeEnforcementReasonCode.DUPLICATE_RUNTIME_ACTION.value
    assert fake_adapter.invocation_count == 0
    assert _usage(db_session, actions) == 1  # only the earlier admission


# --- settlement addressing -------------------------------------------------
def test_receipt_settles_only_its_own_reservations(db_session, runtime_stack, budgets):
    system = runtime_stack["system"]
    b1 = _budget(budgets, runtime_stack, "c1", "COST", 100, currency_code="USD")
    b2 = _budget(budgets, runtime_stack, "c2", "COST", 100, currency_code="USD")
    db_session.commit()
    kw = dict(ai_system_id=system.id, runtime_identity_id=runtime_stack["identity"].id)
    # Two unrelated actions that (wrongly) share one correlation id.
    one = budgets.check_and_consume(
        cost=5, currency="USD", idempotency_key="corr", logical_operation_id="act-1", **kw
    )
    two = budgets.check_and_consume(
        cost=7, currency="USD", idempotency_key="corr-2", logical_operation_id="act-2", **kw
    )
    db_session.commit()

    receipt = SimpleNamespace(
        id=None,
        idempotency_key="act-1",
        correlation_id="corr",
        policy_decision={"budget_checks": one["checks"]},
    )
    settlement = SimpleNamespace(
        metered_cost=Decimal("4"), billed_cost=None, actual_cost=None,
        total_tokens=None, metering_span_id=None,
    )
    RuntimeEnforcementService(db_session)._reconcile_budget_reservations(
        receipt, settlement
    )
    db_session.commit()
    db_session.expire_all()
    status = {
        r.logical_operation_id: r.status
        for r in db_session.query(RuntimeBudgetReservation)
    }
    assert status["act-1"] == BudgetReservationStatus.SETTLED.value
    assert status["act-2"] == BudgetReservationStatus.RESERVED.value  # untouched
    assert two["reservations"]  # act-2 really holds capacity


def test_expired_hold_becomes_pending_and_keeps_counting(
    db_session, runtime_stack, budgets
):
    b = _budget(budgets, runtime_stack, "cost", "COST", 100, currency_code="USD")
    db_session.commit()
    budgets.check_and_consume(
        ai_system_id=runtime_stack["system"].id,
        runtime_identity_id=runtime_stack["identity"].id,
        cost=10, currency="USD", idempotency_key="stale",
    )
    db_session.commit()
    fresh = budgets.expire_stale_reservations()
    assert fresh == []  # not yet expired

    res = db_session.query(RuntimeBudgetReservation).filter_by(budget_id=b.id).one()
    res.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db_session.commit()
    swept = budgets.expire_stale_reservations()
    again = budgets.expire_stale_reservations()
    db_session.commit()
    assert len(swept) == 1 and again == []
    db_session.expire_all()
    win = db_session.query(RuntimeBudgetWindow).filter_by(budget_id=b.id).one()
    assert win.reserved_value == Decimal(10)  # still counted, never silently freed
    assert budgets.verify_window(win.id)["consistent"]
    pending = budgets.list_reservations(status="PENDING_RECONCILIATION")[1]
    assert pending == 1
