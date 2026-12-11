"""Domain types for cross-provider model management."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any
from uuid import UUID


class HealthStatus(str, Enum):
    HEALTHY = "HEALTHY"
    UNHEALTHY = "UNHEALTHY"
    UNAVAILABLE = "UNAVAILABLE"
    UNKNOWN = "UNKNOWN"


class AllowlistEffect(str, Enum):
    ALLOW = "ALLOW"
    DENY = "DENY"


@dataclass(frozen=True)
class ProviderInfo:
    provider: str
    adapter_registered: bool
    credential_ref_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "adapter_registered": self.adapter_registered,
            "credential_ref_count": self.credential_ref_count,
        }


@dataclass(frozen=True)
class ModelCatalogEntry:
    id: UUID
    provider: str
    model_name: str
    status: str
    region: str | None
    data_residency: str | None
    health_status: str
    deployment_reference: str | None = None
    hosting_type: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "provider": self.provider,
            "model_name": self.model_name,
            "status": self.status,
            "region": self.region,
            "data_residency": self.data_residency,
            "health_status": self.health_status,
            "deployment_reference": self.deployment_reference,
            "hosting_type": self.hosting_type,
        }


@dataclass(frozen=True)
class AllowlistDecision:
    effect: AllowlistEffect
    reason_codes: list[str] = field(default_factory=list)
    human_explanation: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "effect": self.effect.value,
            "reason_codes": list(self.reason_codes),
            "human_explanation": self.human_explanation,
        }


@dataclass(frozen=True)
class HealthReport:
    provider: str
    status: HealthStatus
    detail: str
    checked_models: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "status": self.status.value,
            "detail": self.detail,
            "checked_models": self.checked_models,
        }
