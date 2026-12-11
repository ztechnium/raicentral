"""Tenant migration and restore isolation checks with mocked adapters."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from rai_gateway.core.errors import ErrorCode, RaiException
from rai_gateway.tenancy.scoping import assert_same_tenant
from rai_gateway.tenancy.service import create_tenant, ensure_default_tenant
from rai_gateway.tenancy.verification.domain import (
    IsolationSurface,
    IsolationVerdict,
    SurfaceResult,
)
from rai_gateway.tenancy.verification.fixtures import SyntheticTenantPair


@dataclass
class MockBackupArtifact:
    """Inert backup blob — no real filesystem or cloud I/O."""

    artifact_id: str
    tenant_id: UUID
    rows: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class MockBackupAdapter:
    """Mocked backup/restore integration for isolation proofs."""

    artifacts: dict[str, MockBackupArtifact] = field(default_factory=dict)

    def backup_tenant(
        self, *, tenant_id: UUID, rows: list[dict[str, Any]]
    ) -> MockBackupArtifact:
        for row in rows:
            assert_same_tenant(
                tenant_id, row.get("tenant_id"), resource_type="backup_row"
            )
        artifact = MockBackupArtifact(
            artifact_id=f"bak-{uuid4().hex[:12]}",
            tenant_id=tenant_id,
            rows=[dict(r) for r in rows],
        )
        self.artifacts[artifact.artifact_id] = artifact
        return artifact

    def restore_into(
        self,
        *,
        artifact_id: str,
        target_tenant_id: UUID,
    ) -> list[dict[str, Any]]:
        artifact = self.artifacts.get(artifact_id)
        if artifact is None:
            raise RaiException(
                error_code=ErrorCode.INVALID_REQUEST,
                message="Backup artifact not found",
            )
        # Fail closed: a restore may only land in the same tenant that owned
        # the backup. Cross-tenant restore is denied (no silent remapping).
        assert_same_tenant(
            artifact.tenant_id,
            target_tenant_id,
            resource_type="backup_restore",
        )
        restored: list[dict[str, Any]] = []
        for row in artifact.rows:
            assert_same_tenant(
                target_tenant_id, row.get("tenant_id"), resource_type="restore_row"
            )
            restored.append(dict(row))
        return restored


def probe_migration_restore(
    db: Session, pair: SyntheticTenantPair
) -> SurfaceResult:
    """Verify default-tenant migration path and mocked restore isolation."""
    details: dict[str, Any] = {}

    default = ensure_default_tenant(db)
    db.commit()
    details["default_tenant_id"] = str(default.id)
    details["default_slug"] = default.slug
    if not default.slug:
        return SurfaceResult(
            surface=IsolationSurface.MIGRATION_RESTORE,
            verdict=IsolationVerdict.FAIL,
            evidence="Default tenant slug missing after ensure_default_tenant",
            details=details,
        )

    # Ensure creating a second tenant does not collapse into default.
    other = create_tenant(
        db, slug=f"restore-peer-{uuid4().hex[:6]}", name="Restore Peer"
    )
    db.commit()
    if other.id == default.id:
        return SurfaceResult(
            surface=IsolationSurface.MIGRATION_RESTORE,
            verdict=IsolationVerdict.FAIL,
            evidence="create_tenant returned the default tenant id",
            details=details,
        )
    details["peer_tenant_id"] = str(other.id)

    adapter = MockBackupAdapter()
    a_rows = [
        {
            "tenant_id": str(pair.tenant_a_id),
            "resource_id": str(r.resource_id),
            "label": r.label,
        }
        for r in pair.resources_a
    ]
    artifact = adapter.backup_tenant(tenant_id=pair.tenant_a_id, rows=a_rows)
    details["artifact_id"] = artifact.artifact_id

    restored = adapter.restore_into(
        artifact_id=artifact.artifact_id, target_tenant_id=pair.tenant_a_id
    )
    if len(restored) != len(a_rows):
        return SurfaceResult(
            surface=IsolationSurface.MIGRATION_RESTORE,
            verdict=IsolationVerdict.FAIL,
            evidence="Same-tenant restore lost rows",
            details=details,
        )

    cross_denied = False
    try:
        adapter.restore_into(
            artifact_id=artifact.artifact_id, target_tenant_id=pair.tenant_b_id
        )
    except RaiException as exc:
        cross_denied = exc.error_code == ErrorCode.NOT_ALLOWED
    details["cross_tenant_restore_denied"] = cross_denied
    if not cross_denied:
        return SurfaceResult(
            surface=IsolationSurface.MIGRATION_RESTORE,
            verdict=IsolationVerdict.FAIL,
            evidence="Cross-tenant restore was allowed",
            details=details,
        )

    return SurfaceResult(
        surface=IsolationSurface.MIGRATION_RESTORE,
        verdict=IsolationVerdict.PASS,
        evidence=(
            "Default tenant migration path ok; mocked restore is same-tenant only"
        ),
        details=details,
    )
