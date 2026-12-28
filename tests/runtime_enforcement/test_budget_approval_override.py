"""Budget REQUIRE_APPROVAL override: evidence-bound, single-use, fail-closed.

Scenario B: refund budget 1000 EGP / 24h, REQUIRE_APPROVAL, Finance approver.
600 then 500 holds; wrong role rejected; Finance approves; the action resumes
exactly once and the 100 overage is counted and flagged.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from rai_gateway.approval.authorization import ApproverContext
from rai_gateway.approval.errors import ApprovalDeniedError as ApprovalError
from rai_gateway.approval.service import ApprovalService
from rai_gateway.models.approval import ApprovalRequest
from rai_gateway.models.risk_intelligence import (
    RuntimeBudgetCheck,
    RuntimeBudgetLedgerEntry,
    RuntimeBudgetReservation,
    RuntimeBudgetThresholdEvent,
    RuntimeBudgetWindow,
)
from rai_gateway.risk_intelligence.budgets import BudgetService
from rai_gateway.runtime_enforcement.domain import (
    EnforcementDecisionType,
    RuntimeEnforcementReasonCode,
)

from test_budget_runtime_wiring import (  # noqa: F401
    _budget,
    _request,
    _runtime,
    _usage,
    budgets,
)

FINANCE = ApproverContext(actor="fin@example.com", role="business_approver")
INTERN = ApproverContext(actor="intern@example.com", role="rai_officer")


def _refund_budget(budgets, stack, **extra):
    return _budget(
        budgets,
        stack,
        "refunds",
        "AMOUNT",
        1000,
        currency_code="EGP",
        enforcement_mode="MANDATORY",
        **({"approval_role": "business_approver"} | extra),
    )


def _refund(rt, stack, amount, key=None):
    return rt.enforce_and_execute(
        _request(
            stack,
            parameters={"amount": amount, "currency": "EGP"},
            idempotency_key=key,
        ),
        credential_secret=stack["credential_secret"],
    )


def _pending(db_session, result):
    db_session.expire_all()
    return db_session.get(ApprovalRequest, result.approval_request_id)


def _fix_effect(budget, db_session):
    # _budget() forces DENY via kwargs ordering; make the intent explicit.
    budget.effect_on_exceed = "REQUIRE_APPROVAL"
    db_session.commit()


def test_scenario_b_override_resumes_once_and_counts_overage(
    db_session, runtime_stack, fake_adapter, budgets
):
    b = _refund_budget(budgets, runtime_stack)
    _fix_effect(b, db_session)
    rt = _runtime(db_session, fake_adapter)

    assert _refund(rt, runtime_stack, 600).allowed is True
    held = _refund(rt, runtime_stack, 500)
    assert held.allowed is False
    assert held.effect == EnforcementDecisionType.REQUIRE_APPROVAL.value
    assert fake_adapter.invocation_count == 1
    assert _usage(db_session, b) == 600  # hold consumes nothing

    apr = _pending(db_session, held)
    env = apr.budget_override_envelope
    assert env["action_digest"] == apr.action_digest
    item = env["budgets"][0]
    assert item["budget_id"] == str(b.id)
    assert Decimal(item["used"]) == 600 and Decimal(item["limit"]) == 1000
    assert Decimal(item["projected"]) == 1100 and Decimal(item["exceeded_by"]) == 100
    assert item["currency"] == "EGP" and item["approval_role"] == "business_approver"

    # Still pending: a retry does not charge and reuses the same approval.
    again = _refund(rt, runtime_stack, 500)
    assert again.approval_request_id == held.approval_request_id
    assert _usage(db_session, b) == 600

    svc = ApprovalService(db_session)
    with pytest.raises(ApprovalError):
        svc.approve(apr.id, approver=INTERN)
    svc.approve(apr.id, approver=FINANCE)

    resumed = _refund(rt, runtime_stack, 500)
    assert resumed.allowed is True, resumed.human_explanation
    assert fake_adapter.invocation_count == 2
    assert _usage(db_session, b) == 1100  # overage counted, never hidden
    db_session.expire_all()
    assert db_session.get(ApprovalRequest, apr.id).status == "CONSUMED"
    check = (
        db_session.query(RuntimeBudgetCheck)
        .filter_by(budget_id=b.id)
        .order_by(RuntimeBudgetCheck.created_at.desc())
        .first()
    )
    assert check.decision == "ALLOW_FLAGGED"

    # Single use: the same approval cannot admit a second overage.
    second = _refund(rt, runtime_stack, 500)
    assert second.allowed is False
    assert second.approval_request_id != apr.id
    assert fake_adapter.invocation_count == 2
    assert _usage(db_session, b) == 1100


def test_rejected_approval_charges_nothing(
    db_session, runtime_stack, fake_adapter, budgets
):
    b = _refund_budget(budgets, runtime_stack)
    _fix_effect(b, db_session)
    rt = _runtime(db_session, fake_adapter)
    assert _refund(rt, runtime_stack, 900).allowed
    held = _refund(rt, runtime_stack, 300)
    ApprovalService(db_session).reject(
        held.approval_request_id, approver=FINANCE, decision_reason="no"
    )
    retry = _refund(rt, runtime_stack, 300)
    assert retry.allowed is False
    assert fake_adapter.invocation_count == 1
    assert _usage(db_session, b) == 900


def test_changed_budget_revision_invalidates_approval(
    db_session, runtime_stack, fake_adapter, budgets
):
    b = _refund_budget(budgets, runtime_stack)
    _fix_effect(b, db_session)
    rt = _runtime(db_session, fake_adapter)
    assert _refund(rt, runtime_stack, 600).allowed
    held = _refund(rt, runtime_stack, 500)
    ApprovalService(db_session).approve(held.approval_request_id, approver=FINANCE)

    BudgetService(db_session).update_budget(b.id, limit_value=1050)  # new revision
    db_session.commit()

    resumed = _refund(rt, runtime_stack, 500)
    assert resumed.allowed is False  # needs a fresh approval for the new revision
    assert fake_adapter.invocation_count == 1
    assert _usage(db_session, b) == 600


def test_overage_beyond_cap_is_not_covered(
    db_session, runtime_stack, fake_adapter, budgets
):
    b = _refund_budget(budgets, runtime_stack, max_allowed_overage=50)
    _fix_effect(b, db_session)
    rt = _runtime(db_session, fake_adapter)
    assert _refund(rt, runtime_stack, 600).allowed
    held = _refund(rt, runtime_stack, 500)  # breach of 100 > cap 50
    env = _pending(db_session, held).budget_override_envelope["budgets"][0]
    assert Decimal(env["max_allowed_overage"]) == 50
    ApprovalService(db_session).approve(held.approval_request_id, approver=FINANCE)
    resumed = _refund(rt, runtime_stack, 500)
    assert resumed.allowed is False
    assert fake_adapter.invocation_count == 1
    assert _usage(db_session, b) == 600


def test_missing_approver_route_fails_closed(
    db_session, runtime_stack, fake_adapter, budgets
):
    b = _refund_budget(budgets, runtime_stack, approval_role=None)
    _fix_effect(b, db_session)
    rt = _runtime(db_session, fake_adapter)
    assert _refund(rt, runtime_stack, 600).allowed
    before = (
        sum(
            1
            for r in db_session.query(ApprovalRequest).all()
            if r.budget_override_envelope
        )
    )
    res = _refund(rt, runtime_stack, 500)
    assert res.allowed is False
    assert (
        res.reason_code
        == RuntimeEnforcementReasonCode.BUDGET_APPROVAL_ROUTE_MISSING.value
    )
    assert fake_adapter.invocation_count == 1
    assert _usage(db_session, b) == 600
    assert (
        sum(
            1
            for r in db_session.query(ApprovalRequest).all()
            if r.budget_override_envelope
        )
        == before
    )
