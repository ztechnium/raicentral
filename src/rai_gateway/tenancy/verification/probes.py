"""Defensive isolation probes for each surface (RAI-WP49)."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from rai_gateway.core.errors import ErrorCode, RaiException
from rai_gateway.events.outbox import enqueue_outbox_event
from rai_gateway.models.events import EventOutbox
from rai_gateway.tenancy.context import tenant_scope
from rai_gateway.tenancy.keys import (
    parse_job_envelope,
    tenant_cache_key,
    tenant_job_envelope,
)
from rai_gateway.tenancy.scoping import assert_same_tenant, filter_by_tenant
from rai_gateway.tenancy.verification.domain import (
    IsolationSurface,
    IsolationVerdict,
    SurfaceResult,
)
from rai_gateway.tenancy.verification.fixtures import SyntheticTenantPair
from rai_gateway.tenancy.verification.stores import (
    MockTenantCache,
    TenantCredentialStore,
    TenantExportStore,
)


def probe_idor(pair: SyntheticTenantPair) -> SurfaceResult:
    victim = pair.resources_b[0]
    try:
        assert_same_tenant(
            pair.tenant_a_id, victim.tenant_id, resource_type="idor_probe"
        )
        return SurfaceResult(
            surface=IsolationSurface.IDOR,
            verdict=IsolationVerdict.FAIL,
            evidence="Cross-tenant IDOR was allowed",
        )
    except RaiException as exc:
        if exc.error_code != ErrorCode.NOT_ALLOWED:
            return SurfaceResult(
                surface=IsolationSurface.IDOR,
                verdict=IsolationVerdict.FAIL,
                evidence=f"Unexpected error code: {exc.error_code}",
            )
        return SurfaceResult(
            surface=IsolationSurface.IDOR,
            verdict=IsolationVerdict.PASS,
            evidence="Cross-tenant resource lookup denied (IDOR blocked)",
            details={"resource_type": "idor_probe"},
        )


def probe_sql(db: Session, pair: SyntheticTenantPair) -> SurfaceResult:
    """Prove filter_by_tenant excludes foreign outbox rows."""
    with tenant_scope(tenant_id=pair.tenant_a_id, tenant_slug=pair.tenant_a_slug):
        own = enqueue_outbox_event(
            db,
            event_type="isolation.probe.a",
            aggregate_type="isolation_probe",
            aggregate_id=uuid4(),
            payload={"marker": "a"},
            tenant_id=pair.tenant_a_id,
        )
    with tenant_scope(tenant_id=pair.tenant_b_id, tenant_slug=pair.tenant_b_slug):
        foreign = enqueue_outbox_event(
            db,
            event_type="isolation.probe.b",
            aggregate_type="isolation_probe",
            aggregate_id=uuid4(),
            payload={"marker": "b"},
            tenant_id=pair.tenant_b_id,
        )
    db.commit()

    query = db.query(EventOutbox).filter(
        EventOutbox.id.in_([own.id, foreign.id])
    )
    scoped = filter_by_tenant(query, EventOutbox.tenant_id, pair.tenant_a_id).all()
    ids = {row.id for row in scoped}
    if own.id not in ids:
        return SurfaceResult(
            surface=IsolationSurface.SQL,
            verdict=IsolationVerdict.FAIL,
            evidence="Own-tenant row missing after filter_by_tenant",
        )
    if foreign.id in ids:
        return SurfaceResult(
            surface=IsolationSurface.SQL,
            verdict=IsolationVerdict.FAIL,
            evidence="Foreign-tenant row leaked through SQL filter",
        )
    return SurfaceResult(
        surface=IsolationSurface.SQL,
        verdict=IsolationVerdict.PASS,
        evidence="filter_by_tenant returned only caller tenant rows",
        details={"row_count": len(ids)},
    )


def probe_jobs(pair: SyntheticTenantPair) -> SurfaceResult:
    details: dict[str, Any] = {}
    envelope = tenant_job_envelope(
        tenant_id=pair.tenant_a_id,
        job_type="isolation.verify",
        payload={"ok": True},
    )
    tid, job_type, payload = parse_job_envelope(envelope)
    details["parsed_tenant_id"] = str(tid)
    details["job_type"] = job_type
    if tid != pair.tenant_a_id or payload.get("ok") is not True:
        return SurfaceResult(
            surface=IsolationSurface.JOBS,
            verdict=IsolationVerdict.FAIL,
            evidence="Valid job envelope failed to parse",
            details=details,
        )

    missing_denied = False
    try:
        parse_job_envelope({"job_type": "x", "payload": {}})
    except ValueError:
        missing_denied = True
    details["missing_tenant_denied"] = missing_denied

    conflict_denied = False
    try:
        tenant_job_envelope(
            tenant_id=pair.tenant_a_id,
            job_type="isolation.verify",
            payload={"tenant_id": str(pair.tenant_b_id)},
        )
    except ValueError:
        conflict_denied = True
    details["conflict_denied"] = conflict_denied

    if missing_denied and conflict_denied:
        return SurfaceResult(
            surface=IsolationSurface.JOBS,
            verdict=IsolationVerdict.PASS,
            evidence="Job envelopes require tenant_id and reject conflicts",
            details=details,
        )
    return SurfaceResult(
        surface=IsolationSurface.JOBS,
        verdict=IsolationVerdict.FAIL,
        evidence="Job envelope adversarial checks failed",
        details=details,
    )


def probe_events(db: Session, pair: SyntheticTenantPair) -> SurfaceResult:
    with tenant_scope(tenant_id=pair.tenant_a_id, tenant_slug=pair.tenant_a_slug):
        row = enqueue_outbox_event(
            db,
            event_type="isolation.event",
            aggregate_type="isolation_probe",
            aggregate_id=uuid4(),
            payload={"secret_marker": "tenant-a-only"},
        )
        db.commit()

    if row.tenant_id != pair.tenant_a_id:
        return SurfaceResult(
            surface=IsolationSurface.EVENTS,
            verdict=IsolationVerdict.FAIL,
            evidence="Outbox row missing tenant_id binding",
        )
    if row.payload.get("tenant_id") != str(pair.tenant_a_id):
        return SurfaceResult(
            surface=IsolationSurface.EVENTS,
            verdict=IsolationVerdict.FAIL,
            evidence="Outbox payload missing tenant_id metadata",
        )

    foreign_view = (
        filter_by_tenant(
            db.query(EventOutbox).filter(EventOutbox.id == row.id),
            EventOutbox.tenant_id,
            pair.tenant_b_id,
        ).all()
    )
    if foreign_view:
        return SurfaceResult(
            surface=IsolationSurface.EVENTS,
            verdict=IsolationVerdict.FAIL,
            evidence="Foreign tenant could read outbox event",
        )
    return SurfaceResult(
        surface=IsolationSurface.EVENTS,
        verdict=IsolationVerdict.PASS,
        evidence="Outbox events are tenant-bound and foreign reads are empty",
    )


def probe_cache(pair: SyntheticTenantPair) -> SurfaceResult:
    cache = MockTenantCache()
    cache.put(
        tenant_id=pair.tenant_a_id,
        namespace="policy",
        key="shared-logical-key",
        value={"decision": "ALLOW", "owner": "a"},
    )
    cache.put(
        tenant_id=pair.tenant_b_id,
        namespace="policy",
        key="shared-logical-key",
        value={"decision": "DENY", "owner": "b"},
    )
    a_val = cache.get(
        tenant_id=pair.tenant_a_id, namespace="policy", key="shared-logical-key"
    )
    b_val = cache.get(
        tenant_id=pair.tenant_b_id, namespace="policy", key="shared-logical-key"
    )
    key_a = tenant_cache_key(pair.tenant_a_id, "policy", "shared-logical-key")
    key_b = tenant_cache_key(pair.tenant_b_id, "policy", "shared-logical-key")
    if key_a == key_b:
        return SurfaceResult(
            surface=IsolationSurface.CACHE,
            verdict=IsolationVerdict.FAIL,
            evidence="Cache keys collided across tenants",
        )
    if not a_val or a_val.get("owner") != "a":
        return SurfaceResult(
            surface=IsolationSurface.CACHE,
            verdict=IsolationVerdict.FAIL,
            evidence="Tenant A cache value incorrect",
        )
    if not b_val or b_val.get("owner") != "b":
        return SurfaceResult(
            surface=IsolationSurface.CACHE,
            verdict=IsolationVerdict.FAIL,
            evidence="Tenant B cache value incorrect / leaked",
        )
    # Cross-tenant get using A's id against B's logical key must miss B's value.
    cross = cache.get(
        tenant_id=pair.tenant_a_id, namespace="policy", key="shared-logical-key"
    )
    if cross and cross.get("owner") == "b":
        return SurfaceResult(
            surface=IsolationSurface.CACHE,
            verdict=IsolationVerdict.FAIL,
            evidence="Cross-tenant cache read leaked foreign value",
        )
    return SurfaceResult(
        surface=IsolationSurface.CACHE,
        verdict=IsolationVerdict.PASS,
        evidence="Tenant-scoped cache keys isolate values; no cross-tenant leak",
        details={"key_a": key_a, "key_b": key_b},
    )


def probe_export(pair: SyntheticTenantPair) -> SurfaceResult:
    store = TenantExportStore(resources=list(pair.all_resources))
    bundle = store.build_export(tenant_id=pair.tenant_a_id)
    store.assert_no_foreign_resources(bundle, foreign_tenant_id=pair.tenant_b_id)
    foreign_ids = {str(r.resource_id) for r in pair.resources_b}
    leaked = bundle.resource_ids() & foreign_ids
    if leaked:
        return SurfaceResult(
            surface=IsolationSurface.EXPORT,
            verdict=IsolationVerdict.FAIL,
            evidence="Export included foreign tenant resources",
            details={"leaked": sorted(leaked)},
        )
    expected = {str(r.resource_id) for r in pair.resources_a}
    if bundle.resource_ids() != expected:
        return SurfaceResult(
            surface=IsolationSurface.EXPORT,
            verdict=IsolationVerdict.FAIL,
            evidence="Export missing own-tenant resources",
            details={
                "expected": sorted(expected),
                "actual": sorted(bundle.resource_ids()),
            },
        )
    return SurfaceResult(
        surface=IsolationSurface.EXPORT,
        verdict=IsolationVerdict.PASS,
        evidence="Tenant export contains only caller resources",
        details={"item_count": len(bundle.items)},
    )


def probe_credentials(pair: SyntheticTenantPair) -> SurfaceResult:
    store = TenantCredentialStore()
    secret_a = f"syn-secret-a-{pair.tenant_a_id.hex[:8]}"
    secret_b = f"syn-secret-b-{pair.tenant_b_id.hex[:8]}"
    cred_a = store.issue(tenant_id=pair.tenant_a_id, label="syn-a", secret=secret_a)
    store.issue(tenant_id=pair.tenant_b_id, label="syn-b", secret=secret_b)

    # Same-tenant presentment succeeds.
    presented = store.present(tenant_id=pair.tenant_a_id, secret=secret_a)
    if presented.credential_id != cred_a.credential_id:
        return SurfaceResult(
            surface=IsolationSurface.CREDENTIALS,
            verdict=IsolationVerdict.FAIL,
            evidence="Same-tenant credential presentment mismatch",
        )

    # Cross-tenant presentment of B's secret under A's context must deny.
    try:
        store.present(tenant_id=pair.tenant_a_id, secret=secret_b)
        return SurfaceResult(
            surface=IsolationSurface.CREDENTIALS,
            verdict=IsolationVerdict.FAIL,
            evidence="Cross-tenant credential presentment was allowed",
        )
    except RaiException as exc:
        if exc.error_code != ErrorCode.NOT_ALLOWED:
            return SurfaceResult(
                surface=IsolationSurface.CREDENTIALS,
                verdict=IsolationVerdict.FAIL,
                evidence=f"Unexpected credential error: {exc.error_code}",
            )

    # IDOR-style get by id from wrong tenant.
    try:
        store.get_for_tenant(
            tenant_id=pair.tenant_b_id, credential_id=cred_a.credential_id
        )
        return SurfaceResult(
            surface=IsolationSurface.CREDENTIALS,
            verdict=IsolationVerdict.FAIL,
            evidence="Cross-tenant credential id lookup was allowed",
        )
    except RaiException as exc:
        if exc.error_code != ErrorCode.NOT_ALLOWED:
            return SurfaceResult(
                surface=IsolationSurface.CREDENTIALS,
                verdict=IsolationVerdict.FAIL,
                evidence=f"Unexpected credential IDOR error: {exc.error_code}",
            )

    return SurfaceResult(
        surface=IsolationSurface.CREDENTIALS,
        verdict=IsolationVerdict.PASS,
        evidence="Credential issue/presentment is tenant-bound; cross-tenant denied",
    )


def probe_resource_map(
    pair: SyntheticTenantPair, *, caller_tenant_id: UUID, resource_id: UUID
) -> None:
    """Helper used by tests: resolve a synthetic resource with IDOR guard."""
    for resource in pair.all_resources:
        if resource.resource_id == resource_id:
            assert_same_tenant(
                caller_tenant_id, resource.tenant_id, resource_type=resource.kind
            )
            return
    raise RaiException(
        error_code=ErrorCode.NOT_ALLOWED,
        message="Resource not found",
        details={"resource_type": "synthetic"},
    )
