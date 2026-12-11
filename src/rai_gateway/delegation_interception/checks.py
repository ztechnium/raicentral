"""Pure checks for A2A handoff interception (depth, cycles, scope)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from rai_gateway.identity.domain import MAX_DELEGATION_DEPTH, DelegationScope


def would_create_cycle(
    *,
    chain_identity_ids: tuple[UUID, ...] | list[UUID],
    receiver_identity_id: UUID,
) -> bool:
    return receiver_identity_id in set(chain_identity_ids)


def depth_exceeded(
    *,
    parent_chain_depth: int,
    max_depth: int = MAX_DELEGATION_DEPTH,
) -> bool:
    """True when adding one more hop would exceed max depth."""
    return parent_chain_depth >= max_depth


def intersect_scopes(
    parent_scope: dict[str, Any],
    requested_scope: dict[str, Any],
) -> tuple[bool, dict[str, Any]]:
    """Return (requested_is_subset, effective_intersection_dict)."""
    parent = DelegationScope.from_dict(parent_scope)
    requested = DelegationScope.from_dict(requested_scope)
    if not requested.is_subset_of(parent):
        return False, parent.intersect(requested).to_dict()
    return True, parent.intersect(requested).to_dict()


def parent_status_blocks(status: str) -> str | None:
    """Return a reason code fragment if parent status blocks handoff."""
    normalized = (status or "").upper()
    if normalized == "REVOKED":
        return "REVOKED"
    if normalized in {"SUSPENDED", "EXPIRED"}:
        return "INACTIVE"
    if normalized != "ACTIVE":
        return "INACTIVE"
    return None
