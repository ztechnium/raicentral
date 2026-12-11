"""Tenant-scoped key helpers for cache, storage, jobs, and events."""

from __future__ import annotations

from typing import Any
from uuid import UUID


def tenant_cache_key(tenant_id: UUID | str, *parts: str) -> str:
    """Build a cache key that cannot collide across tenants."""
    tid = str(tenant_id)
    safe_parts = [p.replace(":", "_") for p in parts if p is not None and p != ""]
    return ":".join(["tenant", tid, *safe_parts])


def tenant_storage_key(tenant_id: UUID | str, object_key: str) -> str:
    """Prefix an object storage key with the tenant boundary.

    Onboarding opaque keys remain opaque; this helper is for new tenant-aware
    object paths and cross-tenant negative proofs.
    """
    tid = str(tenant_id)
    cleaned = (object_key or "").lstrip("/")
    if not cleaned:
        raise ValueError("object_key is required")
    if cleaned.startswith(f"t/{tid}/"):
        return cleaned
    return f"t/{tid}/{cleaned}"


def tenant_job_envelope(
    *,
    tenant_id: UUID | str,
    job_type: str,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Wrap a background job so workers can re-bind tenant context."""
    body = dict(payload or {})
    if "tenant_id" in body and str(body["tenant_id"]) != str(tenant_id):
        raise ValueError("payload tenant_id conflicts with envelope tenant_id")
    return {
        "tenant_id": str(tenant_id),
        "job_type": job_type,
        "payload": body,
    }


def parse_job_envelope(envelope: dict[str, Any]) -> tuple[UUID, str, dict[str, Any]]:
    """Extract tenant_id, job_type, and payload from a job envelope.

    Raises ValueError when tenant_id is missing (fail closed for multi-tenant jobs).
    """
    raw = envelope.get("tenant_id")
    if raw is None or raw == "":
        raise ValueError("Job envelope missing tenant_id")
    job_type = str(envelope.get("job_type") or "")
    payload = envelope.get("payload") or {}
    if not isinstance(payload, dict):
        raise ValueError("Job envelope payload must be an object")
    return UUID(str(raw)), job_type, dict(payload)


def tenant_event_metadata(
    tenant_id: UUID | str, payload: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Attach tenant_id to an event payload without allowing spoof override."""
    body = dict(payload or {})
    body["tenant_id"] = str(tenant_id)
    return body
