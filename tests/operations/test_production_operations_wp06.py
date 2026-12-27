"""RAI-WP06: health probes, metrics, alerts, HA reference, outage-drill negatives."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from sqlalchemy.exc import OperationalError

from rai_gateway.alert_integrations.service import AlertIntegrationService
from rai_gateway.core import health as health_module
from rai_gateway.events.alert_catalog import (
    ALERT_EVENT_GROUPS,
    ENFORCEMENT_DENY,
    event_type_matches,
)
from rai_gateway.provider_gateway.production.metrics import GatewayMetrics

REPO = Path(__file__).resolve().parents[2]
DOC = REPO / "docs" / "operations" / "PRODUCTION_OPERATIONS.md"
HA_VALUES = REPO / "deploy" / "helm" / "rai-control-plane" / "values-ha.yaml"
DEPLOY_TPL = (
    REPO / "deploy" / "helm" / "rai-control-plane" / "templates" / "deployment.yaml"
)
DRILL = REPO / "scripts" / "ops" / "outage_drill.sh"


def test_production_ops_doc_covers_acceptance() -> None:
    text = DOC.read_text(encoding="utf-8").lower()
    for needle in (
        "health",
        "ready",
        "metrics",
        "alert",
        "ha",
        "outage",
        "drill",
        "503",
    ):
        assert needle in text


def test_ha_values_enable_pdb_and_hpa() -> None:
    data = yaml.safe_load(HA_VALUES.read_text(encoding="utf-8"))
    assert data["replicaCount"] >= 2
    assert data["autoscaling"]["enabled"] is True
    assert data["autoscaling"]["minReplicas"] >= 2
    assert data["podDisruptionBudget"]["enabled"] is True
    assert data["podDisruptionBudget"]["minAvailable"] >= 1
    assert data["env"]["FAIL_CLOSED_ON_RAI_UNAVAILABLE"] == "true"


def test_helm_deployment_probes_use_health_and_ready() -> None:
    text = DEPLOY_TPL.read_text(encoding="utf-8")
    assert "path: /health" in text
    assert "path: /ready" in text
    assert "livenessProbe:" in text
    assert "readinessProbe:" in text


def test_outage_drill_script_exists() -> None:
    assert DRILL.is_file()
    text = DRILL.read_text(encoding="utf-8")
    assert "/health" in text
    assert "/ready" in text
    assert "503" in text


def test_liveness_and_ready_when_healthy(test_client) -> None:
    live = test_client.get("/health")
    assert live.status_code == 200
    assert live.json()["status"] == "healthy"

    ready = test_client.get("/ready")
    assert ready.status_code == 200
    body = ready.json()
    assert body["status"] == "ready"
    assert body["checks"]["postgresql"] == "ok"


def test_ready_returns_503_when_database_unavailable(test_client, monkeypatch) -> None:
    """Outage-drill negative: DB down → not_ready with HTTP 503."""

    class _Boom:
        def __enter__(self):
            raise OperationalError("SELECT 1", {}, Exception("db down"))

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(health_module.engine, "connect", lambda: _Boom())
    response = test_client.get("/ready")
    assert response.status_code == 503
    payload = response.json()
    assert payload["status"] == "not_ready"
    assert payload["checks"]["postgresql"] == "unavailable"

    # Liveness must remain up during dependency outage.
    assert test_client.get("/health").status_code == 200


def test_gateway_metrics_snapshot_shape() -> None:
    metrics = GatewayMetrics()
    metrics.record_request(gateway_overhead_ms=12, policy_decision_ms=3, error=False)
    metrics.record_request(gateway_overhead_ms=20, error=True)
    snap = metrics.snapshot().to_dict()
    assert snap["samples"] == 2
    assert "gateway_overhead_ms" in snap
    assert snap["error_rate"] == pytest.approx(0.5)


def test_alert_catalog_includes_enforcement_deny() -> None:
    assert event_type_matches("enforcement.*", ENFORCEMENT_DENY)
    types = {
        event["type"]
        for group in ALERT_EVENT_GROUPS
        for event in group.get("events", [])
    }
    assert "enforcement.*" in types or ENFORCEMENT_DENY in types


def test_alert_delivery_failure_recorded(db_session, monkeypatch) -> None:
    """Outage-drill negative: alert path records FAILED delivery."""

    def boom(self, row, **kwargs):
        raise RuntimeError("delivery down")

    monkeypatch.setattr(AlertIntegrationService, "_deliver_one", boom)
    # SSRF allowlist: resolve example.test to a public IP
    import socket

    from rai_gateway.sdk import webhooks

    public = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443))]
    monkeypatch.setattr(webhooks.socket, "getaddrinfo", lambda *a, **k: public)

    svc = AlertIntegrationService(db_session)
    row = svc.create_integration(
        name="Drill Slack",
        provider="slack",
        event_types=["enforcement.*"],
        config={"webhook_url": "https://hooks.example.test/slack"},
        custom_headers=None,
        created_by="wp06-drill",
    )
    svc.broadcast(
        event_type=ENFORCEMENT_DENY,
        payload={"reason_code": "DRILL"},
        event_id="drill-1",
    )
    listed = {i["id"]: i for i in svc.list_integrations()}
    assert listed[row["id"]]["last_event_status"] == "FAILED"
