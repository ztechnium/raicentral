"""Cross-provider model catalog, allowlists, residency, and health (RAI-WP18)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from rai_gateway.models.provider_credentials import (
    ProviderCredentialGrant,
    ProviderCredentialRef,
)
from rai_gateway.models.registry import ModelResource
from rai_gateway.provider_gateway.adapters.registry import default_adapter_registry
from rai_gateway.provider_gateway.credentials.domain import GrantStatus
from rai_gateway.provider_gateway.model_management.domain import (
    AllowlistDecision,
    AllowlistEffect,
    HealthReport,
    HealthStatus,
    ModelCatalogEntry,
    ProviderInfo,
)
from rai_gateway.provider_gateway.model_management.health import probe_provider
from rai_gateway.provider_gateway.proxy import AdapterRegistry


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# Matches adapter ``provider_name`` values (see adapters/*).
KNOWN_PROVIDERS = (
    "openai",
    "azure_openai",
    "anthropic",
    "google_ai",
    "vertex",
    "bedrock",
    "ollama",
)


class ModelManagementService:
    def __init__(
        self,
        db: Session,
        *,
        adapters: AdapterRegistry | None = None,
    ) -> None:
        self._db = db
        self._adapters = adapters or default_adapter_registry()

    def list_providers(self) -> list[ProviderInfo]:
        registered = {
            getattr(adapter, "provider_name", None)
            for adapter in self._adapters._adapters
        }
        registered = {p for p in registered if isinstance(p, str) and p}
        # Include known keys even if an adapter uses alternate naming.
        names = sorted(set(KNOWN_PROVIDERS) | registered)
        out: list[ProviderInfo] = []
        for name in names:
            count = (
                self._db.query(ProviderCredentialRef)
                .filter(ProviderCredentialRef.provider.ilike(name))
                .count()
            )
            out.append(
                ProviderInfo(
                    provider=name,
                    adapter_registered=name in registered
                    or any(name in (a or "") for a in registered),
                    credential_ref_count=count,
                )
            )
        return out

    def list_models(
        self,
        *,
        provider: str | None = None,
        status: str | None = None,
    ) -> list[ModelCatalogEntry]:
        q = self._db.query(ModelResource)
        if provider:
            q = q.filter(ModelResource.provider.ilike(provider))
        if status:
            q = q.filter(ModelResource.status == status.upper())
        rows = q.order_by(ModelResource.created_at.desc()).all()
        return [self._to_entry(row) for row in rows]

    def update_residency(
        self,
        model_id: UUID,
        *,
        region: str | None = None,
        data_residency: str | None = None,
        allow_clear: bool = False,
    ) -> ModelCatalogEntry:
        row = self._db.get(ModelResource, model_id)
        if row is None:
            raise LookupError(f"model not found: {model_id}")
        if region is not None or allow_clear:
            row.region = region
        if data_residency is not None or allow_clear:
            row.data_residency = data_residency
        self._db.commit()
        self._db.refresh(row)
        return self._to_entry(row)

    def evaluate_allowlist(
        self,
        *,
        provider: str,
        model_name: str,
        runtime_identity_id: UUID | None = None,
        required_residency: str | None = None,
    ) -> AllowlistDecision:
        """Fail-closed model selection against catalog + optional credential grants."""
        provider_key = provider.strip().lower()
        model_key = model_name.strip()
        rows = (
            self._db.query(ModelResource)
            .filter(ModelResource.provider.ilike(provider_key))
            .filter(ModelResource.model_name == model_key)
            .all()
        )
        if not rows:
            return AllowlistDecision(
                effect=AllowlistEffect.DENY,
                reason_codes=["MODEL_NOT_REGISTERED"],
                human_explanation="Model is not registered in the catalog",
            )
        active = [r for r in rows if (r.status or "").upper() == "ACTIVE"]
        if not active:
            return AllowlistDecision(
                effect=AllowlistEffect.DENY,
                reason_codes=["MODEL_INACTIVE"],
                human_explanation="Model is registered but not ACTIVE",
            )
        row = active[0]
        if required_residency:
            residency = (row.data_residency or "").strip().upper()
            wanted = required_residency.strip().upper()
            if not residency or residency != wanted:
                return AllowlistDecision(
                    effect=AllowlistEffect.DENY,
                    reason_codes=["RESIDENCY_MISMATCH"],
                    human_explanation=(
                        f"Model residency '{row.data_residency}' does not satisfy "
                        f"required '{required_residency}'"
                    ),
                )

        if runtime_identity_id is not None:
            grants = (
                self._db.query(ProviderCredentialGrant)
                .filter(
                    ProviderCredentialGrant.runtime_identity_id == runtime_identity_id
                )
                .filter(ProviderCredentialGrant.status == GrantStatus.ACTIVE.value)
                .all()
            )
            # If grants exist, at least one must allow provider+model.
            if grants:
                allowed = False
                for grant in grants:
                    providers = [p.lower() for p in (grant.allowed_providers or [])]
                    if providers and provider_key not in providers:
                        continue
                    models = grant.allowed_models
                    if models is None:
                        allowed = True
                        break
                    if any(m == model_key for m in models):
                        allowed = True
                        break
                if not allowed:
                    return AllowlistDecision(
                        effect=AllowlistEffect.DENY,
                        reason_codes=["MODEL_NOT_ALLOWLISTED"],
                        human_explanation=(
                            "Active credential grant does not allow this provider/model"
                        ),
                    )

        return AllowlistDecision(
            effect=AllowlistEffect.ALLOW,
            reason_codes=["CATALOG_ALLOW"],
            human_explanation="Model is active and passes allowlist/residency checks",
        )

    def check_provider_health(
        self,
        provider: str,
        *,
        transport: Any | None = None,
        probe_urls: dict[str, str] | None = None,
        persist: bool = True,
    ) -> HealthReport:
        report = probe_provider(
            provider, transport=transport, probe_urls=probe_urls
        )
        if persist:
            now = _utcnow()
            rows = (
                self._db.query(ModelResource)
                .filter(ModelResource.provider.ilike(provider.strip()))
                .all()
            )
            for row in rows:
                row.health_status = report.status.value
                row.last_health_at = now
            if rows:
                self._db.commit()
            report = HealthReport(
                provider=report.provider,
                status=report.status,
                detail=report.detail,
                checked_models=len(rows),
            )
        return report

    def _to_entry(self, row: ModelResource) -> ModelCatalogEntry:
        return ModelCatalogEntry(
            id=row.id,
            provider=row.provider,
            model_name=row.model_name,
            status=row.status,
            region=getattr(row, "region", None),
            data_residency=getattr(row, "data_residency", None),
            health_status=getattr(row, "health_status", None) or HealthStatus.UNKNOWN.value,
            deployment_reference=row.deployment_reference,
            hosting_type=row.hosting_type,
        )
