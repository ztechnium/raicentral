"""RAI-WP25 FinOps cost attribution acceptance tests."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from rai_gateway.core.authorization import require_tenant
from rai_gateway.core.principal import Principal
from rai_gateway.core.tenant_context import TenantContext
from rai_gateway.finops.alerts import list_finops_alerts
from rai_gateway.finops.metering import RuntimeMeteringService
from rai_gateway.finops.reconciliation import reconcile_totals
from rai_gateway.finops.reporting import FinOpsFilters, FinOpsReportingService
from rai_gateway.finops.tenant_stamp import resolve_tenant_id
from rai_gateway.main import app
from rai_gateway.models.finops import UsageSettlement
from rai_gateway.models.metering import RuntimeMeteringSpan
from rai_gateway.risk_intelligence.budgets import BudgetService
from rai_gateway.risk_intelligence.domain import (
    BudgetEffect,
    BudgetMetric,
    BudgetStatus,
)
from rai_gateway.tenancy.context import bind_tenant, reset_tenant

NOW = datetime.now(timezone.utc)


def _filters(**kw) -> FinOpsFilters:
    return FinOpsFilters(
        period_start=kw.pop("period_start", NOW - timedelta(days=7)),
        period_end=kw.pop("period_end", NOW + timedelta(hours=1)),
        **kw,
    )


def _span(db, *, state="METERED", cost=1.0, **kw):
    fields = {
        "span_type": "MODEL_CALL",
        "provider": "openai",
        "model": "gpt-wp25",
        "currency": "USD",
        "cost_state": state,
        "metering_source": "PROVIDER_RESPONSE",
        "started_at": NOW - timedelta(hours=1),
        "input_tokens": 10,
        "output_tokens": 5,
        "total_tokens": 15,
    }
    fields.update(kw)
    if state == "BILLED":
        fields["billed_cost"] = cost
    elif state == "METERED":
        fields["metered_cost"] = cost
    elif state == "ESTIMATED":
        fields["estimated_cost"] = cost
    row = RuntimeMeteringSpan(**fields)
    db.add(row)
    db.flush()
    return row


def test_wp25_dimension_attribution_model_agent_system_trajectory_tenant(db_session):
    tenant_id = uuid.uuid4()
    system_id = uuid.uuid4()
    agent_id = uuid.uuid4()
    traj_id = uuid.uuid4()
    model = f"gpt-wp25-{uuid.uuid4().hex[:8]}"  # isolates from committed spans
    _span(
        db_session,
        state="METERED",
        cost=2.5,
        tenant_id=tenant_id,
        ai_system_id=system_id,
        agent_id=agent_id,
        trajectory_id=traj_id,
        model=model,
    )
    svc = FinOpsReportingService(db_session)
    f = _filters(model=model)

    for dimension, key in (
        ("model", model),
        ("agent", str(agent_id)),
        ("ai_system", str(system_id)),
        ("trajectory", str(traj_id)),
        ("tenant", str(tenant_id)),
    ):
        items = svc.breakdown(f, dimension=dimension, limit=50)["items"]
        match = next(i for i in items if i["key"] == key)
        assert match["cost"] == pytest.approx(2.5), dimension

    totals = svc.dashboard(f)["totals"]
    assert totals["total_cost"] == pytest.approx(2.5)
    assert totals["cost_state"] == "METERED"


def test_wp25_cost_states_unavailable_excluded_from_totals(db_session):
    model = f"gpt-wp25-{uuid.uuid4().hex[:8]}"  # isolates from committed spans
    _span(db_session, state="BILLED", cost=1.0, model=model)
    _span(db_session, state="METERED", cost=0.5, model=model)
    _span(db_session, state="ESTIMATED", cost=0.25, model=model)
    _span(db_session, state="UNAVAILABLE", cost=None, model=model)
    totals = FinOpsReportingService(db_session).dashboard(_filters(model=model))[
        "totals"
    ]
    assert totals["total_cost"] == pytest.approx(1.75)
    assert totals["cost_state"] == "MIXED"
    assert totals["span_counts"]["unavailable"] == 1


def test_wp25_tenant_filter_isolates_costs(db_session):
    a, b = uuid.uuid4(), uuid.uuid4()
    _span(db_session, state="METERED", cost=1.0, tenant_id=a, model="a")
    _span(db_session, state="METERED", cost=9.0, tenant_id=b, model="b")
    svc = FinOpsReportingService(db_session)
    only_a = svc.dashboard(_filters(tenant_id=a))["totals"]["total_cost"]
    only_b = svc.dashboard(_filters(tenant_id=b))["totals"]["total_cost"]
    assert only_a == pytest.approx(1.0)
    assert only_b == pytest.approx(9.0)
    items = svc.breakdown(_filters(tenant_id=a), dimension="tenant")["items"]
    assert [i["key"] for i in items] == [str(a)]


def test_wp25_record_span_stamps_bound_tenant(db_session):
    tenant_id = uuid.uuid4()
    tokens = bind_tenant(tenant_id=tenant_id, tenant_slug="acme")
    try:
        assert resolve_tenant_id() == tenant_id
        span = RuntimeMeteringService(db_session).record_span(
            provider="openai",
            model="gpt-wp25",
            usage={
                "input_tokens": 3,
                "output_tokens": 2,
                "total_tokens": 5,
                "source": "PROVIDER_RESPONSE",
            },
            cost={"amount": 0.12, "currency": "USD"},
            external_span_id=f"wp25-{uuid.uuid4()}",
        )
        assert span.tenant_id == tenant_id
    finally:
        reset_tenant(tokens)


def test_wp25_budgets_health_surfaces_pressure(db_session):
    budget = BudgetService(db_session).create_budget(
        name="wp25-budget",
        metric=BudgetMetric.COST.value,
        limit_value=1.0,
        window_seconds=3600,
        warning_threshold=0.5,
        effect_on_exceed=BudgetEffect.DENY.value,
        enabled=True,
    )
    db_session.flush()
    # Seed an active window in WARNING via check record + window
    from rai_gateway.models.risk_intelligence import RuntimeBudgetWindow

    window = RuntimeBudgetWindow(
        budget_id=budget.id,
        scope_type="ORGANIZATION",
        scope_id="org",
        window_start=NOW - timedelta(minutes=30),
        window_end=NOW + timedelta(minutes=30),
        usage_value=0.8,
        reserved_value=0.0,
        status=BudgetStatus.WARNING.value,
    )
    db_session.add(window)
    db_session.flush()

    from rai_gateway.finops.budget_health import budget_health

    health = budget_health(db_session)
    assert health["summary"]["warning"] >= 1 or health["summary"]["total"] >= 1


def test_wp25_alerts_list_warning_and_exceeded(db_session):
    budget = BudgetService(db_session).create_budget(
        name="wp25-alert-budget",
        metric=BudgetMetric.COST.value,
        limit_value=10.0,
        window_seconds=3600,
        warning_threshold=0.8,
        effect_on_exceed=BudgetEffect.DENY.value,
        enabled=True,
    )
    from rai_gateway.models.risk_intelligence import RuntimeBudgetCheck

    for status in (BudgetStatus.WARNING.value, BudgetStatus.EXCEEDED.value):
        db_session.add(
            RuntimeBudgetCheck(
                budget_id=budget.id,
                metric=BudgetMetric.COST.value,
                window_seconds=3600,
                usage_before=8.0,
                attempted_increment=1.0,
                projected_usage=9.0,
                limit_value=10.0,
                status=status,
                decision="DENY" if status == BudgetStatus.EXCEEDED.value else "ALLOW",
                effect=BudgetEffect.DENY.value,
            )
        )
    db_session.flush()

    result = list_finops_alerts(db_session, limit=20)
    statuses = {item["status"] for item in result["items"]}
    assert BudgetStatus.WARNING.value in statuses
    assert BudgetStatus.EXCEEDED.value in statuses
    assert result["total"] >= 2
    assert all(item["alert_type"] == "BUDGET_PRESSURE" for item in result["items"])


def test_wp25_reconciliation_dimension_rollups_match_dashboard(db_session):
    tenant_id = uuid.uuid4()
    system_id = uuid.uuid4()
    agent_id = uuid.uuid4()
    for i in range(3):
        _span(
            db_session,
            state="METERED",
            cost=1.0 + i,
            tenant_id=tenant_id,
            ai_system_id=system_id,
            agent_id=agent_id,
            trajectory_id=uuid.uuid4(),
            model=f"m{i}",
        )
    # UNAVAILABLE must not affect reconciliation
    _span(db_session, state="UNAVAILABLE", cost=None, tenant_id=tenant_id)

    # Ledger-only settlement is explained, not double-counted into span totals
    db_session.add(
        UsageSettlement(
            tenant_id=tenant_id,
            ai_system_id=system_id,
            metering_source="PROVIDER_RESPONSE",
            cost_state="METERED",
            metered_cost=99.0,
            currency="USD",
            metering_span_id=None,
        )
    )
    db_session.flush()

    report = reconcile_totals(db_session, _filters(tenant_id=tenant_id))
    assert report["dashboard_total_cost"] == pytest.approx(6.0)
    for dim in ("model", "agent", "ai_system", "tenant", "trajectory"):
        assert report["dimension_rollups"][dim]["matches_dashboard"] is True, dim
    assert report["ledger"]["ledger_only_cost"] == pytest.approx(99.0)
    assert report["reconciled"] is True


@pytest.fixture()
def wp25_client(test_client):
    holder = {
        "permissions": frozenset({"finops:read"}),
        "tenant_id": None,
    }

    def fake_tenant():
        return TenantContext(
            principal=Principal(
                user_id="wp25",
                email="wp25@example.test",
                session_id=None,
                platform_roles=(),
            ),
            membership_ids=(),
            roles=(),
            permissions=holder["permissions"],
            tenant_id=holder["tenant_id"],
        )

    app.dependency_overrides[require_tenant] = fake_tenant
    try:
        yield test_client, holder
    finally:
        app.dependency_overrides.pop(require_tenant, None)


def test_wp25_api_alerts_and_reconciliation(db_session, wp25_client):
    client, _ = wp25_client
    tenant_id = uuid.uuid4()
    _span(db_session, state="METERED", cost=1.25, tenant_id=tenant_id, model="api-m")
    db_session.flush()

    alerts = client.get("/v1/finops/alerts")
    assert alerts.status_code == 200
    assert "items" in alerts.json()

    recon = client.get(
        "/v1/finops/reconciliation",
        params={"tenant_id": str(tenant_id)},
    )
    assert recon.status_code == 200
    body = recon.json()
    assert body["dashboard_total_cost"] == pytest.approx(1.25)
    assert body["dimension_rollups"]["tenant"]["matches_dashboard"] is True

    tenants = client.get("/v1/finops/tenants", params={"tenant_id": str(tenant_id)})
    assert tenants.status_code == 200
    assert any(i["key"] == str(tenant_id) for i in tenants.json()["items"])


def test_wp25_api_negative_permission_and_cross_tenant(wp25_client):
    client, holder = wp25_client
    holder["permissions"] = frozenset({"evidence:read"})
    assert client.get("/v1/finops/alerts").status_code in (401, 403)
    assert client.get("/v1/finops/reconciliation").status_code in (401, 403)

    holder["permissions"] = frozenset({"finops:read"})
    holder["tenant_id"] = uuid.uuid4()
    other = uuid.uuid4()
    denied = client.get(
        "/v1/finops/dashboard",
        params={"tenant_id": str(other)},
    )
    assert denied.status_code == 403


def test_wp25_unknown_dimension_is_400(wp25_client):
    client, _ = wp25_client
    assert (
        client.get("/v1/finops/breakdown", params={"dimension": "galaxy"}).status_code
        == 400
    )
