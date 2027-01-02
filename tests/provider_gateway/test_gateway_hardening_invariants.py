"""Permanent hardening invariants for RAICentral's gateway hot path.

Covers:
1. Multi-tenant SharedPolicyCache isolation via session_tenant_id(db) (no ContextVar bleed).
2. Two-replica revocation and epoch-bump fail-closed semantics (in-process fake Redis).
3. ``outbox_worker`` mode durability + idempotent projection via ``workers.runtime_events``.
4. ``risk_review_outbox`` draining when ``risk_review_bridge_inline_drain`` is False.
5. Per-stage gateway telemetry and per-namespace cache statistics.
"""

from __future__ import annotations

import json
import uuid
from uuid import UUID

import httpx
import pytest

from rai_gateway.core.config import settings
from rai_gateway.core.tenant_scope import TenantScope, session_tenant_id, set_scope
from rai_gateway.models.evidence import EvidenceEvent, RuntimeTrajectory
from rai_gateway.models.risk_intelligence import RiskReviewOutbox
from rai_gateway.models.runtime_enforcement import RuntimeEnforcementReceipt
from rai_gateway.provider_gateway.domain import ProxyRequest
from rai_gateway.provider_gateway.production.domain import PolicyCacheNamespace
from rai_gateway.provider_gateway.production.metrics import GatewayMetrics
from rai_gateway.provider_gateway.production.policy_cache import (
    PolicyCacheRevocationError,
    SharedPolicyCache,
    shared_policy_cache,
)
from rai_gateway.tenancy.context import get_bound_tenant_id


def _fake_request(stack) -> ProxyRequest:
    return ProxyRequest(
        method="POST",
        path="/fake/chat",
        headers={
            "authorization": f"Bearer {stack['secret']}",
            "content-type": "application/json",
        },
        body=json.dumps({"model": stack["model_name"]}).encode(),
    )


def _ok(_request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200, json={"ok": True, "usage": {"in": 7, "out": 3, "total": 10}}
    )


class _FakeRedis:
    """Minimal in-memory Redis facade for deterministic 2-replica invalidation tests."""

    def __init__(self) -> None:
        self.kv: dict[str, str] = {}
        self.sets: dict[str, set[str]] = {}
        self.published: list[tuple[str, str]] = []

    def ping(self) -> bool:
        return True

    def get(self, key: str):
        return self.kv.get(key)

    def setex(self, key: str, ttl: int, value: str) -> None:
        del ttl
        self.kv[key] = value

    def delete(self, *keys: str) -> None:
        for k in keys:
            self.kv.pop(k, None)

    def incr(self, key: str) -> int:
        val = int(self.kv.get(key, "0")) + 1
        self.kv[key] = str(val)
        return val

    def sadd(self, key: str, member: str) -> None:
        self.sets.setdefault(key, set()).add(member)

    def sismember(self, key: str, member: str) -> bool:
        return member in self.sets.get(key, set())

    def scan_iter(self, match: str = "*", count: int = 50):
        del count
        needle = match.replace("*", "")
        return [k for k in list(self.kv) if needle in k]

    def publish(self, channel: str, message: str) -> None:
        self.published.append((channel, message))


def test_multi_tenant_cache_isolation_via_session_scope(db_session, monkeypatch):
    """Identical keys across tenants never bleed, even with no ContextVar bound."""
    assert get_bound_tenant_id() is None
    monkeypatch.setattr(settings, "tenancy_mode", "multi")
    cache = SharedPolicyCache()
    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()

    namespaces = [
        (PolicyCacheNamespace.ROUTE_PROFILE, "route:default"),
        (PolicyCacheNamespace.MODEL_CATALOG, "openai:gpt-4o-mini"),
        (PolicyCacheNamespace.POLICY_BUNDLE, "tool_rules:same-id"),
        (PolicyCacheNamespace.GUARDRAIL_CONFIG, "active:same-id"),
        (PolicyCacheNamespace.CONTENT_CONFIG, "eval:same-id"),
        (PolicyCacheNamespace.RISK_OVERLAY, "overlay:same-id"),
        (PolicyCacheNamespace.BUDGET_RULES, "rules:same-id"),
        (PolicyCacheNamespace.VERSION_RESOURCES, "version:same-id"),
    ]

    set_scope(db_session, TenantScope(tenant_a))
    tid_a = session_tenant_id(db_session)
    assert tid_a == tenant_a
    for ns, key in namespaces:
        cache.put(ns, key, {"owner": "A"}, ttl_seconds=60.0, tenant_id=tid_a)

    # Switch only db session scope (no ContextVar bound) -> Tenant B must miss.
    set_scope(db_session, TenantScope(tenant_b))
    tid_b = session_tenant_id(db_session)
    assert tid_b == tenant_b
    for ns, key in namespaces:
        assert cache.get(ns, key, tenant_id=tid_b) is None
        cache.put(ns, key, {"owner": "B"}, ttl_seconds=60.0, tenant_id=tid_b)

    # Tenant A's cached payloads remain intact and isolated.
    for ns, key in namespaces:
        entry_a = cache.get(ns, key, tenant_id=tid_a)
        entry_b = cache.get(ns, key, tenant_id=tid_b)
        assert entry_a is not None and entry_a.payload["owner"] == "A"
        assert entry_b is not None and entry_b.payload["owner"] == "B"

    # Targeted invalidation of Tenant A must not evict Tenant B.
    cache.invalidate_local_key(
        PolicyCacheNamespace.ROUTE_PROFILE, "route:default", tenant_id=tid_a
    )
    assert (
        cache.get(PolicyCacheNamespace.ROUTE_PROFILE, "route:default", tenant_id=tid_a)
        is None
    )
    still_b = cache.get(
        PolicyCacheNamespace.ROUTE_PROFILE, "route:default", tenant_id=tid_b
    )
    assert still_b is not None and still_b.payload["owner"] == "B"

    # Namespace stats populated cleanly.
    snap = cache.stats().snapshot()
    assert "by_namespace" in snap
    route_stats = snap["by_namespace"][PolicyCacheNamespace.ROUTE_PROFILE.value]
    assert route_stats["hits"] >= 2
    assert route_stats["misses"] >= 1
    assert route_stats["invalidations"] >= 1


def test_two_replica_revocation_and_epoch_bump_fail_closed():
    """Replica B drops stale entries and fails closed when Replica A revokes a runtime."""
    fake_redis = _FakeRedis()
    replica_a = SharedPolicyCache()
    replica_b = SharedPolicyCache()
    replica_a._redis = fake_redis
    replica_a._redis_checked = True
    replica_b._redis = fake_redis
    replica_b._redis_checked = True

    tenant = uuid.uuid4()
    rid = str(uuid.uuid4())
    replica_a.put(
        PolicyCacheNamespace.AUTHORITY_SNAPSHOT,
        f"cred:{rid}",
        {"runtime_identity": {"id": rid}},
        ttl_seconds=60.0,
        tenant_id=tenant,
    )
    # Replica B warms its local L1 copy from shared Redis.
    assert (
        replica_b.get(
            PolicyCacheNamespace.AUTHORITY_SNAPSHOT,
            f"cred:{rid}",
            tenant_id=tenant,
        )
        is not None
    )

    replica_a.mark_runtime_revoked(rid, reason="compromised_key")

    # Replica B sees the epoch bump -> stale L1 entry evicted, revocation fails closed.
    assert (
        replica_b.get(
            PolicyCacheNamespace.AUTHORITY_SNAPSHOT,
            f"cred:{rid}",
            tenant_id=tenant,
        )
        is None
    )
    with pytest.raises(PolicyCacheRevocationError):
        replica_b.fail_closed_if_revoked(rid)


@pytest.mark.asyncio
async def test_outbox_worker_mode_defers_and_projects_idempotently(
    db_session, model_stack, make_proxy, monkeypatch
):
    """In outbox_worker mode, responses settle synchronously and worker projects once."""
    from rai_gateway.workers import runtime_events

    monkeypatch.setattr(
        settings, "provider_gateway_evidence_projection_mode", "outbox_worker"
    )
    proxy, _ = make_proxy(_ok)
    response = await proxy.handle(_fake_request(model_stack), db=db_session)
    assert response.status_code == 200

    receipt_id = UUID(response.receipt_id)
    receipt = (
        db_session.query(RuntimeEnforcementReceipt)
        .filter(RuntimeEnforcementReceipt.id == receipt_id)
        .one()
    )
    assert receipt.decision_finalized_at is not None

    # No inline trajectory created yet.
    inline_events = (
        db_session.query(EvidenceEvent)
        .filter(EvidenceEvent.source_reference == f"receipt:{receipt_id}:attempt")
        .all()
    )
    assert inline_events == []

    lag_before = runtime_events.outbox_lag_metrics(db_session)
    assert lag_before["unprojected_receipts_count"] >= 1

    first_projected = runtime_events.project_unprojected_receipts(db_session, limit=100)
    assert first_projected >= 1

    attempt_events = (
        db_session.query(EvidenceEvent)
        .filter(EvidenceEvent.source_reference == f"receipt:{receipt_id}:attempt")
        .all()
    )
    assert len(attempt_events) == 1
    traj = (
        db_session.query(RuntimeTrajectory)
        .filter(RuntimeTrajectory.id == attempt_events[0].trajectory_id)
        .one()
    )
    assert traj.event_count >= 1

    # Second run is an idempotent no-op for this receipt.
    assert runtime_events._unprojected_receipt_ids(db_session, limit=100).count(
        receipt_id
    ) == 0


def test_risk_review_outbox_lag_and_worker_drain(db_session, model_stack, monkeypatch):
    """With inline drain disabled, outbox_lag_metrics sees rows and run_once drains them."""
    from rai_gateway.workers import runtime_events

    monkeypatch.setattr(settings, "risk_review_bridge_inline_drain", False)
    row = RiskReviewOutbox(
        event_type="SIGNAL",
        source_id=uuid.uuid4(),
        ai_system_id=model_stack["system"].id,
        status="PENDING",
    )
    db_session.add(row)
    db_session.commit()

    lag_before = runtime_events.outbox_lag_metrics(db_session)
    assert lag_before["risk_review_outbox_pending"] >= 1

    runtime_events.process_risk_review_outbox(
        db_session, limit=int(lag_before["risk_review_outbox_pending"]) + 10
    )
    db_session.refresh(row)
    assert row.status == "DONE"


def test_gateway_metrics_stage_percentiles_and_cache_namespace_snapshot():
    metrics = GatewayMetrics()
    for i in range(5):
        metrics.record_request(
            policy_decision_ms=10 + i,
            auth_ms=2 + i,
            guardrail_content_ms=1 + i,
            finalize_ms=3 + i,
            gateway_overhead_ms=16 + 4 * i,
            provider_latency_ms=20 + i,
        )
    snap = metrics.snapshot().to_dict()
    assert snap["samples"] == 5
    for stage in ("auth_ms", "guardrail_content_ms", "finalize_ms"):
        assert snap[stage]["p50"] is not None
        assert snap[stage]["p95"] is not None
        assert snap[stage]["p99"] is not None

    cache_snap = shared_policy_cache.stats().snapshot()
    assert "by_namespace" in cache_snap
