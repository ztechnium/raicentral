"""Agent-to-agent delegation interception (RAI-WP10)."""

from rai_gateway.delegation_interception.checks import (
    depth_exceeded,
    intersect_scopes,
    would_create_cycle,
)
from rai_gateway.delegation_interception.domain import (
    HandoffProposal,
    HandoffAuthorizationResult,
    IdentitySnapshot,
    ParentDelegationSnapshot,
)
from rai_gateway.delegation_interception.service import (
    DelegationInterceptionService,
    InMemoryHandoffLookup,
)

__all__ = [
    "DelegationInterceptionService",
    "HandoffAuthorizationResult",
    "HandoffProposal",
    "IdentitySnapshot",
    "InMemoryHandoffLookup",
    "ParentDelegationSnapshot",
    "depth_exceeded",
    "intersect_scopes",
    "would_create_cycle",
]
