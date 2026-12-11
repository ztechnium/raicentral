"""In-memory mocked integrations for tenant-scoped credentials and exports."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID, uuid4

from rai_gateway.core.errors import ErrorCode, RaiException
from rai_gateway.tenancy.keys import tenant_cache_key
from rai_gateway.tenancy.scoping import assert_same_tenant
from rai_gateway.tenancy.verification.fixtures import SyntheticResource


@dataclass
class StoredCredential:
    credential_id: UUID
    tenant_id: UUID
    label: str
    key_hash: str
    status: str = "ACTIVE"


@dataclass
class TenantCredentialStore:
    """Synthetic credential registry — never stores plaintext secrets."""

    _by_id: dict[UUID, StoredCredential] = field(default_factory=dict)
    _by_hash: dict[str, StoredCredential] = field(default_factory=dict)

    @staticmethod
    def hash_secret(secret: str) -> str:
        return hashlib.sha256(secret.encode("utf-8")).hexdigest()

    def issue(
        self,
        *,
        tenant_id: UUID,
        label: str,
        secret: str,
    ) -> StoredCredential:
        key_hash = self.hash_secret(secret)
        if key_hash in self._by_hash:
            raise RaiException(
                error_code=ErrorCode.INVALID_REQUEST,
                message="Credential already issued",
            )
        row = StoredCredential(
            credential_id=uuid4(),
            tenant_id=tenant_id,
            label=label,
            key_hash=key_hash,
        )
        self._by_id[row.credential_id] = row
        self._by_hash[key_hash] = row
        return row

    def present(
        self,
        *,
        tenant_id: UUID,
        secret: str,
    ) -> StoredCredential:
        """Authenticate a secret only when it belongs to the calling tenant."""
        key_hash = self.hash_secret(secret)
        row = self._by_hash.get(key_hash)
        if row is None or row.status != "ACTIVE":
            raise RaiException(
                error_code=ErrorCode.NOT_ALLOWED,
                message="Credential not found or inactive",
            )
        assert_same_tenant(tenant_id, row.tenant_id, resource_type="credential")
        return row

    def get_for_tenant(
        self, *, tenant_id: UUID, credential_id: UUID
    ) -> StoredCredential:
        row = self._by_id.get(credential_id)
        if row is None:
            raise RaiException(
                error_code=ErrorCode.NOT_ALLOWED,
                message="Credential not found",
                details={"resource_type": "credential"},
            )
        assert_same_tenant(tenant_id, row.tenant_id, resource_type="credential")
        return row


@dataclass
class TenantExportBundle:
    tenant_id: UUID
    items: list[dict[str, Any]] = field(default_factory=list)

    def resource_ids(self) -> set[str]:
        return {str(item["resource_id"]) for item in self.items}


@dataclass
class TenantExportStore:
    """Mocked export builder that refuses foreign-tenant resources."""

    resources: list[SyntheticResource] = field(default_factory=list)

    def build_export(self, *, tenant_id: UUID) -> TenantExportBundle:
        items: list[dict[str, Any]] = []
        for resource in self.resources:
            if resource.tenant_id != tenant_id:
                # Explicit skip — never leak foreign rows into the bundle.
                continue
            items.append(
                {
                    "resource_id": str(resource.resource_id),
                    "tenant_id": str(resource.tenant_id),
                    "kind": resource.kind,
                    "label": resource.label,
                }
            )
        return TenantExportBundle(tenant_id=tenant_id, items=items)

    def assert_no_foreign_resources(
        self, bundle: TenantExportBundle, *, foreign_tenant_id: UUID
    ) -> None:
        for item in bundle.items:
            assert_same_tenant(
                bundle.tenant_id, item["tenant_id"], resource_type="export_item"
            )
            if str(item["tenant_id"]) == str(foreign_tenant_id):
                raise RaiException(
                    error_code=ErrorCode.NOT_ALLOWED,
                    message="Export leaked foreign tenant resource",
                )


@dataclass
class MockTenantCache:
    """Process-local cache that namespaces keys by tenant (mocked Redis)."""

    _entries: dict[str, Any] = field(default_factory=dict)

    def put(self, *, tenant_id: UUID, namespace: str, key: str, value: Any) -> str:
        storage_key = tenant_cache_key(tenant_id, namespace, key)
        self._entries[storage_key] = value
        return storage_key

    def get(self, *, tenant_id: UUID, namespace: str, key: str) -> Any | None:
        storage_key = tenant_cache_key(tenant_id, namespace, key)
        return self._entries.get(storage_key)

    def raw_get(self, storage_key: str) -> Any | None:
        return self._entries.get(storage_key)
