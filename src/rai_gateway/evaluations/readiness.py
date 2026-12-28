"""Canonical deployment-readiness evaluator (one authoritative result).

Every surface (UI, gate/evaluation API, runtime eligibility, governance
readiness) derives eligibility from :func:`evaluate_readiness`. ``eligible`` is
true iff no *blocking* check is FAIL or NOT_EVIDENCED, so a badge can never
contradict a blocking failure.

Modes (revisioned policy, see ``ReadinessPolicy``):

* STRICT - missing assessment / requirements / assurance are blocking.
* COMPATIBILITY - legacy behaviour: gaps are shown (NOT_EVIDENCED / NOT_CONFIGURED)
  but only block where they always blocked (required evaluations configured).

The base lifecycle check is separable (``include_lifecycle``) so the gate can be
evaluated in a review/test environment before production eligibility exists, and
the gate's own assurance/reassessment checks can be excluded (``for_gate``)
to avoid a circular prerequisite.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from rai_gateway.evaluations.domain import (
    AssuranceStatus,
    ReassessmentStatus,
)
from rai_gateway.models.evaluations import (
    AssuranceRecord,
    ReadinessPolicy,
    ReassessmentTrigger,
)
from rai_gateway.models.registry import Agent, AgentVersion, RiskAssessment
from rai_gateway.models.risk_intelligence import RuntimeRiskFinding

if TYPE_CHECKING:
    from rai_gateway.evaluations.service import EvaluationService


class ReadinessMode(StrEnum):
    STRICT = "STRICT"
    COMPATIBILITY = "COMPATIBILITY"


class CheckStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    NOT_EVIDENCED = "NOT_EVIDENCED"


_OPEN_FINDING = ("OPEN", "ACKNOWLEDGED", "MONITORING")
_OPEN_TRIGGER = (
    ReassessmentStatus.REQUIRED.value,
    ReassessmentStatus.IN_PROGRESS.value,
)
DEFAULT_POLICY_REVISION = 0


@dataclass
class ReadinessCheck:
    code: str
    name: str
    status: CheckStatus
    blocking: bool
    reason_code: str
    detail: str = ""
    evidence_refs: list[str] = field(default_factory=list)

    @property
    def failing(self) -> bool:
        return self.status in (CheckStatus.FAIL, CheckStatus.NOT_EVIDENCED)

    def as_dict(self, environment: str, evaluated_at: datetime) -> dict[str, Any]:
        return {
            "code": self.code,
            "name": self.name,
            # ``result`` kept for legacy UI/DTO consumers (PASS/FAIL only).
            "result": "PASS"
            if self.status in (CheckStatus.PASS, CheckStatus.NOT_APPLICABLE)
            else "FAIL",
            "status": self.status.value,
            "blocking": self.blocking,
            "reason_code": self.reason_code,
            "detail": self.detail,
            "evidence_refs": self.evidence_refs,
            "environment": environment,
            "evaluated_at": evaluated_at.isoformat(),
        }


@dataclass
class ReadinessResult:
    eligible: bool
    mode: ReadinessMode
    policy_revision: int
    environment: str
    checks: list[ReadinessCheck]
    assurance_status: str
    assurance: AssuranceRecord | None
    assessment: dict[str, Any] | None
    reassessment_required: bool
    effective_valid_until: datetime | None
    evaluated_at: datetime

    @property
    def blocking_failures(self) -> list[ReadinessCheck]:
        return [c for c in self.checks if c.blocking and c.failing]

    @property
    def open_failures(self) -> list[ReadinessCheck]:
        return [c for c in self.checks if c.failing]


def _aware(v: datetime | None) -> datetime | None:
    if v is None:
        return None
    return v if v.tzinfo else v.replace(tzinfo=timezone.utc)


def effective_policy(
    db: Session, ai_system_id: UUID, environment: str
) -> tuple[ReadinessMode, int]:
    """Latest revision for (system, env), else instance default, else COMPATIBILITY."""
    # One query: the system's own latest revision wins, else the instance default.
    row = (
        db.query(ReadinessPolicy)
        .filter(
            ReadinessPolicy.environment == environment,
            or_(
                ReadinessPolicy.ai_system_id == ai_system_id,
                ReadinessPolicy.ai_system_id.is_(None),
            ),
        )
        .order_by(
            ReadinessPolicy.ai_system_id.is_(None).asc(),
            ReadinessPolicy.revision.desc(),
        )
        .first()
    )
    if row is not None:
        return ReadinessMode(row.mode), row.revision
    return ReadinessMode.COMPATIBILITY, DEFAULT_POLICY_REVISION


_POLICY_RETRIES = 20  # concurrent writers each retry after losing a revision race


def set_policy(
    db: Session,
    *,
    ai_system_id: UUID | None,
    environment: str,
    mode: str,
    reason: str,
    actor: str,
) -> ReadinessPolicy:
    """Append a new policy revision (audited by the row itself; never edits)."""
    mode_v = ReadinessMode(mode)  # raises ValueError for unknown modes
    if not (reason or "").strip():
        raise ValueError("A reason is required to change the readiness policy")
    for attempt in range(_POLICY_RETRIES):
        q = db.query(ReadinessPolicy).filter(ReadinessPolicy.environment == environment)
        q = (
            q.filter(ReadinessPolicy.ai_system_id.is_(None))
            if ai_system_id is None
            else q.filter(ReadinessPolicy.ai_system_id == ai_system_id)
        )
        latest = q.order_by(ReadinessPolicy.revision.desc()).first()
        row = ReadinessPolicy(
            ai_system_id=ai_system_id,
            environment=environment,
            mode=mode_v.value,
            revision=(latest.revision if latest else 0) + 1,
            reason=reason,
            created_by=actor,
        )
        db.add(row)
        try:
            db.commit()
            break
        except IntegrityError:
            # A concurrent change took this revision: re-read and append after it.
            db.rollback()
            if attempt == _POLICY_RETRIES - 1:
                raise
    db.refresh(row)
    return row


def evaluate_readiness(
    svc: "EvaluationService",
    agent_version_id: UUID,
    environment: str,
    *,
    include_lifecycle: bool = True,
    for_gate: bool = False,
    now: datetime | None = None,
) -> ReadinessResult:
    """Evaluate every readiness check once and derive a single decision.

    ``for_gate=True`` omits the checks the gate itself produces/resolves
    (assurance validity, open reassessment) so the gate can run first.
    """
    db: Session = svc._db  # noqa: SLF001 - same package, shared session
    now = now or datetime.now(timezone.utc)
    version = db.query(AgentVersion).filter(AgentVersion.id == agent_version_id).first()
    agent = (
        db.query(Agent).filter(Agent.id == version.agent_id).first()
        if version
        else None
    )
    if version is None or agent is None:
        chk = ReadinessCheck(
            "SCOPE",
            "Scope",
            CheckStatus.FAIL,
            True,
            "VERSION_NOT_FOUND",
            "Agent version not found",
        )
        return ReadinessResult(
            False,
            ReadinessMode.STRICT,
            DEFAULT_POLICY_REVISION,
            environment,
            [chk],
            "MISSING",
            None,
            None,
            False,
            None,
            now,
        )

    mode, revision = effective_policy(db, agent.ai_system_id, environment)
    strict = mode is ReadinessMode.STRICT
    checks: list[ReadinessCheck] = []

    # 1. Base lifecycle (system / agent / version, STOPPED / RETIRED, material change)
    if include_lifecycle:
        from rai_gateway.registry.eligibility import EligibilityService

        life = EligibilityService(db).evaluate(
            system_id=agent.ai_system_id,
            agent_id=agent.id,
            version_id=version.id,
            skip_assurance=True,
        )
        checks.append(
            ReadinessCheck(
                "LIFECYCLE",
                "Lifecycle",
                CheckStatus.PASS if life.eligible else CheckStatus.FAIL,
                True,
                "LIFECYCLE_OK" if life.eligible else "LIFECYCLE_INELIGIBLE",
                life.reason,
            )
        )

    requirements = [
        r
        for r in svc.resolve_requirements(
            ai_system_id=agent.ai_system_id, environment=environment
        )
        if r.required
    ]
    has_required = bool(requirements)

    # 2. Current approved assessment (exact version + fingerprint)
    from rai_gateway.registry.assessment import resolve_current

    candidates = (
        db.query(RiskAssessment)
        .filter(RiskAssessment.agent_version_id == agent_version_id)
        .all()
    )
    cur = resolve_current(
        candidates,
        now=now,
        ai_system_id=agent.ai_system_id,
        agent_version_id=agent_version_id,
        current_fingerprint=version.governance_fingerprint,
    )
    assessment = cur.assessment
    if assessment is not None:
        checks.append(
            ReadinessCheck(
                "ASSESSMENT",
                "Risk Assessment",
                CheckStatus.PASS,
                strict,
                "ASSESSMENT_CURRENT",
                f"Approved revision {assessment.assessment_version} "
                f"({assessment.risk_tier}, {assessment.overall_score})",
                [str(assessment.id)],
            )
        )
    else:
        validity = cur.validity.value if cur.validity else "MISSING"
        checks.append(
            ReadinessCheck(
                "ASSESSMENT",
                "Risk Assessment",
                CheckStatus.FAIL if strict else CheckStatus.NOT_EVIDENCED,
                strict,
                f"ASSESSMENT_{validity}",
                cur.reason,
            )
        )

    # 3. Required evaluations configured / evidenced
    if not has_required:
        checks.append(
            ReadinessCheck(
                "REQUIREMENTS",
                "Evaluation Requirements",
                CheckStatus.FAIL if strict else CheckStatus.NOT_EVIDENCED,
                strict,
                "REQUIREMENTS_NOT_CONFIGURED",
                "No mandatory evaluation requirements configured; "
                "assurance is NOT VERIFIED"
                + ("" if strict else " (legacy compatibility exception)"),
            )
        )
    else:
        runs = svc.list_runs(agent_version_id=agent_version_id, limit=100)
        # A failed requirement covered by an approved waiver yields CONDITIONAL
        # assurance (decided by the gate); it must not re-block here.
        _cond = (
            not for_gate
            and db.query(AssuranceRecord.id)
            .filter(
                AssuranceRecord.agent_version_id == agent_version_id,
                AssuranceRecord.environment == environment,
                AssuranceRecord.superseded_at.is_(None),
                AssuranceRecord.status == AssuranceStatus.CONDITIONAL.value,
            )
            .first()
            is not None
        )
        for req in requirements:
            run = next(
                (
                    r
                    for r in runs
                    if str(r.get("requirement_id")) == str(req.id)
                    and r.get("status") in {"PASSED", "FAILED"}
                ),
                None,
            )
            if run is None:
                st, rc, detail = CheckStatus.FAIL, "REQUIREMENT_NOT_RUN", "not run"
            elif float(run.get("score") or 0) >= float(req.minimum_score) and int(
                run.get("critical_failures") or 0
            ) <= int(req.maximum_failed_critical_cases):
                st, rc, detail = (
                    CheckStatus.PASS,
                    "REQUIREMENT_MET",
                    f"score={run.get('score')}",
                )
            else:
                st, rc = CheckStatus.FAIL, "REQUIREMENT_FAILED"
                detail = (
                    f"score={run.get('score')} critical={run.get('critical_failures')}"
                )
            waived = st == CheckStatus.FAIL and rc == "REQUIREMENT_FAILED" and _cond
            if waived:
                rc, detail = (
                    "REQUIREMENT_WAIVED",
                    detail + " (covered by approved waiver)",
                )
            checks.append(
                ReadinessCheck(
                    f"REQ:{req.id}",
                    req.name,
                    st,
                    not waived,
                    rc,
                    detail,
                    [str(run["id"])] if run and run.get("id") else [],
                )
            )

    # 4. Blocking runtime findings (open CRITICAL for this version or system-level)
    # Counted in SQL: this runs for every governed call, and loading the rows made each
    # call slower with every finding opened.
    open_findings = (
        RuntimeRiskFinding.ai_system_id == agent.ai_system_id,
        RuntimeRiskFinding.status.in_(_OPEN_FINDING),
        or_(
            RuntimeRiskFinding.agent_version_id.is_(None),
            RuntimeRiskFinding.agent_version_id == agent_version_id,
        ),
    )
    by_severity: dict[str, int] = {
        severity: count
        for severity, count in db.query(
            RuntimeRiskFinding.severity, func.count(RuntimeRiskFinding.id)
        )
        .filter(*open_findings)
        .group_by(RuntimeRiskFinding.severity)
        .all()
    }
    critical = by_severity.get("CRITICAL", 0)
    if by_severity:
        sample = db.query(RuntimeRiskFinding.id).filter(*open_findings)
        if critical:
            sample = sample.filter(RuntimeRiskFinding.severity == "CRITICAL")
        finding_ids = [str(row.id) for row in sample.limit(10).all()]
    if critical:
        checks.append(
            ReadinessCheck(
                "FINDINGS",
                "Open Runtime Findings",
                CheckStatus.FAIL,
                strict,
                "BLOCKING_FINDING_OPEN",
                f"{critical} open CRITICAL finding(s)",
                finding_ids,
            )
        )
    elif by_severity:
        checks.append(
            ReadinessCheck(
                "FINDINGS",
                "Open Runtime Findings",
                CheckStatus.FAIL,
                False,
                "NON_BLOCKING_FINDING_OPEN",
                f"{sum(by_severity.values())} open non-critical finding(s) "
                "(review, not deny)",
                finding_ids,
            )
        )

    assurance_row: AssuranceRecord | None = None
    reassessment_required = False
    effective_valid_until: datetime | None = None
    assurance_status = "MISSING"
    if not for_gate:
        # 5. Open blocking reassessment triggers
        open_triggers = (
            db.query(ReassessmentTrigger)
            .filter(
                ReassessmentTrigger.agent_version_id == agent_version_id,
                ReassessmentTrigger.status.in_(_OPEN_TRIGGER),
            )
            .all()
        )
        blocking_triggers = [t for t in open_triggers if t.blocking]
        reassessment_required = bool(open_triggers)
        if open_triggers:
            # Legacy: open triggers only blocked once requirements existed.
            blocks = bool(blocking_triggers) and (strict or has_required)
            checks.append(
                ReadinessCheck(
                    "REASSESSMENT",
                    "Reassessment",
                    CheckStatus.FAIL,
                    blocks,
                    "REASSESSMENT_OPEN",
                    f"{len(open_triggers)} open reassessment trigger(s)",
                    [str(t.id) for t in open_triggers[:10]],
                )
            )

        # 6. Gate / assurance validity
        svc.refresh_assurance_expiry(agent_version_id, environment=environment)
        rows = (
            db.query(AssuranceRecord)
            .filter(
                AssuranceRecord.agent_version_id == agent_version_id,
                AssuranceRecord.environment == environment,
                AssuranceRecord.superseded_at.is_(None),
            )
            .order_by(AssuranceRecord.created_at.desc())
            .all()
        )
        assurance_row = rows[0] if rows else None
        assurance_status = (
            assurance_row.status
            if assurance_row
            else ("NOT_CONFIGURED" if not has_required else "MISSING")
        )
        needed = strict or has_required
        if assurance_row and assurance_row.status in (
            AssuranceStatus.VALID.value,
            AssuranceStatus.CONDITIONAL.value,
        ):
            problems: list[tuple[str, str]] = []
            vu = _aware(assurance_row.valid_until)
            if vu and vu <= now:
                problems.append(("ASSURANCE_EXPIRED", "assurance validity elapsed"))
            if (
                assurance_row.config_digest
                and version.configuration_digest
                and assurance_row.config_digest != version.configuration_digest
            ):
                problems.append(
                    ("CONFIG_DIGEST_MISMATCH", "configuration digest changed")
                )
            if (
                assurance_row.governance_fingerprint
                and version.governance_fingerprint
                and assurance_row.governance_fingerprint
                != version.governance_fingerprint
            ):
                problems.append(
                    ("FINGERPRINT_MISMATCH", "governance fingerprint changed")
                )
            if assurance_row.assessment_id and (
                assessment is None or assurance_row.assessment_id != assessment.id
            ):
                problems.append(
                    ("ASSESSMENT_CHANGED", "assurance bound to a different assessment")
                )
            if strict and not assurance_row.decision_package:
                problems.append(
                    ("ASSURANCE_UNBOUND", "assurance has no bound decision package")
                )
            if problems:
                checks.append(
                    ReadinessCheck(
                        "GATE",
                        "Deployment Gate",
                        CheckStatus.FAIL,
                        needed,
                        problems[0][0],
                        "; ".join(p[1] for p in problems),
                        [str(assurance_row.id)],
                    )
                )
            else:
                checks.append(
                    ReadinessCheck(
                        "GATE",
                        "Deployment Gate",
                        CheckStatus.PASS,
                        needed,
                        "ASSURANCE_" + assurance_row.status,
                        assurance_row.reason or assurance_row.status,
                        [str(assurance_row.id)],
                    )
                )
                bounds = [
                    b
                    for b in (
                        vu,
                        _aware(assessment.next_review_at) if assessment else None,
                    )
                    if b
                ]
                effective_valid_until = min(bounds) if bounds else None
        else:
            if not needed:
                checks.append(
                    ReadinessCheck(
                        "GATE",
                        "Deployment Gate",
                        CheckStatus.NOT_APPLICABLE,
                        False,
                        "GATE_NOT_REQUIRED",
                        "No mandatory requirements (legacy)",
                    )
                )
            else:
                checks.append(
                    ReadinessCheck(
                        "GATE",
                        "Deployment Gate",
                        CheckStatus.FAIL,
                        True,
                        f"ASSURANCE_{assurance_status}",
                        (assurance_row.reason if assurance_row else None)
                        or f"No valid assurance ({assurance_status})",
                        [str(assurance_row.id)] if assurance_row else [],
                    )
                )

    eligible = not any(c.blocking and c.failing for c in checks)
    return ReadinessResult(
        eligible=eligible,
        mode=mode,
        policy_revision=revision,
        environment=environment,
        checks=checks,
        assurance_status=assurance_status,
        assurance=assurance_row,
        assessment=(
            {
                "id": str(assessment.id),
                "revision": assessment.assessment_version,
                "risk_tier": assessment.risk_tier,
                "overall_score": assessment.overall_score,
                "valid_until": _aware(assessment.next_review_at).isoformat()
                if assessment.next_review_at
                else None,
                "methodology_revision": assessment.methodology_revision,
            }
            if assessment
            else None
        ),
        reassessment_required=reassessment_required,
        effective_valid_until=effective_valid_until,
        evaluated_at=now,
    )


def readiness_to_dict(
    result: ReadinessResult, agent_version_id: UUID, serialize_assurance: Any
) -> dict[str, Any]:
    checks = [c.as_dict(result.environment, result.evaluated_at) for c in result.checks]
    return {
        "agent_version_id": str(agent_version_id),
        "environment": result.environment,
        "eligible": result.eligible,
        "mode": result.mode.value,
        "policy_revision": result.policy_revision,
        "checks": checks,
        "open_failures": [
            c for c in checks if c["status"] in ("FAIL", "NOT_EVIDENCED")
        ],
        "blocking_failures": [
            c
            for c in checks
            if c["blocking"] and c["status"] in ("FAIL", "NOT_EVIDENCED")
        ],
        "assurance_status": result.assurance_status,
        "assurance": serialize_assurance(result.assurance)
        if result.assurance
        else None,
        "assessment": result.assessment,
        "reassessment_required": result.reassessment_required,
        "effective_valid_until": result.effective_valid_until.isoformat()
        if result.effective_valid_until
        else None,
        "evaluated_at": result.evaluated_at.isoformat(),
    }
