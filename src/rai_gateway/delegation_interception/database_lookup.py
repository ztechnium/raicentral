"""Handoff lookup over the runtime identity and delegation tables."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from rai_gateway.core.errors import RaiException
from rai_gateway.delegation_interception.domain import (
    HandoffProposal,
    IdentitySnapshot,
    ParentDelegationSnapshot,
)
from rai_gateway.identity.domain import (
    DelegationScope,
    DelegationStatus,
    DelegatorType,
)
from rai_gateway.identity.errors import IdentityError
from rai_gateway.identity.service import DelegationService
from rai_gateway.identity.version_resources import (
    VersionResourceCatalog,
    load_version_resource_catalog,
)
from rai_gateway.models.identity import AgentRuntimeIdentity


class DatabaseHandoffLookup:
    def __init__(self, db: Session) -> None:
        self._db = db

    def _identity(self, identity_id: UUID) -> AgentRuntimeIdentity | None:
        return (
            self._db.query(AgentRuntimeIdentity)
            .filter(AgentRuntimeIdentity.id == identity_id)
            .first()
        )

    def get_identity(self, identity_id: UUID) -> IdentitySnapshot | None:
        row = self._identity(identity_id)
        if row is None:
            return None
        return IdentitySnapshot(
            identity_id=row.id, status=row.status, agent_id=row.agent_id
        )

    def get_parent_delegation(
        self, delegation_id: UUID
    ) -> ParentDelegationSnapshot | None:
        service = DelegationService(self._db)
        try:
            leaf = service.get_delegation(delegation_id)
        except (IdentityError, RaiException):
            return None
        status = leaf.status
        try:
            chain = service.resolve_active_chain(delegation_id)
        except (IdentityError, RaiException):
            # A revoked, suspended or expired ancestor also ends this grant.
            if status == DelegationStatus.ACTIVE.value:
                status = DelegationStatus.SUSPENDED.value
            chain = [leaf]
        scope = DelegationScope()
        for grant in chain:
            scope = scope.intersect(DelegationScope.from_dict(grant.scope))
        holders = [grant.delegate_runtime_identity_id for grant in chain]
        if chain[0].delegator_type == DelegatorType.RUNTIME_IDENTITY.value:
            holders.insert(0, UUID(str(chain[0].delegator_id)))
        return ParentDelegationSnapshot(
            delegation_id=leaf.id,
            status=status,
            delegate_runtime_identity_id=leaf.delegate_runtime_identity_id,
            scope=scope.to_dict(),
            chain_identity_ids=tuple(holders),
            chain_depth=len(chain),
        )

    def root_scope(self, proposal: HandoffProposal) -> tuple[bool, dict[str, Any]]:
        """Only resources declared for both agents can be handed over.

        A resource type the request leaves out means all of them. An explicit id
        that either agent lacks is refused rather than dropped.
        """
        sender = self._identity(proposal.sender_identity_id)
        receiver = self._identity(proposal.receiver_identity_id)
        if sender is None or receiver is None:
            return False, {}
        requested = DelegationScope.from_dict(proposal.requested_scope)
        effective = requested
        for identity in (sender, receiver):
            effective = _within(
                effective,
                load_version_resource_catalog(self._db, identity.agent_version_id),
            )
        ok = all(
            set(asked) <= set(given)
            for asked, given in (
                (requested.model_ids, effective.model_ids),
                (requested.data_source_ids, effective.data_source_ids),
                (requested.mcp_server_ids, effective.mcp_server_ids),
                (requested.tool_ids, effective.tool_ids),
            )
        )
        return ok, effective.to_dict()


def _within(scope: DelegationScope, catalog: VersionResourceCatalog) -> DelegationScope:
    return scope.resolve_against_catalog(
        model_ids=catalog.model_ids,
        data_source_ids=catalog.data_source_ids,
        mcp_server_ids=catalog.mcp_server_ids,
        tool_ids=catalog.tool_ids,
    )
