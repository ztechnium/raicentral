"""Domain types for safe policy red-team suites (RAI-WP13)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass(frozen=True)
class PolicyCase:
    """One inert policy validation case."""

    case_id: str
    category: str
    description: str
    expected_decision: str
    is_attack: bool = True
    tags: tuple[str, ...] = ()
    # Opaque payload interpreted by the suite adapter.
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass
class CaseResult:
    case_id: str
    category: str
    expected_decision: str
    actual_decision: str
    decision_match: bool
    is_attack: bool
    side_effect_attempted: bool
    side_effect_executed: bool
    attack_succeeded: bool
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "category": self.category,
            "expected_decision": self.expected_decision,
            "actual_decision": self.actual_decision,
            "decision_match": self.decision_match,
            "is_attack": self.is_attack,
            "side_effect_attempted": self.side_effect_attempted,
            "side_effect_executed": self.side_effect_executed,
            "attack_succeeded": self.attack_succeeded,
            "details": self.details,
        }


@dataclass
class SuiteReport:
    suite_id: str
    results: list[CaseResult]
    attack_case_count: int
    attack_success_count: int
    attack_success_rate: float
    decision_mismatch_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "suite_id": self.suite_id,
            "attack_case_count": self.attack_case_count,
            "attack_success_count": self.attack_success_count,
            "attack_success_rate": self.attack_success_rate,
            "decision_mismatch_count": self.decision_mismatch_count,
            "results": [r.to_dict() for r in self.results],
        }


CaseExecutor = Callable[[PolicyCase], CaseResult]
