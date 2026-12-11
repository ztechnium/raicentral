"""Tenant isolation domain types (RAI-WP39)."""

from __future__ import annotations

from enum import StrEnum


class TenancyMode(StrEnum):
    """Deployment tenancy posture."""

    SINGLE = "single"
    MULTI = "multi"


class TenantStatus(StrEnum):
    ACTIVE = "ACTIVE"
    SUSPENDED = "SUSPENDED"
    OFFBOARDING = "OFFBOARDING"


DEFAULT_TENANT_SLUG = "default"
TENANT_HEADER = "X-Tenant-ID"

# Explicitly absent: parent_tenant_id / subsidiary trees are out of product scope.
FORBIDDEN_TENANT_FIELDS = frozenset(
    {
        "parent_tenant_id",
        "parent_id",
        "subsidiary_of",
        "company_group_id",
    }
)
