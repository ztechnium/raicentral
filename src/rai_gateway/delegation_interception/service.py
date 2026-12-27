"""Mandatory A2A handoff interception (RAI-WP10)."""

from __future__ import annotations

from typing import Any, Protocol
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from rai_gateway.delegation_interception.checks import (
    depth_exceeded,
    intersect_scopes,
    parent_status_blocks,
    would_create_cycle,
)
from rai_gateway.delegation_interception.domain import (
    HandoffAuthorizationResult,
    HandoffDecision,
    HandoffProposal,
    HandoffReasonCode,
    IdentitySnapshot,
    ParentDelegationSnapshot,
)
from rai_gateway.identity.domain import MAX_DELEGATION_DEPTH, RuntimeIdentityStatus
from rai_gateway.models.delegation_interception import DelegationHandoffReceipt


class HandoffLookup(Protocol):
    def get_identity(self, identity_id: UUID) -> IdentitySnapshot | None: ...

    def get_parent_delegation(
        self, delegation_id: UUID
    ) -> ParentDelegationSnapshot | None: ...

    def root_scope(self, proposal: HandoffProposal) -> tuple[bool, dict[str, Any]]:
        """Bound a handoff that has no parent by what the sender itself holds."""
        ...


class InMemoryHandoffLookup:
    """Test double / offline evaluator — no DB required for pure authorization."""

    def __init__(
        self,
        *,
        identities: dict[UUID, IdentitySnapshot] | None = None,
        parents: dict[UUID, ParentDelegationSnapshot] | None = None,
    ) -> None:
        self.identities = identities or {}
        self.parents = parents or {}

    def get_identity(self, identity_id: UUID) -> IdentitySnapshot | None:
        return self.identities.get(identity_id)

    def get_parent_delegation(
        self, delegation_id: UUID
    ) -> ParentDelegationSnapshot | None:
        return self.parents.get(delegation_id)

    def root_scope(self, proposal: HandoffProposal) -> tuple[bool, dict[str, Any]]:
        return True, dict(proposal.requested_scope)


class DelegationInterceptionService:
    def __init__(
        self,
        db: Session,
        *,
        lookup: HandoffLookup,
        max_depth: int = MAX_DELEGATION_DEPTH,
    ) -> None:
        self._db = db
        self._lookup = lookup
        self._max_depth = max_depth

    def authorize_handoff(
        self, proposal: HandoffProposal
    ) -> HandoffAuthorizationResult:
        try:
            return self._authorize(proposal)
        except Exception as exc:  # fail closed
            return self._persist(
                proposal,
                allowed=False,
                decision=HandoffDecision.DENY,
                reason_code=HandoffReasonCode.EVALUATION_FAILED,
                human_explanation=f"Handoff evaluation failed: {exc}",
                effective_scope=None,
                chain_depth=None,
            )

    def _authorize(self, proposal: HandoffProposal) -> HandoffAuthorizationResult:
        sender = self._lookup.get_identity(proposal.sender_identity_id)
        if sender is None:
            return self._persist(
                proposal,
                allowed=False,
                decision=HandoffDecision.DENY,
                reason_code=HandoffReasonCode.SENDER_IDENTITY_NOT_FOUND,
                human_explanation="Sender runtime identity not found",
                effective_scope=None,
                chain_depth=None,
            )
        if sender.status != RuntimeIdentityStatus.ACTIVE.value:
            return self._persist(
                proposal,
                allowed=False,
                decision=HandoffDecision.DENY,
                reason_code=HandoffReasonCode.SENDER_IDENTITY_INACTIVE,
                human_explanation=f"Sender identity status is {sender.status}",
                effective_scope=None,
                chain_depth=None,
            )

        receiver = self._lookup.get_identity(proposal.receiver_identity_id)
        if receiver is None:
            return self._persist(
                proposal,
                allowed=False,
                decision=HandoffDecision.DENY,
                reason_code=HandoffReasonCode.RECEIVER_IDENTITY_NOT_FOUND,
                human_explanation="Receiver runtime identity not found",
                effective_scope=None,
                chain_depth=None,
            )
        if receiver.status != RuntimeIdentityStatus.ACTIVE.value:
            return self._persist(
                proposal,
                allowed=False,
                decision=HandoffDecision.DENY,
                reason_code=HandoffReasonCode.RECEIVER_IDENTITY_INACTIVE,
                human_explanation=f"Receiver identity status is {receiver.status}",
                effective_scope=None,
                chain_depth=None,
            )

        if proposal.sender_identity_id == proposal.receiver_identity_id:
            return self._persist(
                proposal,
                allowed=False,
                decision=HandoffDecision.DENY,
                reason_code=HandoffReasonCode.CYCLE_DETECTED,
                human_explanation="An agent cannot hand off to itself",
                effective_scope=None,
                chain_depth=None,
            )

        chain_depth = 1

        if proposal.parent_delegation_id is None:
            ok, effective_scope = self._lookup.root_scope(proposal)
            if not ok:
                return self._persist(
                    proposal,
                    allowed=False,
                    decision=HandoffDecision.DENY,
                    reason_code=HandoffReasonCode.SCOPE_EXCEEDS_SENDER,
                    human_explanation="Requested scope exceeds the sender's authority",
                    effective_scope=effective_scope,
                    chain_depth=None,
                )
        else:
            parent = self._lookup.get_parent_delegation(proposal.parent_delegation_id)
            if parent is None:
                return self._persist(
                    proposal,
                    allowed=False,
                    decision=HandoffDecision.DENY,
                    reason_code=HandoffReasonCode.PARENT_NOT_FOUND,
                    human_explanation="Parent delegation not found",
                    effective_scope=None,
                    chain_depth=None,
                )

            block = parent_status_blocks(parent.status)
            if block == "REVOKED":
                return self._persist(
                    proposal,
                    allowed=False,
                    decision=HandoffDecision.DENY,
                    reason_code=HandoffReasonCode.PARENT_REVOKED,
                    human_explanation="Parent delegation is revoked",
                    effective_scope=None,
                    chain_depth=parent.chain_depth,
                )
            if block is not None:
                return self._persist(
                    proposal,
                    allowed=False,
                    decision=HandoffDecision.DENY,
                    reason_code=HandoffReasonCode.PARENT_INACTIVE,
                    human_explanation=f"Parent delegation status is {parent.status}",
                    effective_scope=None,
                    chain_depth=parent.chain_depth,
                )

            if parent.delegate_runtime_identity_id != proposal.sender_identity_id:
                return self._persist(
                    proposal,
                    allowed=False,
                    decision=HandoffDecision.DENY,
                    reason_code=HandoffReasonCode.SENDER_NOT_PARENT_DELEGATE,
                    human_explanation=(
                        "Sender is not the delegate of the parent delegation"
                    ),
                    effective_scope=None,
                    chain_depth=parent.chain_depth,
                )

            if depth_exceeded(
                parent_chain_depth=parent.chain_depth, max_depth=self._max_depth
            ):
                return self._persist(
                    proposal,
                    allowed=False,
                    decision=HandoffDecision.DENY,
                    reason_code=HandoffReasonCode.DEPTH_EXCEEDED,
                    human_explanation=(
                        f"Handoff would exceed max depth {self._max_depth}"
                    ),
                    effective_scope=None,
                    chain_depth=parent.chain_depth,
                )

            chain_ids = tuple(parent.chain_identity_ids) + (
                parent.delegate_runtime_identity_id,
            )
            if would_create_cycle(
                chain_identity_ids=chain_ids,
                receiver_identity_id=proposal.receiver_identity_id,
            ):
                return self._persist(
                    proposal,
                    allowed=False,
                    decision=HandoffDecision.DENY,
                    reason_code=HandoffReasonCode.CYCLE_DETECTED,
                    human_explanation="Handoff would create a delegation cycle",
                    effective_scope=None,
                    chain_depth=parent.chain_depth,
                )

            ok, effective_scope = intersect_scopes(
                parent.scope, proposal.requested_scope
            )
            if not ok:
                return self._persist(
                    proposal,
                    allowed=False,
                    decision=HandoffDecision.DENY,
                    reason_code=HandoffReasonCode.SCOPE_EXCEEDS_PARENT,
                    human_explanation="Requested scope exceeds parent authority",
                    effective_scope=effective_scope,
                    chain_depth=parent.chain_depth,
                )
            chain_depth = parent.chain_depth + 1

        return self._persist(
            proposal,
            allowed=True,
            decision=HandoffDecision.ALLOW,
            reason_code=HandoffReasonCode.HANDOFF_AUTHORIZED,
            human_explanation="Agent-to-agent handoff authorized",
            effective_scope=effective_scope,
            chain_depth=chain_depth,
        )

    def deny(
        self, proposal: HandoffProposal, *, reason_code: str, human_explanation: str
    ) -> HandoffAuthorizationResult:
        """Record a denial decided outside the identity and scope checks."""
        return self._persist(
            proposal,
            allowed=False,
            decision=HandoffDecision.DENY,
            reason_code=reason_code,
            human_explanation=human_explanation,
            effective_scope=None,
            chain_depth=None,
        )

    def get_receipt(self, receipt_id: UUID) -> DelegationHandoffReceipt | None:
        return (
            self._db.query(DelegationHandoffReceipt)
            .filter(DelegationHandoffReceipt.id == receipt_id)
            .one_or_none()
        )

    def _persist(
        self,
        proposal: HandoffProposal,
        *,
        allowed: bool,
        decision: str,
        reason_code: str,
        human_explanation: str,
        effective_scope: dict | None,
        chain_depth: int | None,
    ) -> HandoffAuthorizationResult:
        receipt = DelegationHandoffReceipt(
            id=uuid4(),
            sender_identity_id=proposal.sender_identity_id,
            receiver_identity_id=proposal.receiver_identity_id,
            parent_delegation_id=proposal.parent_delegation_id,
            decision=decision,
            reason_code=reason_code,
            human_explanation=human_explanation,
            requested_scope=proposal.requested_scope,
            effective_scope=effective_scope,
            chain_depth=chain_depth,
            correlation_id=proposal.correlation_id,
        )
        self._db.add(receipt)
        self._db.flush()
        return HandoffAuthorizationResult(
            allowed=allowed,
            decision=decision,
            reason_code=reason_code,
            human_explanation=human_explanation,
            receipt_id=receipt.id,
            effective_scope=effective_scope,
            chain_depth=chain_depth,
        )
