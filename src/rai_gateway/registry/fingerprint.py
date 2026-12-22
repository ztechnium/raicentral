"""Governance configuration fingerprint (composite, versioned).

Separate from ``AgentVersion.configuration_digest`` (whose meaning is
unchanged). The fingerprint binds the governance-relevant surface of a version:
configuration digest, declared risk tier and the exact declared dependencies
with their governance fields. It excludes timestamps, labels, change summaries,
the operational evaluation endpoint and any secret material.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

FINGERPRINT_SCHEMA_REVISION = "gov-fp-v1"


def dependency_snapshot(dep: Any) -> dict[str, Any]:
    return {
        "resource_type": dep.resource_type,
        "resource_id": str(dep.resource_id),
        "usage_purpose": dep.usage_purpose or None,
        "access_mode": dep.access_mode or None,
        "capability_declaration": dep.capability_declaration or None,
        "required": bool(dep.required) if dep.required is not None else True,
    }


def build_snapshot(version: Any, deps: list[Any]) -> dict[str, Any]:
    """Redacted, canonical snapshot (no snapshot body/prompt content, only digest)."""
    items = sorted(
        (dependency_snapshot(d) for d in deps),
        key=lambda d: (d["resource_type"], d["resource_id"]),
    )
    return {
        "schema_revision": FINGERPRINT_SCHEMA_REVISION,
        "configuration_digest": version.configuration_digest or None,
        "risk_tier": version.risk_tier or None,
        "dependencies": items,
    }


def fingerprint_snapshot(snapshot: dict[str, Any]) -> str:
    payload = json.dumps(snapshot, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def compute_fingerprint(version: Any, deps: list[Any]) -> str:
    return fingerprint_snapshot(build_snapshot(version, deps))
