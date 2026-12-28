"""HTTP surface for the budget ledger and reservation corrections."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from rai_gateway.core.authorization import require_tenant
from rai_gateway.core.principal import Principal
from rai_gateway.core.tenant_context import TenantContext
from rai_gateway.main import app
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

PREFIX = "/v1/risk"


@pytest.fixture()
def api(test_client, db_session, runtime_stack):
    holder = {"permissions": frozenset({"risk:read", "risk:manage"}), "user": "alice"}

    def fake_tenant():
        return TenantContext(
            principal=Principal(
                user_id=holder["user"],
                email="alice@example.test",
                session_id=None,
                platform_roles=("platform_admin",),
            ),
            membership_ids=(),
            roles=(),
            permissions=holder["permissions"],
            tenant_id=None,
        )

    db_session.query(RuntimeBudget).update({RuntimeBudget.enabled: False})
    db_session.commit()
    app.dependency_overrides[require_tenant] = fake_tenant
    try:
        yield test_client, holder
    finally:
        app.dependency_overrides.pop(require_tenant, None)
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


def _pending_reservation(db_session, runtime_stack, key="api-1"):
    svc = BudgetService(db_session)
    budget = svc.create_budget(
        ai_system_id=runtime_stack["system"].id,
        name="cost",
        scope_type=RiskScopeType.AI_SYSTEM.value,
        scope_id=str(runtime_stack["system"].id),
        metric="COST",
        limit_value=100,
        window_seconds=86400,
        effect_on_exceed="DENY",
        currency_code="USD",
        enabled=True,
    )
    db_session.commit()
    svc.check_and_consume(
        ai_system_id=runtime_stack["system"].id,
        runtime_identity_id=runtime_stack["identity"].id,
        cost=10, currency="USD", idempotency_key=key,
    )
    db_session.commit()
    res = db_session.query(RuntimeBudgetReservation).filter_by(budget_id=budget.id).one()
    res.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db_session.commit()
    return budget, res


def test_expire_list_correct_flow_with_server_side_actor(api, db_session, runtime_stack):
    client, holder = api
    budget, res = _pending_reservation(db_session, runtime_stack)

    swept = client.post(f"{PREFIX}/budget-reservations/expire")
    assert swept.status_code == 200, swept.text
    assert swept.json()["expired"] == 1

    listing = client.get(
        f"{PREFIX}/budget-reservations",
        params={"status": "PENDING_RECONCILIATION", "budget_id": str(budget.id)},
    ).json()
    assert listing["total"] == 1 and listing["items"][0]["id"] == str(res.id)

    # The actor is the authenticated principal; a spoofed body field is ignored.
    ok = client.post(
        f"{PREFIX}/budget-reservations/{res.id}/correct",
        json={"actual_value": 4, "reason": "invoice 42", "actor": "mallory"},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["settled_value"] == 4.0
    entry = (
        db_session.query(RuntimeBudgetLedgerEntry)
        .filter_by(budget_id=budget.id, entry_type="SETTLE")
        .one()
    )
    assert entry.actor == "alice" and entry.reason == "invoice 42"

    # Second correction: nothing pending any more.
    again = client.post(
        f"{PREFIX}/budget-reservations/{res.id}/correct",
        json={"actual_value": 4, "reason": "again please"},
    )
    assert again.status_code == 404

    ledger = client.get(f"{PREFIX}/budgets/{budget.id}/ledger").json()
    assert {e["entry_type"] for e in ledger["items"]} >= {"RESERVE", "PENDING", "SETTLE"}
    verify = client.get(f"{PREFIX}/budgets/{budget.id}/ledger/verify").json()
    assert verify["consistent"] is True


def test_read_only_caller_cannot_mutate(api, db_session, runtime_stack):
    client, holder = api
    _, res = _pending_reservation(db_session, runtime_stack, key="api-ro")
    holder["permissions"] = frozenset({"risk:read"})
    assert client.post(f"{PREFIX}/budget-reservations/expire").status_code == 403
    assert (
        client.post(
            f"{PREFIX}/budget-reservations/{res.id}/correct",
            json={"actual_value": 1, "reason": "nope nope"},
        ).status_code
        == 403
    )
    assert client.get(f"{PREFIX}/budget-reservations").status_code == 200
    db_session.expire_all()
    assert db_session.get(RuntimeBudgetReservation, res.id).status == "RESERVED"


@pytest.mark.parametrize(
    "body",
    [
        {"actual_value": -1, "reason": "negative"},
        {"actual_value": 1, "reason": ""},
        {"actual_value": "NaN", "reason": "not finite"},
    ],
)
def test_invalid_corrections_are_rejected(api, db_session, runtime_stack, body):
    client, _ = api
    _, res = _pending_reservation(db_session, runtime_stack, key="api-bad")
    client.post(f"{PREFIX}/budget-reservations/expire")
    r = client.post(f"{PREFIX}/budget-reservations/{res.id}/correct", json=body)
    assert r.status_code == 422


def _create(client, runtime_stack, **kw):
    body = {
        "ai_system_id": str(runtime_stack["system"].id),
        "name": "api budget",
        "scope_type": "AI_SYSTEM",
        "scope_id": str(runtime_stack["system"].id),
        "metric": "ACTION_COUNT",
        "limit_value": 10,
        "effect_on_exceed": "DENY",
    }
    body.update(kw)
    return client.post(f"{PREFIX}/budgets", json=body)


def test_create_persists_window_spec_and_thresholds_and_reopens_intact(api, runtime_stack):
    client, _ = api
    r = _create(
        client, runtime_stack,
        window_type="CALENDAR", calendar_unit="MONTH", timezone="Africa/Cairo",
        warning_thresholds=[50, 80, 100],
    )
    assert r.status_code == 200, r.text
    got = client.get(f"{PREFIX}/budgets/{r.json()['id']}").json()
    assert (got["window_type"], got["calendar_unit"], got["timezone"]) == (
        "CALENDAR", "MONTH", "Africa/Cairo",
    )
    assert got["warning_thresholds"] == [50.0, 80.0, 100.0]
    assert got["warning_thresholds_configured"] is True
    assert got["reset_at"] is not None and got["never_resets"] is False

    life = _create(client, runtime_stack, name="life", window_type="LIFETIME").json()
    assert life["window_type"] == "LIFETIME" and life["never_resets"] is True
    assert life["reset_at"] is None

    legacy = _create(client, runtime_stack, name="legacy", window_seconds=3600).json()
    assert legacy["window_type"] == "FIXED" and legacy["window_seconds"] == 3600
    # An omitted window keeps the historical default.
    default = _create(client, runtime_stack, name="default").json()
    assert (default["window_type"], default["window_seconds"]) == ("FIXED", 3600)


@pytest.mark.parametrize(
    "extra, code",
    [
        ({"window_type": "CALENDAR", "calendar_unit": "DAY"}, "BUDGET_WINDOW_INVALID"),
        ({"window_type": "CALENDAR", "calendar_unit": "DAY", "timezone": "Mars/Base"}, "BUDGET_WINDOW_INVALID"),
        ({"window_type": "ROLLING", "window_seconds": 5}, "BUDGET_WINDOW_INVALID"),
        ({"warning_thresholds": [90, 10]}, "BUDGET_THRESHOLDS_INVALID"),
    ],
)
def test_invalid_window_or_thresholds_return_422_with_stable_code(api, runtime_stack, extra, code):
    client, _ = api
    r = _create(client, runtime_stack, **extra)
    assert r.status_code == 422 and code in r.text


def test_editing_the_period_of_a_used_rule_is_refused_over_http(api, db_session, runtime_stack):
    client, _ = api
    created = _create(client, runtime_stack, window_seconds=3600).json()
    BudgetService(db_session).check_and_consume(
        ai_system_id=runtime_stack["system"].id,
        runtime_identity_id=runtime_stack["identity"].id,
        tool_name="t",
    )
    db_session.commit()
    r = client.patch(f"{PREFIX}/budgets/{created['id']}", json={"window_type": "LIFETIME"})
    assert r.status_code == 422 and "BUDGET_WINDOW_CHANGE_BLOCKED" in r.text
    ok = client.patch(f"{PREFIX}/budgets/{created['id']}", json={"warning_thresholds": [25, 75]})
    assert ok.status_code == 200 and ok.json()["warning_thresholds"] == [25.0, 75.0]


def test_threshold_events_endpoint_and_retry(api, db_session, runtime_stack):
    client, holder = api
    created = _create(client, runtime_stack, limit_value=2, warning_thresholds=[50]).json()
    BudgetService(db_session).check_and_consume(
        ai_system_id=runtime_stack["system"].id,
        runtime_identity_id=runtime_stack["identity"].id,
        tool_name="t",
    )
    db_session.commit()
    listing = client.get(f"{PREFIX}/budgets/{created['id']}/threshold-events").json()
    assert listing["total"] == 1
    ev = listing["items"][0]
    assert (ev["event_kind"], ev["threshold_pct"], ev["delivery_status"]) == ("THRESHOLD", 50.0, "PENDING")
    assert client.post(f"{PREFIX}/budget-threshold-events/retry").json()["delivered"] == 1
    again = client.get(
        f"{PREFIX}/budgets/{created['id']}/threshold-events", params={"delivery_status": "DELIVERED"}
    ).json()
    assert again["total"] == 1
    holder["permissions"] = frozenset({"risk:read"})
    assert client.post(f"{PREFIX}/budget-threshold-events/retry").status_code == 403


def test_preview_endpoint_is_read_only_and_read_permission_only(
    api, db_session, runtime_stack
):
    client, holder = api
    holder["permissions"] = frozenset({"risk:read"})  # no manage needed
    BudgetService(db_session).create_budget(
        ai_system_id=runtime_stack["system"].id,
        name="act",
        scope_type=RiskScopeType.AI_SYSTEM.value,
        scope_id=str(runtime_stack["system"].id),
        metric="ACTION_COUNT",
        limit_value=5,
        window_seconds=86400,
        enabled=True,
    )
    db_session.commit()
    body = {
        "ai_system_id": str(runtime_stack["system"].id),
        "runtime_identity_id": str(runtime_stack["identity"].id),
    }
    r = client.post(f"{PREFIX}/budgets/preview", json=body)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["read_only"] is True and out["outcome"] == "ALLOW"
    assert out["controls"][0]["headroom"] == 5
    assert db_session.query(RuntimeBudgetWindow).count() == 0
    assert db_session.query(RuntimeBudgetCheck).count() == 0

    holder["permissions"] = frozenset()
    assert client.post(f"{PREFIX}/budgets/preview", json=body).status_code == 403
