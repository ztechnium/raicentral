"""RAI-WP02: reproducible authorization P50/P95/P99 and throughput."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest

from rai_gateway.operations.authorization_perf import (
    AuthorizationPerfReport,
    HardwareProfile,
    measure_scenario,
    merge_worker_samples,
    percentile,
    throughput_rps,
)
from rai_gateway.policy.domain import PolicyEffect
from rai_gateway.policy.service import PolicyCollectionService
from rai_gateway.runtime_enforcement.adapters.base import RuntimeAdapterRegistry
from rai_gateway.runtime_enforcement.domain import (
    RuntimeActionRequest,
    RuntimeActionTarget,
    RuntimeEnforcementReasonCode,
)
from rai_gateway.runtime_enforcement.service import RuntimeEnforcementService
from runtime_enforcement.fakes import FakeAdapter

ROOT = Path(__file__).resolve().parents[2]
PERF_DOC = ROOT / "docs" / "operations" / "AUTHORIZATION_PERFORMANCE.md"
SAMPLE_REPORT = (
    ROOT / "docs" / "operations" / "perf" / "authorization_bench_sample.json"
)


def _request(stack, **kwargs) -> RuntimeActionRequest:
    defaults = {
        "integration_type": "mcp",
        "integration_id": stack["mcp"].id,
        "tool_id": stack["submit_tool"].id,
        "target": RuntimeActionTarget(type="PurchaseOrder"),
        "parameters": {"supplier": "SUP-104", "amount": 50000, "currency": "EGP"},
        "delegation_id": stack["delegation"].id,
    }
    defaults.update(kwargs)
    return RuntimeActionRequest(**defaults)


def _svc(db_session, fake_adapter: FakeAdapter) -> RuntimeEnforcementService:
    return RuntimeEnforcementService(
        db_session, adapter_registry=RuntimeAdapterRegistry([fake_adapter])
    )


# ---------------------------------------------------------------------------
# Metrics helpers
# ---------------------------------------------------------------------------


def test_percentile_odd_even_and_bounds():
    assert percentile([10, 20, 30], 50) == 20
    assert percentile([1, 2, 3, 4], 100) == 4
    assert percentile([1, 2, 3, 4], 0) == 1


def test_percentile_rejects_empty_and_invalid_pct():
    with pytest.raises(ValueError):
        percentile([], 50)
    with pytest.raises(ValueError):
        percentile([1.0], -1)
    with pytest.raises(ValueError):
        percentile([1.0], 101)


def test_throughput_and_measure_scenario_negative_concurrency():
    assert throughput_rps(100, 2.0) == 50.0
    with pytest.raises(ValueError):
        throughput_rps(1, 0)
    with pytest.raises(ValueError):
        measure_scenario("x", iterations=1, concurrency=0, invoke=lambda i: "allow")


def test_merge_worker_samples_computes_throughput_on_wall_clock():
    report = merge_worker_samples(
        "parallel",
        concurrency=2,
        worker_samples_ms=[[10.0, 12.0], [11.0, 13.0]],
        worker_outcomes=[{"allow": 2}, {"allow": 2}],
        wall_elapsed_s=0.1,
    )
    assert report.iterations == 4
    assert report.concurrency == 2
    assert report.throughput_rps == pytest.approx(40.0)
    assert report.outcomes["allow"] == 4


# ---------------------------------------------------------------------------
# Docs / published sample
# ---------------------------------------------------------------------------


def test_authorization_performance_runbook_defines_profile_and_metrics():
    text = PERF_DOC.read_text(encoding="utf-8")
    for needle in (
        "P50",
        "P95",
        "P99",
        "throughput",
        "hardware",
        "concurrency",
        "policy load",
        "negative",
    ):
        assert needle.lower() in text.lower()


def test_sample_report_publishes_percentiles_and_hardware():
    data = json.loads(SAMPLE_REPORT.read_text(encoding="utf-8"))
    assert "hardware" in data
    assert data["scenarios"]
    for scenario in data["scenarios"]:
        for key in ("p50_ms", "p95_ms", "p99_ms", "throughput_rps", "concurrency"):
            assert key in scenario


# ---------------------------------------------------------------------------
# Live authorize() bench (allow + deny negative path)
# ---------------------------------------------------------------------------


def test_authorize_allow_and_deny_publish_percentiles(
    db_session, runtime_stack, fake_adapter
) -> None:
    svc = _svc(db_session, fake_adapter)
    secret = runtime_stack["credential_secret"]

    PolicyCollectionService(db_session).create_tool_rule(
        runtime_stack["system"].id,
        title="Deny delete (WP02 load)",
        tool_id=runtime_stack["delete_tool"].id,
        mcp_server_id=runtime_stack["mcp"].id,
        effect=PolicyEffect.DENY.value,
        actor="tester",
    )

    def allow_invoke(i: int) -> str:
        result = svc.authorize(
            _request(runtime_stack, idempotency_key=f"wp02-allow-{uuid.uuid4().hex}"),
            credential_secret=secret,
        )
        assert result.allowed is True
        return "allow"

    def deny_invoke(i: int) -> str:
        # Negative path: wrong credential must fail closed (not allow).
        result = svc.authorize(
            _request(runtime_stack, idempotency_key=f"wp02-deny-{uuid.uuid4().hex}"),
            credential_secret="not-a-valid-runtime-secret",
        )
        assert result.allowed is False
        assert (
            result.reason_code
            == RuntimeEnforcementReasonCode.RUNTIME_AUTHENTICATION_FAILED.value
        )
        return "deny"

    def policy_deny_invoke(i: int) -> str:
        result = svc.authorize(
            _request(
                runtime_stack,
                tool_id=runtime_stack["delete_tool"].id,
                idempotency_key=f"wp02-policy-deny-{uuid.uuid4().hex}",
            ),
            credential_secret=secret,
        )
        assert result.allowed is False
        assert result.reason_code == RuntimeEnforcementReasonCode.POLICY_DENIED.value
        return "policy_deny"

    iterations = 8
    concurrency = 1
    allow = measure_scenario(
        "authorize_allow",
        iterations=iterations,
        concurrency=concurrency,
        invoke=allow_invoke,
    )
    auth_deny = measure_scenario(
        "authorize_auth_failure",
        iterations=iterations,
        concurrency=concurrency,
        invoke=deny_invoke,
    )
    policy_deny = measure_scenario(
        "authorize_policy_deny",
        iterations=iterations,
        concurrency=concurrency,
        invoke=policy_deny_invoke,
    )

    report = AuthorizationPerfReport(
        hardware=HardwareProfile.capture(),
        scenarios=[allow, auth_deny, policy_deny],
        notes=[
            "CI microbench (small N). Reproduce at scale via docs/operations/AUTHORIZATION_PERFORMANCE.md",
            f"policy_load=1_deny_rule_on_delete_tool concurrency={concurrency}",
        ],
    )
    payload = report.to_dict()
    assert payload["hardware"]["python_version"]
    for scenario in payload["scenarios"]:
        assert scenario["p50_ms"] <= scenario["p95_ms"] <= scenario["p99_ms"]
        assert scenario["throughput_rps"] > 0
        assert scenario["iterations"] == iterations


def test_published_sample_report_schema():
    sample = json.loads(SAMPLE_REPORT.read_text(encoding="utf-8"))
    assert isinstance(sample["hardware"], dict)
    assert isinstance(sample["scenarios"], list)
    names = {s["name"] for s in sample["scenarios"]}
    assert "authorize_allow" in names or "demo_allow_path" in names
    for scenario in sample["scenarios"]:
        assert "samples_ms" not in scenario  # published reports stay slim
