"""Runtime authority resolution for WP2 / Authority V2."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from rai_gateway.core.tenant_scope import current_scope, scope_to_agent
from rai_gateway.identity.authority_snapshot import (
    proof_from_api_key_credential,
    proof_from_mtls,
    proof_from_oidc,
    proof_from_virtual_key,
    snapshot_and_digest,
)
from rai_gateway.identity.domain import (
    AuthorityDenialReason,
    DelegationScope,
    RuntimeAuthenticationProof,
    RuntimeIdentityStatus,
)
from rai_gateway.identity.errors import AuthorityDeniedError
from rai_gateway.identity.service import CredentialService, DelegationService
from rai_gateway.models.identity import (
    AgentRuntimeIdentity,
    RuntimeCredential,
)
from rai_gateway.models.registry import Agent, AgentVersion, AISystem
from rai_gateway.registry.eligibility import (
    EligibilityResult,
    EligibilityService,
    runtime_environment,
)


@dataclass
class DelegationChainEntry:
    delegation_id: UUID
    delegator_type: str
    delegator_id: str
    scope: dict[str, Any]
    revision: int | None = None
    stored_status: str | None = None
    scope_digest: str | None = None


@dataclass
class RuntimeAuthorityContext:
    runtime_identity: AgentRuntimeIdentity
    ai_system: AISystem
    agent: Agent
    agent_version: AgentVersion
    credential: RuntimeCredential | None
    initiating_principal: str | None
    authentication_proof: RuntimeAuthenticationProof | None = None
    authority_digest: str | None = None
    authority_snapshot: dict[str, Any] | None = None
    delegation_chain: list[DelegationChainEntry] = field(default_factory=list)
    effective_scope: DelegationScope = field(default_factory=DelegationScope)
    eligibility: EligibilityResult | None = None


@dataclass
class AuthenticatedRuntimeContext:
    runtime_identity: AgentRuntimeIdentity
    credential: RuntimeCredential | None = None
    authentication_proof: RuntimeAuthenticationProof | None = None
    claimed_agent_id: UUID | None = None
    claimed_version_id: UUID | None = None
    delegation_id: UUID | None = None


class RuntimeAuthorityResolver:
    """Central fail-closed runtime authority resolution."""

    def __init__(self, db: Session) -> None:
        self._db = db
        self._credential_service = CredentialService(db)
        self._delegation_service = DelegationService(db)
        self._eligibility = EligibilityService(db)

    def authenticate_credential(
        self, plaintext_secret: str
    ) -> RuntimeCredential | None:
        return self._credential_service.authenticate(plaintext_secret)

    def resolve(
        self, auth_context: AuthenticatedRuntimeContext
    ) -> RuntimeAuthorityContext:
        identity = auth_context.runtime_identity
        credential = auth_context.credential
        scope_to_agent(self._db, identity.agent_id)
        self._check_identity_lifecycle(identity)
        if (
            auth_context.claimed_agent_id
            and auth_context.claimed_agent_id != identity.agent_id
        ):
            raise AuthorityDeniedError(
                AuthorityDenialReason.IDENTITY_VERSION_MISMATCH.value,
                "Authenticated identity does not match claimed agent",
            )
        if (
            auth_context.claimed_version_id
            and auth_context.claimed_version_id != identity.agent_version_id
        ):
            raise AuthorityDeniedError(
                AuthorityDenialReason.IDENTITY_VERSION_MISMATCH.value,
                "Authenticated identity does not match claimed agent version",
            )
        agent = self._db.query(Agent).filter(Agent.id == identity.agent_id).first()
        version = (
            self._db.query(AgentVersion)
            .filter(AgentVersion.id == identity.agent_version_id)
            .first()
        )
        if not agent or not version:
            raise AuthorityDeniedError(
                AuthorityDenialReason.AGENT_VERSION_INELIGIBLE.value,
                "Bound agent version records are missing",
            )
        system = (
            self._db.query(AISystem).filter(AISystem.id == agent.ai_system_id).first()
        )
        if not system:
            raise AuthorityDeniedError(
                AuthorityDenialReason.AGENT_VERSION_INELIGIBLE.value,
                "AI system record is missing",
            )
        eligibility = self._eligibility.evaluate(
            system_id=system.id,
            agent_id=agent.id,
            version_id=version.id,
            environment=runtime_environment(identity.environment),
            system=system,
            agent=agent,
            version=version,
        )
        if not eligibility.eligible:
            reason = self._map_eligibility_reason(eligibility.reason)
            raise AuthorityDeniedError(reason, eligibility.reason)
        chain_entries: list[DelegationChainEntry] = []
        effective_scope = DelegationScope()
        initiating_principal: str | None = None
        if auth_context.delegation_id:
            chain = self._delegation_service.resolve_active_chain(
                auth_context.delegation_id
            )
            leaf = chain[-1]
            if leaf.delegate_runtime_identity_id != identity.id:
                raise AuthorityDeniedError(
                    AuthorityDenialReason.BROKEN_DELEGATION_CHAIN.value,
                    "Delegation does not apply to authenticated runtime identity",
                )
            effective_scope = DelegationScope()
            for grant in chain:
                chain_entries.append(
                    DelegationChainEntry(
                        delegation_id=grant.id,
                        delegator_type=grant.delegator_type,
                        delegator_id=grant.delegator_id,
                        scope=grant.scope or {},
                        revision=getattr(grant, "revision_number", None),
                        stored_status=grant.status,
                        scope_digest=getattr(grant, "scope_digest", None),
                    )
                )
                effective_scope = effective_scope.intersect(
                    DelegationScope.from_dict(grant.scope)
                )
            initiating_principal = chain[0].delegator_id
            # Intersect with version-declared resources for canonical effective scope.
            from rai_gateway.identity.version_resources import (
                load_version_resource_catalog,
            )

            catalog = load_version_resource_catalog(
                self._db,
                version.id,
            )
            effective_scope = effective_scope.resolve_against_catalog(
                model_ids=catalog.model_ids,
                data_source_ids=catalog.data_source_ids,
                mcp_server_ids=catalog.mcp_server_ids,
                tool_ids=catalog.tool_ids,
            )
        proof = auth_context.authentication_proof
        if proof is None and credential is not None:
            proof = proof_from_api_key_credential(credential.id)
        ctx = RuntimeAuthorityContext(
            runtime_identity=identity,
            ai_system=system,
            agent=agent,
            agent_version=version,
            credential=credential,
            initiating_principal=initiating_principal,
            authentication_proof=proof,
            delegation_chain=chain_entries,
            effective_scope=effective_scope,
            eligibility=eligibility,
        )
        snapshot, digest = snapshot_and_digest(ctx)
        ctx.authority_snapshot = snapshot
        ctx.authority_digest = digest
        return ctx

    def resolve_from_credential(
        self,
        plaintext_secret: str,
        *,
        claimed_agent_id: UUID | None = None,
        claimed_version_id: UUID | None = None,
        delegation_id: UUID | None = None,
    ) -> RuntimeAuthorityContext:
        import hashlib
        from datetime import datetime, timezone
        from types import SimpleNamespace

        from rai_gateway.core.tenant_scope import TenantScope, set_scope
        from rai_gateway.identity.domain import RuntimeAuthenticationProof
        from rai_gateway.provider_gateway.production.domain import PolicyCacheNamespace
        from rai_gateway.provider_gateway.production.policy_cache import (
            PolicyCacheRevocationError,
            shared_policy_cache,
        )

        use_cache = (
            delegation_id is None
            and claimed_agent_id is None
            and claimed_version_id is None
            and bool(plaintext_secret)
        )
        cache_key = (
            f"cred:{hashlib.sha256(plaintext_secret.encode('utf-8')).hexdigest()}"
            if use_cache
            else None
        )
        if use_cache and cache_key is not None:
            cached = shared_policy_cache.get(
                PolicyCacheNamespace.AUTHORITY_SNAPSHOT, cache_key
            )
            if cached is not None:
                p = cached.payload
                rid = p["runtime_identity"]["id"]
                try:
                    shared_policy_cache.fail_closed_if_revoked(rid)
                except PolicyCacheRevocationError as exc:
                    raise AuthorityDeniedError(
                        AuthorityDenialReason.IDENTITY_REVOKED.value,
                        str(exc),
                    ) from exc
                exp_iso = p["runtime_identity"].get("expires_at")
                if exp_iso:
                    exp_dt = datetime.fromisoformat(exp_iso)
                    if exp_dt.tzinfo is None:
                        exp_dt = exp_dt.replace(tzinfo=timezone.utc)
                    if exp_dt <= datetime.now(timezone.utc):
                        shared_policy_cache.invalidate_local_key(
                            PolicyCacheNamespace.AUTHORITY_SNAPSHOT, cache_key
                        )
                        raise AuthorityDeniedError(
                            AuthorityDenialReason.IDENTITY_EXPIRED.value,
                            "Runtime identity has expired",
                        )
                t_info = p.get("tenant_scope")
                existing_scope = current_scope(self._db)
                if t_info is None and existing_scope is not None:
                    # Do not overwrite an active tenant scope when cached metadata lacks tenant_scope.
                    cached = None
            if cached is not None:
                p = cached.payload
                t_info = p.get("tenant_scope")
                existing_scope = current_scope(self._db)
                if t_info is not None:
                    cached_tid = (
                        UUID(t_info["tenant_id"])
                        if t_info.get("tenant_id")
                        else None
                    )
                    cached_default = bool(t_info.get("is_default"))
                    if existing_scope is not None and (
                        existing_scope.tenant_id != cached_tid
                        or bool(existing_scope.is_default) != cached_default
                    ):
                        raise AuthorityDeniedError(
                            AuthorityDenialReason.UNKNOWN_IDENTITY.value,
                            "Credential does not belong to the active tenant scope",
                        )
                    set_scope(
                        self._db,
                        TenantScope(cached_tid, is_default=cached_default),
                    )
                else:
                    scope_to_agent(self._db, UUID(p["agent"]["id"]))
                ri = SimpleNamespace(
                    id=UUID(p["runtime_identity"]["id"]),
                    agent_id=UUID(p["runtime_identity"]["agent_id"]),
                    agent_version_id=UUID(p["runtime_identity"]["agent_version_id"]),
                    identity_key=p["runtime_identity"]["identity_key"],
                    name=p["runtime_identity"].get("name"),
                    status=p["runtime_identity"]["status"],
                    environment=p["runtime_identity"]["environment"],
                    expires_at=datetime.fromisoformat(exp_iso) if exp_iso else None,
                )
                sys_obj = SimpleNamespace(
                    id=UUID(p["ai_system"]["id"]),
                    system_key=p["ai_system"].get("system_key"),
                    name=p["ai_system"].get("name"),
                    status=p["ai_system"]["status"],
                )
                ag = SimpleNamespace(
                    id=UUID(p["agent"]["id"]),
                    ai_system_id=UUID(p["agent"]["ai_system_id"]),
                    agent_key=p["agent"].get("agent_key"),
                    name=p["agent"].get("name"),
                    status=p["agent"]["status"],
                )
                ver = SimpleNamespace(
                    id=UUID(p["agent_version"]["id"]),
                    agent_id=UUID(p["agent_version"]["agent_id"]),
                    version_number=p["agent_version"]["version_number"],
                    lifecycle_status=p["agent_version"]["lifecycle_status"],
                    configuration_digest=p["agent_version"].get("configuration_digest"),
                    material_change_status=p["agent_version"].get("material_change_status"),
                    risk_tier=p["agent_version"].get("risk_tier"),
                    content_rule_mode=p["agent_version"].get("content_rule_mode"),
                )
                cred = None
                if p.get("credential") is not None:
                    cred = SimpleNamespace(
                        id=UUID(p["credential"]["id"]),
                        runtime_identity_id=UUID(p["credential"]["runtime_identity_id"]),
                        status=p["credential"]["status"],
                    )
                ap = p["authentication_proof"]
                proof = RuntimeAuthenticationProof(
                    method=ap["method"],
                    credential_id=UUID(ap["credential_id"])
                    if ap.get("credential_id")
                    else None,
                    verified=bool(ap.get("verified", True)),
                )
                el = p["eligibility"]
                eligibility = EligibilityResult(
                    eligible=bool(el["eligible"]),
                    reason=el["reason"],
                    system_id=sys_obj.id,
                    agent_id=ag.id,
                    version_id=ver.id,
                    notes=tuple(el.get("notes") or ()),
                )
                return RuntimeAuthorityContext(
                    runtime_identity=ri,
                    ai_system=sys_obj,
                    agent=ag,
                    agent_version=ver,
                    credential=cred,
                    initiating_principal=None,
                    authentication_proof=proof,
                    authority_digest=p["authority_digest"],
                    authority_snapshot=dict(p["authority_snapshot"]),
                    delegation_chain=[],
                    effective_scope=DelegationScope(),
                    eligibility=eligibility,
                )

        def _store_authority_cache(ctx: RuntimeAuthorityContext) -> None:
            if not use_cache or cache_key is None:
                return
            sc = current_scope(self._db)
            exp = getattr(ctx.runtime_identity, "expires_at", None)
            if exp is not None and exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            payload = {
                "runtime_identity": {
                    "id": str(ctx.runtime_identity.id),
                    "agent_id": str(ctx.runtime_identity.agent_id),
                    "agent_version_id": str(ctx.runtime_identity.agent_version_id),
                    "identity_key": ctx.runtime_identity.identity_key,
                    "name": getattr(ctx.runtime_identity, "name", None),
                    "status": ctx.runtime_identity.status,
                    "environment": ctx.runtime_identity.environment,
                    "expires_at": exp.isoformat() if exp else None,
                },
                "ai_system": {
                    "id": str(ctx.ai_system.id),
                    "system_key": getattr(ctx.ai_system, "system_key", None),
                    "name": getattr(ctx.ai_system, "name", None),
                    "status": ctx.ai_system.status,
                },
                "agent": {
                    "id": str(ctx.agent.id),
                    "ai_system_id": str(ctx.agent.ai_system_id),
                    "agent_key": getattr(ctx.agent, "agent_key", None),
                    "name": getattr(ctx.agent, "name", None),
                    "status": ctx.agent.status,
                },
                "agent_version": {
                    "id": str(ctx.agent_version.id),
                    "agent_id": str(ctx.agent_version.agent_id),
                    "version_number": ctx.agent_version.version_number,
                    "lifecycle_status": ctx.agent_version.lifecycle_status,
                    "configuration_digest": getattr(
                        ctx.agent_version, "configuration_digest", None
                    ),
                    "material_change_status": getattr(
                        ctx.agent_version, "material_change_status", None
                    ),
                    "risk_tier": getattr(ctx.agent_version, "risk_tier", None),
                    "content_rule_mode": getattr(
                        ctx.agent_version, "content_rule_mode", None
                    ),
                },
                "credential": {
                    "id": str(ctx.credential.id),
                    "runtime_identity_id": str(ctx.credential.runtime_identity_id),
                    "status": ctx.credential.status,
                }
                if ctx.credential is not None
                else None,
                "authentication_proof": {
                    "method": ctx.authentication_proof.method,
                    "credential_id": str(ctx.authentication_proof.credential_id)
                    if ctx.authentication_proof.credential_id
                    else None,
                    "verified": bool(ctx.authentication_proof.verified),
                }
                if ctx.authentication_proof is not None
                else {"method": "API_KEY", "credential_id": None, "verified": True},
                "authority_digest": ctx.authority_digest,
                "authority_snapshot": ctx.authority_snapshot,
                "eligibility": {
                    "eligible": bool(ctx.eligibility.eligible)
                    if ctx.eligibility
                    else True,
                    "reason": ctx.eligibility.reason if ctx.eligibility else "",
                    "notes": list(ctx.eligibility.notes) if ctx.eligibility else [],
                },
                "tenant_scope": {
                    "tenant_id": str(sc.tenant_id) if sc.tenant_id else None,
                    "is_default": bool(sc.is_default),
                }
                if sc is not None
                else None,
            }
            shared_policy_cache.put(
                PolicyCacheNamespace.AUTHORITY_SNAPSHOT,
                cache_key,
                payload,
                ttl_seconds=15.0,
            )

        credential = self._credential_service.authenticate(plaintext_secret)
        if credential:
            identity = credential.runtime_identity
            if not identity:
                raise AuthorityDeniedError(
                    AuthorityDenialReason.UNKNOWN_IDENTITY.value,
                    "Runtime identity not found for credential",
                )
            ctx = self.resolve(
                AuthenticatedRuntimeContext(
                    credential=credential,
                    runtime_identity=identity,
                    authentication_proof=proof_from_api_key_credential(credential.id),
                    claimed_agent_id=claimed_agent_id,
                    claimed_version_id=claimed_version_id,
                    delegation_id=delegation_id,
                )
            )
            _store_authority_cache(ctx)
            return ctx

        # RAI-WP20: scoped virtual keys bind to a runtime identity without a
        # RuntimeCredential plaintext. Fail closed when the secret looks like a
        # virtual key but is unknown/revoked/expired.
        from rai_gateway.provider_gateway.virtual_keys.service import (
            VirtualKeyService,
            looks_like_virtual_key,
        )

        if looks_like_virtual_key(plaintext_secret):
            vk = VirtualKeyService(self._db).authenticate(plaintext_secret)
            if vk is None:
                raise AuthorityDeniedError(
                    AuthorityDenialReason.INVALID_CREDENTIAL.value,
                    "Invalid or revoked virtual key",
                )
            identity = (
                self._db.query(AgentRuntimeIdentity)
                .filter(AgentRuntimeIdentity.id == vk.runtime_identity_id)
                .first()
            )
            if identity is None:
                raise AuthorityDeniedError(
                    AuthorityDenialReason.UNKNOWN_IDENTITY.value,
                    "Runtime identity not found for virtual key",
                )
            ctx = self.resolve(
                AuthenticatedRuntimeContext(
                    credential=None,
                    runtime_identity=identity,
                    authentication_proof=proof_from_virtual_key(vk.id),
                    claimed_agent_id=claimed_agent_id,
                    claimed_version_id=claimed_version_id,
                    delegation_id=delegation_id,
                )
            )
            _store_authority_cache(ctx)
            return ctx

        raise AuthorityDeniedError(
            AuthorityDenialReason.INVALID_CREDENTIAL.value,
            "Invalid or revoked runtime credential",
        )

    def resolve_from_oidc(
        self,
        identity: AgentRuntimeIdentity,
        *,
        binding_id: UUID | None = None,
        issuer: str | None = None,
        subject_hash: str | None = None,
        acr: str | None = None,
        amr: list[str] | None = None,
        auth_time: Any = None,
        claimed_agent_id: UUID | None = None,
        claimed_version_id: UUID | None = None,
        delegation_id: UUID | None = None,
    ) -> RuntimeAuthorityContext:
        """OIDC path shares the same lifecycle + eligibility resolution as API keys."""
        return self.resolve(
            AuthenticatedRuntimeContext(
                runtime_identity=identity,
                credential=None,
                authentication_proof=proof_from_oidc(
                    binding_id=binding_id,
                    issuer=issuer,
                    subject_hash=subject_hash,
                    acr=acr,
                    amr=amr,
                    auth_time=auth_time,
                ),
                claimed_agent_id=claimed_agent_id,
                claimed_version_id=claimed_version_id,
                delegation_id=delegation_id,
            )
        )

    def resolve_from_mtls(
        self,
        identity: AgentRuntimeIdentity,
        *,
        binding_id: UUID | None = None,
        subject_hash: str | None = None,
        claimed_agent_id: UUID | None = None,
        claimed_version_id: UUID | None = None,
        delegation_id: UUID | None = None,
    ) -> RuntimeAuthorityContext:
        """mTLS path shares the same lifecycle + eligibility resolution as API keys."""
        return self.resolve(
            AuthenticatedRuntimeContext(
                runtime_identity=identity,
                credential=None,
                authentication_proof=proof_from_mtls(
                    binding_id=binding_id,
                    subject_hash=subject_hash,
                ),
                claimed_agent_id=claimed_agent_id,
                claimed_version_id=claimed_version_id,
                delegation_id=delegation_id,
            )
        )

    def _check_identity_lifecycle(self, identity: AgentRuntimeIdentity) -> None:
        from datetime import datetime, timezone

        if identity.status == RuntimeIdentityStatus.SUSPENDED.value:
            raise AuthorityDeniedError(
                AuthorityDenialReason.IDENTITY_SUSPENDED.value,
                "Runtime identity is suspended",
            )
        if identity.status == RuntimeIdentityStatus.REVOKED.value:
            raise AuthorityDeniedError(
                AuthorityDenialReason.IDENTITY_REVOKED.value,
                "Runtime identity is revoked",
            )
        if identity.status == RuntimeIdentityStatus.EXPIRED.value:
            raise AuthorityDeniedError(
                AuthorityDenialReason.IDENTITY_EXPIRED.value,
                "Runtime identity is expired",
            )
        if identity.expires_at and identity.expires_at <= datetime.now(timezone.utc):
            identity.status = RuntimeIdentityStatus.EXPIRED.value
            self._db.commit()
            raise AuthorityDeniedError(
                AuthorityDenialReason.IDENTITY_EXPIRED.value,
                "Runtime identity has expired",
            )

    def _map_eligibility_reason(self, reason: str) -> str:
        lowered = reason.lower()
        if "agent status" in lowered:
            return AuthorityDenialReason.AGENT_SUSPENDED.value
        if "system status" in lowered:
            return AuthorityDenialReason.AGENT_VERSION_INELIGIBLE.value
        if "version status" in lowered:
            return AuthorityDenialReason.AGENT_VERSION_INELIGIBLE.value
        return AuthorityDenialReason.AGENT_VERSION_INELIGIBLE.value
