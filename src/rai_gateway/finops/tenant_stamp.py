"""Resolve tenant_id for FinOps writes (RAI-WP25)."""

from __future__ import annotations

from typing import Any
from uuid import UUID


def resolve_tenant_id(
    explicit: UUID | None = None,
    *,
    fallback: UUID | None = None,
) -> UUID | None:
    """Prefer explicit → bound context → fallback (e.g. reservation).

    Never invents a tenant. CE callers without a bound tenant leave NULL,
    which reporting treats as unattributed rather than leaking across tenants.
    """
    if explicit is not None:
        return explicit
    try:
        from rai_gateway.tenancy.context import get_bound_tenant_id

        bound = get_bound_tenant_id()
        if bound is not None:
            return bound
    except Exception:
        pass
    return fallback


def coerce_uuid(value: Any) -> UUID | None:
    if value is None:
        return None
    if isinstance(value, UUID):
        return value
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        return None
