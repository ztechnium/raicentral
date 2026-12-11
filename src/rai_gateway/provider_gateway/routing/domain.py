"""Domain types for gateway routing and fallback (RAI-WP19)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any
from uuid import UUID


class RouteStrategy(str, Enum):
    PRIORITY = "PRIORITY"
    ROUND_ROBIN = "ROUND_ROBIN"
    WEIGHTED = "WEIGHTED"


class CircuitState(str, Enum):
    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"


class RouteStatus(str, Enum):
    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"


@dataclass(frozen=True)
class RouteCandidate:
    provider: str
    model_name: str
    weight: int = 1
    priority: int = 100
    enabled: bool = True

    def key(self) -> str:
        return f"{self.provider.strip().lower()}::{self.model_name.strip()}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model_name": self.model_name,
            "weight": self.weight,
            "priority": self.priority,
            "enabled": self.enabled,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> RouteCandidate:
        return cls(
            provider=str(raw.get("provider") or "").strip(),
            model_name=str(raw.get("model_name") or "").strip(),
            weight=max(1, int(raw.get("weight") or 1)),
            priority=int(raw.get("priority") or 100),
            enabled=bool(raw.get("enabled", True)),
        )


@dataclass(frozen=True)
class RouteProfileView:
    id: UUID
    name: str
    strategy: RouteStrategy
    status: RouteStatus
    required_residency: str | None
    candidates: list[RouteCandidate]
    circuit_failure_threshold: int
    circuit_recovery_seconds: int
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "name": self.name,
            "strategy": self.strategy.value,
            "status": self.status.value,
            "required_residency": self.required_residency,
            "candidates": [c.to_dict() for c in self.candidates],
            "circuit_failure_threshold": self.circuit_failure_threshold,
            "circuit_recovery_seconds": self.circuit_recovery_seconds,
            "metadata": dict(self.metadata or {}),
        }


@dataclass(frozen=True)
class CandidateDecision:
    candidate: RouteCandidate
    eligible: bool
    circuit_state: CircuitState
    reason_codes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate": self.candidate.to_dict(),
            "eligible": self.eligible,
            "circuit_state": self.circuit_state.value,
            "reason_codes": list(self.reason_codes),
        }


@dataclass(frozen=True)
class SelectionResult:
    route_name: str
    strategy: RouteStrategy
    selected: RouteCandidate | None
    ordered_eligible: list[RouteCandidate]
    decisions: list[CandidateDecision]
    reason_codes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "route_name": self.route_name,
            "strategy": self.strategy.value,
            "selected": self.selected.to_dict() if self.selected else None,
            "ordered_eligible": [c.to_dict() for c in self.ordered_eligible],
            "decisions": [d.to_dict() for d in self.decisions],
            "reason_codes": list(self.reason_codes),
        }
