"""DB / resource tenant scoping helpers."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from rai_gateway.core.errors import ErrorCode, RaiException


def assert_same_tenant(
    expected_tenant_id: UUID | str | None,
    resource_tenant_id: UUID | str | None,
    *,
    resource_type: str = "resource",
) -> None:
    """Fail closed when a resource belongs to another tenant (IDOR guard)."""
    if expected_tenant_id is None or resource_tenant_id is None:
        raise RaiException(
            error_code=ErrorCode.NOT_ALLOWED,
            message="Tenant scope could not be verified",
            details={"resource_type": resource_type},
        )
    if str(expected_tenant_id) != str(resource_tenant_id):
        raise RaiException(
            error_code=ErrorCode.NOT_ALLOWED,
            message="Cross-tenant access denied",
            details={"resource_type": resource_type},
        )


def filter_by_tenant(query: Any, column: Any, tenant_id: UUID) -> Any:
    """Apply an equality filter on a tenant_id column."""
    return query.filter(column == tenant_id)
