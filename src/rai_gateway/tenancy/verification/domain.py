"""Domain types for tenant isolation verification (RAI-WP49)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class IsolationSurface(StrEnum):
    IDOR = "idor"
    SQL = "sql"
    JOBS = "jobs"
    EVENTS = "events"
    CACHE = "cache"
    EXPORT = "export"
    CREDENTIALS = "credentials"
    MIGRATION_RESTORE = "migration_restore"


class IsolationVerdict(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    PARTIAL = "PARTIAL"


@dataclass(frozen=True)
class SurfaceResult:
    surface: IsolationSurface
    verdict: IsolationVerdict
    evidence: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class VerificationReport:
    """Evidence-backed matrix for all isolation surfaces."""

    results: list[SurfaceResult]
    notes: str = ""

    def by_surface(self) -> dict[IsolationSurface, SurfaceResult]:
        return {r.surface: r for r in self.results}

    def all_passed(self) -> bool:
        return all(r.verdict == IsolationVerdict.PASS for r in self.results)

    def to_dict(self) -> dict[str, Any]:
        return {
            "all_passed": self.all_passed(),
            "notes": self.notes,
            "results": [
                {
                    "surface": r.surface.value,
                    "verdict": r.verdict.value,
                    "evidence": r.evidence,
                    "details": dict(r.details),
                }
                for r in self.results
            ],
        }
