"""Synthetic tenant fixtures for defensive isolation probes (RAI-WP49)."""

from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID, uuid4


@dataclass(frozen=True)
class SyntheticResource:
    resource_id: UUID
    tenant_id: UUID
    kind: str
    label: str


@dataclass
class SyntheticTenantPair:
    """Two inert tenants with disjoint synthetic resources."""

    tenant_a_id: UUID
    tenant_b_id: UUID
    tenant_a_slug: str = "syn-tenant-a"
    tenant_b_slug: str = "syn-tenant-b"
    resources_a: tuple[SyntheticResource, ...] = field(default_factory=tuple)
    resources_b: tuple[SyntheticResource, ...] = field(default_factory=tuple)

    @property
    def all_resources(self) -> tuple[SyntheticResource, ...]:
        return self.resources_a + self.resources_b


def build_synthetic_tenant_pair(
    *,
    seed: str | None = None,
) -> SyntheticTenantPair:
    """Build deterministic-enough synthetic tenants for regression tests.

    IDs are random unless callers need stability across a single test process;
    labels never contain real customer data.
    """
    _ = seed  # reserved for future deterministic fixtures
    tenant_a = uuid4()
    tenant_b = uuid4()
    resources_a = (
        SyntheticResource(
            resource_id=uuid4(),
            tenant_id=tenant_a,
            kind="evidence",
            label="syn-evidence-a1",
        ),
        SyntheticResource(
            resource_id=uuid4(),
            tenant_id=tenant_a,
            kind="credential_ref",
            label="syn-cred-a1",
        ),
    )
    resources_b = (
        SyntheticResource(
            resource_id=uuid4(),
            tenant_id=tenant_b,
            kind="evidence",
            label="syn-evidence-b1",
        ),
        SyntheticResource(
            resource_id=uuid4(),
            tenant_id=tenant_b,
            kind="credential_ref",
            label="syn-cred-b1",
        ),
    )
    return SyntheticTenantPair(
        tenant_a_id=tenant_a,
        tenant_b_id=tenant_b,
        resources_a=resources_a,
        resources_b=resources_b,
    )
