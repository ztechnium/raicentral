"""POST /v1/risk/budgets/preview: a pure read of the budget controls (A03)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from rai_gateway.models.approval import ApprovalRequest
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

_WRITE_TABLES = (
    RuntimeBudgetWindow,
    RuntimeBudgetCheck,
    RuntimeBudgetLedgerEntry,
    RuntimeBudgetReservation,
    RuntimeBudgetThresholdEvent,
    ApprovalRequest,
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


def _counts(db):
    return {m.__name__: db.query(m).count() for m in _WRITE_TABLES}


def _make(svc, stack, name, metric, limit, **extra):
    return svc.create_budget(
        ai_system_id=stack["system"].id,
        name=name,
        scope_type=RiskScopeType.AI_SYSTEM.value,
        scope_id=str(stack["system"].id),
        metric=metric,
        limit_value=limit,
        window_seconds=86400,
        enabled=True,
        **extra,
    )


def _preview(db, stack, **kw):
    return RiskIntelligenceService(db).preview_budgets(
        ai_system_id=stack["system"].id,
        runtime_identity_id=stack["identity"].id,
        **kw,
    )


def test_preview_reports_headroom_and_writes_nothing(db_session, runtime_stack, svc):
    _make(svc, runtime_stack, "refunds", "AMOUNT", 1000,
          currency_code="EGP", enforcement_mode="MANDATORY",
          effect_on_exceed="REQUIRE_APPROVAL", warning_thresholds=[50, 80, 100])
    db_session.commit()
    before = _counts(db_session)

    out = _preview(db_session, runtime_stack, amount=600, currency="EGP")
    assert out["read_only"] is True and out["outcome"] == "ALLOW"
    (ctl,) = out["controls"]
    assert ctl["limit_value"] == 1000 and ctl["used"] == 0
    assert ctl["headroom"] == 1000 and ctl["headroom_after"] == 400
    assert ctl["thresholds_crossed"] == [50]
    assert _counts(db_session) == before  # no window, check, ledger, alert, approval

    over = _preview(db_session, runtime_stack, amount=1500, currency="EGP")
    assert over["outcome"] == "REQUIRE_APPROVAL"
    assert over["approval_envelope"]["budgets"][0]["exceeded_by"] == "500.000000000000" or Decimal(
        over["approval_envelope"]["budgets"][0]["exceeded_by"]
    ) == 500
    assert _counts(db_session) == before


def test_preview_flags_missing_measurement_and_skips_disabled(
    db_session, runtime_stack, svc
):
    _make(svc, runtime_stack, "mandatory", "AMOUNT", 100,
          currency_code="EGP", enforcement_mode="MANDATORY")
    _make(svc, runtime_stack, "off", "AMOUNT", 1, enforcement_mode="MANDATORY",
          currency_code="EGP").enabled = False
    db_session.commit()
    before = _counts(db_session)
    out = _preview(db_session, runtime_stack)  # no amount supplied
    assert out["outcome"] == "DENY"
    assert out["missing_measurement"]
    assert out["applicable_budget_count"] == 1  # disabled rule is not evaluated
    assert _counts(db_session) == before


def test_preview_sees_real_usage_without_consuming(db_session, runtime_stack, svc):
    b = _make(svc, runtime_stack, "act", "ACTION_COUNT", 2)
    db_session.commit()
    kw = dict(ai_system_id=runtime_stack["system"].id,
              runtime_identity_id=runtime_stack["identity"].id)
    svc.check_and_consume(**kw)
    db_session.commit()
    out = _preview(db_session, runtime_stack)
    assert out["controls"][0]["used"] == 1
    for _ in range(3):
        _preview(db_session, runtime_stack)
    db_session.expire_all()
    usage = sum(w.usage_value for w in db_session.query(RuntimeBudgetWindow).filter_by(budget_id=b.id))
    assert usage == 1
