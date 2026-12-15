"""Runtime sandbox sessions, peer trust, and authorize (RAI-WP64)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from rai_gateway.identity.domain import RuntimeIdentityStatus
from rai_gateway.models.identity import AgentRuntimeIdentity
from rai_gateway.models.network_bypass import RuntimeAttestationState
from rai_gateway.models.registry import AISystem
from rai_gateway.models.risk_intelligence import RiskState
from rai_gateway.models.runtime_sandbox import (
    PeerTrustReceipt,
    SandboxProfile,
    SandboxSession,
)
from rai_gateway.registry.domain import AISystemStatus
from rai_gateway.runtime_sandbox.domain import (
    DEFAULT_CONSTRAINTS,
    AuthorizeDecision,
    DenyReason,
    PeerTrustReason,
    PeerTrustResult,
    SandboxSessionStatus,
)
from rai_gateway.runtime_sandbox.errors import (
    SandboxConflictError,
    SandboxDeniedError,
    SandboxNotFoundError,
)
from rai_gateway.runtime_sandbox.escape import classify_action


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class RuntimeSandboxService:
    def __init__(self, db: Session):
        self._db = db

    # --- Kill switch -----------------------------------------------------

    def _identity_or_raise(self, identity_id: UUID) -> AgentRuntimeIdentity:
        row = (
            self._db.query(AgentRuntimeIdentity)
            .filter(AgentRuntimeIdentity.id == identity_id)
            .first()
        )
        if row is None:
            raise SandboxNotFoundError("Runtime identity not found")
        return row

    def kill_switch_status(
        self,
        *,
        runtime_identity_id: UUID,
        ai_system_id: UUID | None = None,
    ) -> dict[str, Any]:
        """Return whether kill switch blocks this identity/system (fail-closed signals)."""
        identity = (
            self._db.query(AgentRuntimeIdentity)
            .filter(AgentRuntimeIdentity.id == runtime_identity_id)
            .first()
        )
        if identity is None:
            return {
                "blocked": True,
                "reason_code": DenyReason.IDENTITY_NOT_FOUND.value,
                "message": "Runtime identity not found",
            }
        if identity.status != RuntimeIdentityStatus.ACTIVE.value:
            return {
                "blocked": True,
                "reason_code": DenyReason.KILL_SWITCH.value,
                "message": f"Runtime identity status is {identity.status} (kill switch)",
            }

        system_id = ai_system_id
        if system_id is None and identity.agent is not None:
            # Prefer explicit system; otherwise leave None
            pass

        if system_id is not None:
            system = self._db.query(AISystem).filter(AISystem.id == system_id).first()
            if system is not None and system.status == AISystemStatus.STOPPED.value:
                return {
                    "blocked": True,
                    "reason_code": DenyReason.KILL_SWITCH.value,
                    "message": "AI system is STOPPED (emergency kill switch)",
                }
            sys_state = (
                self._db.query(RiskState)
                .filter(
                    RiskState.scope_type == "AI_SYSTEM",
                    RiskState.scope_id == str(system_id),
                )
                .first()
            )
            dims = (sys_state.dimensions or {}) if sys_state else {}
            if dims.get("emergency_stopped"):
                return {
                    "blocked": True,
                    "reason_code": DenyReason.KILL_SWITCH.value,
                    "message": "AI system emergency_stopped dimension set (kill switch)",
                }

        return {"blocked": False, "reason_code": None, "message": None}

    def _assert_not_killed(
        self, *, runtime_identity_id: UUID, ai_system_id: UUID | None = None
    ) -> None:
        status = self.kill_switch_status(
            runtime_identity_id=runtime_identity_id, ai_system_id=ai_system_id
        )
        if status["blocked"]:
            raise SandboxDeniedError(status["message"] or "Kill switch active")

    # --- Profiles --------------------------------------------------------

    def create_profile(
        self,
        *,
        profile_key: str,
        name: str,
        created_by: str,
        description: str | None = None,
        constraints: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        key = (profile_key or "").strip()
        if not key:
            raise SandboxConflictError("profile_key is required")
        if not (name or "").strip():
            raise SandboxConflictError("name is required")
        existing = (
            self._db.query(SandboxProfile)
            .filter(SandboxProfile.profile_key == key)
            .first()
        )
        if existing is not None:
            raise SandboxConflictError(f"Profile key already exists: {key}")

        merged = {**DEFAULT_CONSTRAINTS, **(constraints or {})}
        row = SandboxProfile(
            profile_key=key,
            name=name.strip(),
            description=description,
            constraints=merged,
            status="ACTIVE",
            created_by=created_by,
        )
        self._db.add(row)
        self._db.commit()
        self._db.refresh(row)
        return self._serialize_profile(row)

    def list_profiles(
        self, *, status: str | None = None, limit: int = 50, offset: int = 0
    ) -> list[dict[str, Any]]:
        q = self._db.query(SandboxProfile)
        if status:
            q = q.filter(SandboxProfile.status == status)
        rows = (
            q.order_by(SandboxProfile.created_at.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )
        return [self._serialize_profile(r) for r in rows]

    def get_profile(self, profile_id: UUID) -> dict[str, Any]:
        row = (
            self._db.query(SandboxProfile)
            .filter(SandboxProfile.id == profile_id)
            .first()
        )
        if row is None:
            raise SandboxNotFoundError("Sandbox profile not found")
        return self._serialize_profile(row)

    # --- Sessions --------------------------------------------------------

    def open_session(
        self,
        *,
        profile_id: UUID,
        runtime_identity_id: UUID,
        created_by: str,
        peer_runtime_identity_id: UUID | None = None,
        ai_system_id: UUID | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        profile = (
            self._db.query(SandboxProfile)
            .filter(SandboxProfile.id == profile_id)
            .first()
        )
        if profile is None:
            raise SandboxNotFoundError("Sandbox profile not found")
        if profile.status != "ACTIVE":
            raise SandboxConflictError("Sandbox profile is not ACTIVE")

        self._identity_or_raise(runtime_identity_id)
        self._assert_not_killed(
            runtime_identity_id=runtime_identity_id, ai_system_id=ai_system_id
        )
        if peer_runtime_identity_id is not None:
            self._identity_or_raise(peer_runtime_identity_id)

        row = SandboxSession(
            profile_id=profile_id,
            runtime_identity_id=runtime_identity_id,
            peer_runtime_identity_id=peer_runtime_identity_id,
            ai_system_id=ai_system_id,
            status=SandboxSessionStatus.ACTIVE.value,
            metadata_json=metadata,
            created_by=created_by,
        )
        self._db.add(row)
        self._db.commit()
        self._db.refresh(row)
        return self._serialize_session(row)

    def get_session(self, session_id: UUID) -> dict[str, Any]:
        row = (
            self._db.query(SandboxSession)
            .filter(SandboxSession.id == session_id)
            .first()
        )
        if row is None:
            raise SandboxNotFoundError("Sandbox session not found")
        return self._serialize_session(row)

    def list_sessions(
        self,
        *,
        runtime_identity_id: UUID | None = None,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        q = self._db.query(SandboxSession)
        if runtime_identity_id is not None:
            q = q.filter(SandboxSession.runtime_identity_id == runtime_identity_id)
        if status:
            q = q.filter(SandboxSession.status == status)
        rows = (
            q.order_by(SandboxSession.created_at.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )
        return [self._serialize_session(r) for r in rows]

    def close_session(self, session_id: UUID) -> dict[str, Any]:
        row = (
            self._db.query(SandboxSession)
            .filter(SandboxSession.id == session_id)
            .first()
        )
        if row is None:
            raise SandboxNotFoundError("Sandbox session not found")
        if row.status != SandboxSessionStatus.ACTIVE.value:
            raise SandboxConflictError(f"Session already {row.status}")
        row.status = SandboxSessionStatus.CLOSED.value
        row.closed_at = _utcnow()
        self._db.commit()
        self._db.refresh(row)
        return self._serialize_session(row)

    # --- Peer trust ------------------------------------------------------

    def _attestation_status(self, identity_id: UUID) -> str | None:
        row = (
            self._db.query(RuntimeAttestationState)
            .filter(RuntimeAttestationState.runtime_identity_id == identity_id)
            .first()
        )
        return row.status if row is not None else None

    def verify_peer(
        self,
        *,
        left_runtime_identity_id: UUID,
        right_runtime_identity_id: UUID,
        created_by: str,
        ai_system_id: UUID | None = None,
    ) -> dict[str, Any]:
        if left_runtime_identity_id == right_runtime_identity_id:
            receipt = self._store_peer_receipt(
                left=left_runtime_identity_id,
                right=right_runtime_identity_id,
                result=PeerTrustResult.DENIED.value,
                reason_code=PeerTrustReason.SAME_IDENTITY.value,
                evidence={"note": "Peer must be a distinct runtime identity"},
                created_by=created_by,
            )
            return receipt

        left = (
            self._db.query(AgentRuntimeIdentity)
            .filter(AgentRuntimeIdentity.id == left_runtime_identity_id)
            .first()
        )
        right = (
            self._db.query(AgentRuntimeIdentity)
            .filter(AgentRuntimeIdentity.id == right_runtime_identity_id)
            .first()
        )
        if left is None or right is None:
            receipt = self._store_peer_receipt(
                left=left_runtime_identity_id,
                right=right_runtime_identity_id,
                result=PeerTrustResult.DENIED.value,
                reason_code=PeerTrustReason.IDENTITY_NOT_FOUND.value,
                evidence={
                    "left_found": left is not None,
                    "right_found": right is not None,
                },
                created_by=created_by,
            )
            return receipt

        # Kill switch on either side fails closed
        for ident in (left, right):
            ks = self.kill_switch_status(
                runtime_identity_id=ident.id, ai_system_id=ai_system_id
            )
            if ks["blocked"]:
                receipt = self._store_peer_receipt(
                    left=left_runtime_identity_id,
                    right=right_runtime_identity_id,
                    result=PeerTrustResult.DENIED.value,
                    reason_code=PeerTrustReason.KILL_SWITCH.value,
                    evidence={"kill_switch": ks, "identity_id": str(ident.id)},
                    created_by=created_by,
                )
                return receipt

        if (
            left.status != RuntimeIdentityStatus.ACTIVE.value
            or right.status != RuntimeIdentityStatus.ACTIVE.value
        ):
            receipt = self._store_peer_receipt(
                left=left_runtime_identity_id,
                right=right_runtime_identity_id,
                result=PeerTrustResult.DENIED.value,
                reason_code=PeerTrustReason.IDENTITY_NOT_ACTIVE.value,
                evidence={"left_status": left.status, "right_status": right.status},
                created_by=created_by,
            )
            return receipt

        left_att = self._attestation_status(left_runtime_identity_id)
        right_att = self._attestation_status(right_runtime_identity_id)
        if left_att == "BYPASS_DETECTED" or right_att == "BYPASS_DETECTED":
            receipt = self._store_peer_receipt(
                left=left_runtime_identity_id,
                right=right_runtime_identity_id,
                result=PeerTrustResult.DENIED.value,
                reason_code=PeerTrustReason.ATTESTATION_BYPASS.value,
                evidence={
                    "left_attestation": left_att,
                    "right_attestation": right_att,
                },
                created_by=created_by,
            )
            return receipt

        return self._store_peer_receipt(
            left=left_runtime_identity_id,
            right=right_runtime_identity_id,
            result=PeerTrustResult.TRUSTED.value,
            reason_code=PeerTrustReason.BOTH_ACTIVE.value,
            evidence={
                "left_attestation": left_att,
                "right_attestation": right_att,
            },
            created_by=created_by,
        )

    def list_peer_receipts(
        self, *, limit: int = 50, offset: int = 0
    ) -> list[dict[str, Any]]:
        rows = (
            self._db.query(PeerTrustReceipt)
            .order_by(PeerTrustReceipt.created_at.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )
        return [self._serialize_peer(r) for r in rows]

    def _store_peer_receipt(
        self,
        *,
        left: UUID,
        right: UUID,
        result: str,
        reason_code: str,
        evidence: dict[str, Any] | None,
        created_by: str,
    ) -> dict[str, Any]:
        row = PeerTrustReceipt(
            left_runtime_identity_id=left,
            right_runtime_identity_id=right,
            result=result,
            reason_code=reason_code,
            evidence=evidence,
            created_by=created_by,
        )
        self._db.add(row)
        self._db.commit()
        self._db.refresh(row)
        return self._serialize_peer(row)

    # --- Authorize / escape ----------------------------------------------

    def authorize_action(
        self,
        *,
        session_id: UUID,
        action_kind: str,
        path: str | None = None,
        network_target: str | None = None,
        env_key: str | None = None,
    ) -> dict[str, Any]:
        session = (
            self._db.query(SandboxSession)
            .filter(SandboxSession.id == session_id)
            .first()
        )
        if session is None:
            raise SandboxNotFoundError("Sandbox session not found")

        if session.status != SandboxSessionStatus.ACTIVE.value:
            return {
                "decision": AuthorizeDecision.DENY.value,
                "escape_class": None,
                "reason_code": DenyReason.SESSION_INACTIVE.value,
                "message": f"Sandbox session is {session.status}",
                "session_id": str(session.id),
            }

        ks = self.kill_switch_status(
            runtime_identity_id=session.runtime_identity_id,
            ai_system_id=session.ai_system_id,
        )
        if ks["blocked"]:
            return {
                "decision": AuthorizeDecision.DENY.value,
                "escape_class": None,
                "reason_code": DenyReason.KILL_SWITCH.value,
                "message": ks["message"],
                "session_id": str(session.id),
            }

        profile = (
            self._db.query(SandboxProfile)
            .filter(SandboxProfile.id == session.profile_id)
            .first()
        )
        if profile is None:
            return {
                "decision": AuthorizeDecision.DENY.value,
                "escape_class": None,
                "reason_code": DenyReason.PROFILE_NOT_FOUND.value,
                "message": "Sandbox profile missing",
                "session_id": str(session.id),
            }

        classified = classify_action(
            action_kind=action_kind,
            constraints=profile.constraints or {},
            path=path,
            network_target=network_target,
            env_key=env_key,
        )
        return {
            **classified,
            "session_id": str(session.id),
            "profile_id": str(profile.id),
            "runtime_identity_id": str(session.runtime_identity_id),
        }

    # --- Serialization ---------------------------------------------------

    def _serialize_profile(self, row: SandboxProfile) -> dict[str, Any]:
        return {
            "id": str(row.id),
            "profile_key": row.profile_key,
            "name": row.name,
            "description": row.description,
            "constraints": row.constraints or {},
            "status": row.status,
            "created_by": row.created_by,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }

    def _serialize_session(self, row: SandboxSession) -> dict[str, Any]:
        return {
            "id": str(row.id),
            "profile_id": str(row.profile_id),
            "runtime_identity_id": str(row.runtime_identity_id),
            "peer_runtime_identity_id": (
                str(row.peer_runtime_identity_id)
                if row.peer_runtime_identity_id
                else None
            ),
            "ai_system_id": str(row.ai_system_id) if row.ai_system_id else None,
            "status": row.status,
            "metadata": row.metadata_json,
            "created_by": row.created_by,
            "closed_at": row.closed_at.isoformat() if row.closed_at else None,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }

    def _serialize_peer(self, row: PeerTrustReceipt) -> dict[str, Any]:
        return {
            "id": str(row.id),
            "left_runtime_identity_id": str(row.left_runtime_identity_id),
            "right_runtime_identity_id": str(row.right_runtime_identity_id),
            "result": row.result,
            "reason_code": row.reason_code,
            "evidence": row.evidence,
            "created_by": row.created_by,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
