"""Disaster-recovery helpers used by scripts and automated tests (RAI-WP05)."""

from __future__ import annotations

import os
from typing import Any

REQUIRED_SECRET_KEYS = (
    "EVIDENCE_ENCRYPTION_KEY",
    "JWT_SECRET_KEY",
    "DATABASE_URL",
)

CRITICAL_TABLES = (
    "webhook_endpoints",
    "runtime_credentials",
    "runtime_trajectories",
    "enforcement_receipts",
    "agent_runtime_identities",
)


def check_secrets_inventory(
    inventory: dict[str, Any], *, require_env: bool = False
) -> list[str]:
    """Return errors for an incomplete secrets inventory (empty = pass).

    Inventory format matches ``scripts/disaster_recovery/backup.sh`` output:
    ``{"required": {"EVIDENCE_ENCRYPTION_KEY": true, ...}, "optional": {...}}``.
    Values are booleans indicating presence — secret material is never stored.
    """
    errors: list[str] = []
    required = inventory.get("required")
    if not isinstance(required, dict):
        return ["inventory.required must be an object of key -> bool"]

    for key in REQUIRED_SECRET_KEYS:
        if key not in required:
            errors.append(f"inventory missing required key entry: {key}")
            continue
        if required[key] is not True:
            errors.append(f"inventory marks {key} as absent")

    if require_env:
        for key in REQUIRED_SECRET_KEYS:
            if not os.environ.get(key):
                errors.append(
                    f"environment missing {key} (needed to use restored ciphertext)"
                )
    return errors
