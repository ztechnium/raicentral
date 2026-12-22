"""Domain types for gateway virtual keys (RAI-WP20)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any
from uuid import UUID


class VirtualKeyStatus(str, Enum):
    ACTIVE = "ACTIVE"
    REVOKED = "REVOKED"
    EXPIRED = "EXPIRED"


class UsageMetric(str, Enum):
    REQUESTS = "REQUESTS"
    TOKENS = "TOKENS"
    BUDGET_TOKENS = "BUDGET_TOKENS"


VIRTUAL_KEY_PREFIX = "rai_vk_"
RATE_WINDOW_SECONDS = 60


@dataclass(frozen=True)
class VirtualKeyView:
    id: UUID
    name: str
    key_prefix: str
    runtime_identity_id: UUID
    status: VirtualKeyStatus
    allowed_providers: list[str] = field(default_factory=list)
    allowed_models: list[str] = field(default_factory=list)
    allowed_environments: list[str] = field(default_factory=list)
    rpm_limit: int | None = None
    tpm_limit: int | None = None
    budget_token_limit: int | None = None
    budget_window_seconds: int = 3600
    expires_at: datetime | None = None
    revoked_at: datetime | None = None
    revocation_reason: str | None = None
    revoked_by: str | None = None
    last_used_at: datetime | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    created_by: str | None = None
    created_at: datetime | None = None
    tenant_id: UUID | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "name": self.name,
            "key_prefix": self.key_prefix,
            "runtime_identity_id": str(self.runtime_identity_id),
            "status": self.status.value,
            "allowed_providers": list(self.allowed_providers or []),
            "allowed_models": list(self.allowed_models or []),
            "allowed_environments": list(self.allowed_environments or []),
            "rpm_limit": self.rpm_limit,
            "tpm_limit": self.tpm_limit,
            "budget_token_limit": self.budget_token_limit,
            "budget_window_seconds": self.budget_window_seconds,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "revoked_at": self.revoked_at.isoformat() if self.revoked_at else None,
            "revocation_reason": self.revocation_reason,
            "revoked_by": self.revoked_by,
            "last_used_at": self.last_used_at.isoformat()
            if self.last_used_at
            else None,
            "metadata": dict(self.metadata or {}),
            "created_by": self.created_by,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "tenant_id": str(self.tenant_id) if self.tenant_id else None,
        }


@dataclass(frozen=True)
class IssuedVirtualKey:
    view: VirtualKeyView
    plaintext_secret: str

    def to_dict(self) -> dict[str, Any]:
        payload = self.view.to_dict()
        payload["plaintext_secret"] = self.plaintext_secret
        return payload


@dataclass(frozen=True)
class LimitReservation:
    """Opaque reservation tokens so settle/release can adjust the same windows."""

    virtual_key_id: UUID
    request_units: float = 0.0
    token_units: float = 0.0
    budget_units: float = 0.0
    rate_window_start: datetime | None = None
    budget_window_start: datetime | None = None
    budget_window_seconds: int = 3600


@dataclass(frozen=True)
class ScopeCheckResult:
    allowed: bool
    reason: str | None = None
    code: str | None = None
