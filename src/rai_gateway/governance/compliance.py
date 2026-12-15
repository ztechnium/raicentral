"""RAI-WP37: framework registry, NIST/ISO/EU mappings, compliance export.

Illustrative mappings only — never a certification or regulatory claim.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from rai_gateway.governance.controls import (
    PILOT_FRAMEWORK_KEY,
    ensure_pilot_control_framework,
)
from rai_gateway.governance.domain import (
    ControlAssessmentStatus,
    ExceptionStatus,
    ReviewStatus,
)
from rai_gateway.governance.errors import GovernanceNotFoundError
from rai_gateway.models.governance import (
    ControlAssessment,
    ControlFramework,
    ControlMapping,
    ControlObjective,
    ControlRequirement,
    GovernanceException,
    GovernanceReview,
)

# Canonical external framework keys used in ControlMapping.external_framework
NIST_AI_RMF = "NIST AI RMF"
ISO_42001 = "ISO/IEC 42001"
EU_AI_ACT = "EU AI Act"

EXTERNAL_FRAMEWORK_REGISTRY: tuple[dict[str, str], ...] = (
    {
        "key": NIST_AI_RMF,
        "name": "NIST AI Risk Management Framework",
        "version": "1.0",
        "description": (
            "Illustrative mapping to NIST AI RMF functions/categories. "
            "Not a NIST certification claim."
        ),
    },
    {
        "key": ISO_42001,
        "name": "ISO/IEC 42001 Artificial Intelligence Management System",
        "version": "2023",
        "description": (
            "Illustrative mapping to selected ISO/IEC 42001 clauses. "
            "Not an ISO certification claim."
        ),
    },
    {
        "key": EU_AI_ACT,
        "name": "EU Artificial Intelligence Act",
        "version": "2024",
        "description": (
            "Illustrative mapping to selected EU AI Act obligations. "
            "Not a conformity assessment or CE-mark claim."
        ),
    },
)

# Maps pilot requirement_key → list of (external_framework, external_id, title)
_ILLUSTRATIVE_MAPPINGS: dict[str, list[tuple[str, str, str]]] = {
    "GOV-01": [
        (
            NIST_AI_RMF,
            "GOVERN-1.1",
            "Policies, processes, procedures across the AI lifecycle",
        ),
        (ISO_42001, "5.1", "Leadership and commitment"),
        (EU_AI_ACT, "Art.9", "Risk management system (high-risk)"),
    ],
    "GOV-02": [
        (NIST_AI_RMF, "GOVERN-1.2", "Accountability structures"),
        (ISO_42001, "5.3", "Roles, responsibilities and authorities"),
        (EU_AI_ACT, "Art.16", "Obligations of providers of high-risk AI systems"),
    ],
    "RISK-01": [
        (NIST_AI_RMF, "MAP-1.1", "Context is established and understood"),
        (ISO_42001, "6.1", "Actions to address risks and opportunities"),
        (EU_AI_ACT, "Art.9", "Risk management system"),
    ],
    "RISK-02": [
        (NIST_AI_RMF, "MANAGE-1.1", "Risks are prioritized and managed"),
        (ISO_42001, "8.2", "AI risk assessment"),
        (EU_AI_ACT, "Art.9", "Risk management residual risk"),
    ],
    "ID-01": [
        (NIST_AI_RMF, "GOVERN-2.1", "Roles and responsibilities are assigned"),
        (ISO_42001, "5.3", "Organizational roles"),
        (EU_AI_ACT, "Art.26", "Obligations of deployers"),
    ],
    "ID-02": [
        (NIST_AI_RMF, "GOVERN-2.2", "Lines of communication"),
        (ISO_42001, "7.5", "Documented information"),
        (EU_AI_ACT, "Art.15", "Accuracy, robustness and cybersecurity"),
    ],
    "ACT-01": [
        (NIST_AI_RMF, "MANAGE-2.3", "AI system risks and benefits are managed"),
        (ISO_42001, "8.4", "AI system operation"),
        (EU_AI_ACT, "Art.14", "Human oversight"),
    ],
    "ACT-02": [
        (NIST_AI_RMF, "MANAGE-2.4", "Risk treatments include human oversight"),
        (ISO_42001, "8.4", "Human oversight of AI systems"),
        (EU_AI_ACT, "Art.14", "Human oversight"),
    ],
    "EVAL-01": [
        (NIST_AI_RMF, "MEASURE-2.1", "Measurement approaches are evaluated"),
        (ISO_42001, "9.1", "Monitoring, measurement, analysis and evaluation"),
        (EU_AI_ACT, "Art.15", "Accuracy and robustness"),
    ],
    "EVAL-02": [
        (NIST_AI_RMF, "MEASURE-2.3", "AI system performance is tracked"),
        (ISO_42001, "9.2", "Internal audit"),
        (EU_AI_ACT, "Art.43", "Conformity assessment (illustrative)"),
    ],
    "MON-01": [
        (NIST_AI_RMF, "MEASURE-1.1", "Processes for measuring AI risks"),
        (ISO_42001, "9.1", "Monitoring"),
        (EU_AI_ACT, "Art.61", "Post-market monitoring"),
    ],
    "MON-02": [
        (NIST_AI_RMF, "MANAGE-4.1", "Risk controls are applied"),
        (ISO_42001, "8.3", "AI system impact assessment"),
        (EU_AI_ACT, "Art.72", "Post-market monitoring for high-risk"),
    ],
    "INC-01": [
        (NIST_AI_RMF, "MANAGE-4.3", "Negative impacts are managed"),
        (ISO_42001, "10.2", "Nonconformity and corrective action"),
        (EU_AI_ACT, "Art.62", "Serious incident reporting"),
    ],
    "EVD-01": [
        (NIST_AI_RMF, "GOVERN-3.2", "Processes for data governance"),
        (ISO_42001, "7.5", "Documented information"),
        (EU_AI_ACT, "Art.12", "Record-keeping"),
    ],
    "EVD-02": [
        (NIST_AI_RMF, "GOVERN-4.2", "Risk management activities are documented"),
        (ISO_42001, "7.5", "Documented information control"),
        (EU_AI_ACT, "Art.11", "Technical documentation"),
    ],
}

_PASS_STATUSES = frozenset(
    {
        ControlAssessmentStatus.SATISFIED.value,
        ControlAssessmentStatus.EXCEPTION_APPROVED.value,
    }
)
_PARTIAL_STATUSES = frozenset({ControlAssessmentStatus.PARTIALLY_SATISFIED.value})
_FAIL_STATUSES = frozenset({ControlAssessmentStatus.NOT_SATISFIED.value})
_SKIP_STATUSES = frozenset({ControlAssessmentStatus.NOT_APPLICABLE.value})


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _digest(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def ensure_compliance_framework_registry(
    db: Session, *, created_by: str = "system"
) -> dict[str, Any]:
    """Ensure pilot pack exists and illustrative NIST/ISO/EU mappings are seeded."""
    pilot = ensure_pilot_control_framework(db, created_by=created_by)
    requirements = (
        db.query(ControlRequirement)
        .join(ControlObjective, ControlRequirement.objective_id == ControlObjective.id)
        .filter(ControlObjective.framework_id == pilot.id)
        .all()
    )
    by_key = {r.requirement_key: r for r in requirements}

    created = 0
    for req_key, mappings in _ILLUSTRATIVE_MAPPINGS.items():
        requirement = by_key.get(req_key)
        if requirement is None:
            continue
        for external_framework, external_id, title in mappings:
            existing = (
                db.query(ControlMapping)
                .filter(
                    ControlMapping.internal_requirement_id == requirement.id,
                    ControlMapping.external_framework == external_framework,
                    ControlMapping.external_requirement_id == external_id,
                )
                .first()
            )
            if existing:
                continue
            db.add(
                ControlMapping(
                    internal_requirement_id=requirement.id,
                    external_framework=external_framework,
                    external_requirement_id=external_id,
                    external_requirement_title=title,
                    notes=(
                        "Illustrative WP37 mapping for evidence packages; "
                        "not a certification claim."
                    ),
                )
            )
            created += 1

    if created:
        db.commit()
    else:
        db.flush()

    return {
        "pilot_framework_id": str(pilot.id),
        "mappings_created": created,
        "external_frameworks": [f["key"] for f in EXTERNAL_FRAMEWORK_REGISTRY],
    }


def list_framework_registry(db: Session) -> list[dict[str, Any]]:
    """Return internal pilot + external NIST/ISO/EU registry entries."""
    ensure_compliance_framework_registry(db)
    pilot = (
        db.query(ControlFramework)
        .filter(ControlFramework.framework_key == PILOT_FRAMEWORK_KEY)
        .first()
    )
    items: list[dict[str, Any]] = []
    if pilot is not None:
        obj_count = (
            db.query(ControlObjective)
            .filter(ControlObjective.framework_id == pilot.id)
            .count()
        )
        map_count = (
            db.query(ControlMapping)
            .join(
                ControlRequirement,
                ControlMapping.internal_requirement_id == ControlRequirement.id,
            )
            .join(
                ControlObjective,
                ControlRequirement.objective_id == ControlObjective.id,
            )
            .filter(ControlObjective.framework_id == pilot.id)
            .count()
        )
        items.append(
            {
                "framework_key": pilot.framework_key,
                "name": pilot.name,
                "version": pilot.version,
                "description": pilot.description,
                "kind": "internal",
                "is_internal": True,
                "published": pilot.published,
                "objective_count": obj_count,
                "mapping_count": map_count,
                "certification_claim": False,
            }
        )

    for ext in EXTERNAL_FRAMEWORK_REGISTRY:
        map_count = (
            db.query(ControlMapping)
            .filter(ControlMapping.external_framework == ext["key"])
            .count()
        )
        items.append(
            {
                "framework_key": ext["key"],
                "name": ext["name"],
                "version": ext["version"],
                "description": ext["description"],
                "kind": "external",
                "is_internal": False,
                "published": True,
                "objective_count": 0,
                "mapping_count": map_count,
                "certification_claim": False,
            }
        )
    return items


def list_framework_mappings(
    db: Session, *, external_framework: str | None = None
) -> list[dict[str, Any]]:
    """List control mappings, optionally filtered by external framework key."""
    ensure_compliance_framework_registry(db)
    if external_framework:
        known = {f["key"] for f in EXTERNAL_FRAMEWORK_REGISTRY}
        exists = (
            db.query(ControlMapping.id)
            .filter(ControlMapping.external_framework == external_framework)
            .first()
        )
        if exists is None and external_framework not in known:
            raise GovernanceNotFoundError(
                f"Unknown external framework: {external_framework}"
            )

    q = db.query(ControlMapping, ControlRequirement).join(
        ControlRequirement,
        ControlMapping.internal_requirement_id == ControlRequirement.id,
    )
    if external_framework:
        q = q.filter(ControlMapping.external_framework == external_framework)
    rows = q.order_by(
        ControlMapping.external_framework, ControlMapping.external_requirement_id
    ).all()
    return [
        {
            "id": str(mapping.id),
            "internal_requirement_id": str(mapping.internal_requirement_id),
            "internal_requirement_key": requirement.requirement_key,
            "external_framework": mapping.external_framework,
            "external_requirement_id": mapping.external_requirement_id,
            "external_requirement_title": mapping.external_requirement_title,
            "notes": mapping.notes,
            "certification_claim": False,
        }
        for mapping, requirement in rows
    ]


def _effectiveness_counts(db: Session, *, ai_system_id: UUID | None) -> dict[str, int]:
    q = db.query(ControlAssessment)
    if ai_system_id is not None:
        q = q.filter(ControlAssessment.ai_system_id == ai_system_id)
    rows = q.all()
    passed = partial = failed = not_assessed = skipped = 0
    for row in rows:
        status = (row.status or "").upper()
        if status in _PASS_STATUSES:
            passed += 1
        elif status in _FAIL_STATUSES:
            failed += 1
        elif status in _PARTIAL_STATUSES:
            partial += 1
        elif status in _SKIP_STATUSES:
            skipped += 1
        else:
            not_assessed += 1
    total = len(rows)
    scored = passed + partial + failed
    return {
        "assessments_total": total,
        "effective_pass": passed,
        "effective_partial": partial,
        "effective_fail": failed,
        "not_applicable": skipped,
        "not_assessed": not_assessed,
        "effectiveness_pct": round((passed / scored) * 100, 1) if scored else 0.0,
    }


def build_compliance_report(
    db: Session, *, ai_system_id: UUID | None = None
) -> dict[str, Any]:
    """Build a live compliance report (not a certification attestation)."""
    ensure_compliance_framework_registry(db)
    frameworks = list_framework_registry(db)
    mappings = list_framework_mappings(db)
    by_framework: dict[str, int] = {}
    for m in mappings:
        by_framework[m["external_framework"]] = (
            by_framework.get(m["external_framework"], 0) + 1
        )

    effectiveness = _effectiveness_counts(db, ai_system_id=ai_system_id)

    review_q = db.query(GovernanceReview)
    exception_q = db.query(GovernanceException)
    if ai_system_id is not None:
        review_q = review_q.filter(GovernanceReview.ai_system_id == ai_system_id)
        exception_q = exception_q.filter(
            GovernanceException.ai_system_id == ai_system_id
        )

    open_reviews = review_q.filter(
        GovernanceReview.status.in_(
            [
                ReviewStatus.DRAFT.value,
                ReviewStatus.REQUESTED.value,
                ReviewStatus.IN_REVIEW.value,
            ]
        )
    ).count()

    open_exceptions = exception_q.filter(
        GovernanceException.status.in_(
            [
                ExceptionStatus.REQUESTED.value,
                ExceptionStatus.UNDER_REVIEW.value,
            ]
        )
    ).count()
    active_exceptions = exception_q.filter(
        GovernanceException.status == ExceptionStatus.APPROVED.value,
        GovernanceException.revoked_at.is_(None),
    ).count()

    report = {
        "report_type": "COMPLIANCE_REPORT",
        "generated_at": _utcnow().isoformat(),
        "ai_system_id": str(ai_system_id) if ai_system_id else None,
        "certification_claim": False,
        "notes": (
            "Illustrative Core compliance report for operator evidence. "
            "Does not certify regulatory compliance."
        ),
        "frameworks": frameworks,
        "mapping_counts_by_framework": by_framework,
        "mappings_total": len(mappings),
        "control_effectiveness": effectiveness,
        "reviews": {"open_or_undecided": open_reviews},
        "exceptions": {
            "awaiting_decision": open_exceptions,
            "active_approved": active_exceptions,
        },
    }
    report["report_digest"] = _digest(
        {k: v for k, v in report.items() if k != "report_digest"}
    )
    return report


def export_compliance_report(
    db: Session,
    *,
    ai_system_id: UUID | None = None,
    include_mappings: bool = True,
    generated_by: str = "system",
) -> dict[str, Any]:
    """Manual export payload suitable for download / evidence attachment."""
    report = build_compliance_report(db, ai_system_id=ai_system_id)
    export: dict[str, Any] = {
        "export_format": "rai.compliance_export.v1",
        "exported_at": _utcnow().isoformat(),
        "exported_by": generated_by,
        "certification_claim": False,
        "report": report,
    }
    if include_mappings:
        export["mappings"] = list_framework_mappings(db)
    export["export_digest"] = _digest(
        {k: v for k, v in export.items() if k != "export_digest"}
    )
    return export
