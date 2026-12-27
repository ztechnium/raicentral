"""Build evidence-backed OWASP Agentic Top 10 coverage matrix."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from rai_gateway.owasp_agentic.catalog import AGENTIC_TOP10, AgenticCategory
from rai_gateway.owasp_agentic.evidence import (
    CategoryEvidencePlan,
    EvidenceRef,
    plans_by_id,
    probe_modules,
)


class CoverageStatus(StrEnum):
    FULL = "FULL"
    PARTIAL = "PARTIAL"
    MISSING = "MISSING"


@dataclass(frozen=True)
class CategoryMapping:
    category_id: str
    title: str
    status: CoverageStatus
    rationale: str
    evidence: tuple[EvidenceRef, ...]
    module_presence: dict[str, bool] = field(default_factory=dict)
    blockers: tuple[str, ...] = ()


@dataclass
class MappingReport:
    """Evidence-backed matrix. Never a certification claim."""

    framework: str
    framework_version: str
    certification_claim: bool
    categories: list[CategoryMapping]
    notes: str = ""

    def by_id(self) -> dict[str, CategoryMapping]:
        return {c.category_id: c for c in self.categories}

    def counts(self) -> dict[str, int]:
        out = {s.value: 0 for s in CoverageStatus}
        for row in self.categories:
            out[row.status.value] += 1
        return out

    def to_dict(self) -> dict[str, Any]:
        return {
            "framework": self.framework,
            "framework_version": self.framework_version,
            "certification_claim": self.certification_claim,
            "notes": self.notes,
            "counts": self.counts(),
            "categories": [
                {
                    "id": c.category_id,
                    "title": c.title,
                    "status": c.status.value,
                    "rationale": c.rationale,
                    "blockers": list(c.blockers),
                    "module_presence": dict(c.module_presence),
                    "evidence": [
                        {
                            "work_package": e.work_package,
                            "module": e.module,
                            "doc_path": e.doc_path,
                            "control_summary": e.control_summary,
                            "weight": e.weight,
                        }
                        for e in c.evidence
                    ],
                }
                for c in self.categories
            ],
        }


def _doc_exists(doc_path: str | None, *, repo_root: Path | None) -> bool | None:
    if not doc_path:
        return None
    if repo_root is None:
        return None
    return (repo_root / doc_path).is_file()


def _status_for_plan(
    plan: CategoryEvidencePlan,
    presence: dict[str, bool],
) -> tuple[CoverageStatus, str, tuple[str, ...]]:
    required = plan.required_modules_for_full
    if not required:
        return (
            CoverageStatus.MISSING,
            "No required modules configured for this category",
            (),
        )

    present_required = [m for m in required if presence.get(m)]
    missing_required = [m for m in required if not presence.get(m)]
    supporting = [
        e.module
        for e in plan.evidence
        if e.weight == "supporting" and e.module and presence.get(e.module)
    ]

    if not missing_required:
        return (
            CoverageStatus.FULL,
            "All required evidence modules are importable on this tree",
            (),
        )
    if present_required or supporting:
        blockers = tuple(f"missing_module:{m}" for m in missing_required)
        return (
            CoverageStatus.PARTIAL,
            (
                "Some Core controls present; required modules still missing: "
                + ", ".join(missing_required)
            ),
            blockers,
        )
    blockers = tuple(f"missing_module:{m}" for m in missing_required)
    return (
        CoverageStatus.MISSING,
        "No required evidence modules importable on this tree",
        blockers,
    )


def build_owasp_agentic_mapping(
    *,
    repo_root: Path | None = None,
) -> MappingReport:
    """Produce the ASI01–ASI10 matrix with evidence-backed statuses."""
    plans = plans_by_id()
    all_modules: set[str] = set()
    for plan in plans.values():
        all_modules.update(plan.required_modules_for_full)
        for ref in plan.evidence:
            if ref.module:
                all_modules.add(ref.module)
    presence = probe_modules(sorted(all_modules))

    rows: list[CategoryMapping] = []
    for category in AGENTIC_TOP10:
        plan = plans.get(category.id)
        if plan is None:
            rows.append(
                CategoryMapping(
                    category_id=category.id,
                    title=category.title,
                    status=CoverageStatus.MISSING,
                    rationale="No evidence plan registered",
                    evidence=(),
                    blockers=("missing_evidence_plan",),
                )
            )
            continue
        status, rationale, blockers = _status_for_plan(plan, presence)
        # Doc presence is informational only; does not upgrade FULL alone.
        doc_notes = []
        for ref in plan.evidence:
            exists = _doc_exists(ref.doc_path, repo_root=repo_root)
            if exists is False:
                doc_notes.append(f"doc_missing:{ref.doc_path}")
        if doc_notes and status == CoverageStatus.FULL:
            # Downgrade if claimed docs are absent in a provided repo root.
            status = CoverageStatus.PARTIAL
            rationale += "; documentation gaps: " + ", ".join(doc_notes)
            blockers = blockers + tuple(doc_notes)
        rows.append(
            CategoryMapping(
                category_id=category.id,
                title=category.title,
                status=status,
                rationale=rationale,
                evidence=plan.evidence,
                module_presence={
                    m: presence.get(m, False)
                    for m in sorted(
                        {
                            *(plan.required_modules_for_full),
                            *(e.module for e in plan.evidence if e.module),
                        }
                    )
                },
                blockers=blockers,
            )
        )

    return MappingReport(
        framework="OWASP Top 10 for Agentic Applications",
        framework_version="2026",
        certification_claim=False,
        categories=rows,
        notes=(
            "Evidence-backed engineering mapping only. RaiCentral does not claim "
            "OWASP certification, regulatory compliance, or a completed penetration test."
        ),
    )


def assert_complete_catalog(
    categories: list[AgenticCategory] | tuple[AgenticCategory, ...] = AGENTIC_TOP10,
) -> None:
    ids = [c.id for c in categories]
    expected = [f"ASI{i:02d}" for i in range(1, 11)]
    if ids != expected:
        raise AssertionError(f"Catalog must be ASI01..ASI10 in order; got {ids}")
