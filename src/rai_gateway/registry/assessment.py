"""Risk assessment methodology, approval validation and current-record resolver.

Pure functions (no DB access) so the registry service, deployment gates and
readiness checks share one definition of "current approved assessment".

Derived states (CURRENT / EXPIRED / STALE / LEGACY_UNVERIFIED) are computed,
never persisted: the persisted lifecycle stays DRAFT/SUBMITTED/APPROVED/SUPERSEDED.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from typing import Any

METHODOLOGY_REVISION = "assessment-tier-v1"
DEFAULT_REVIEW_INTERVAL_DAYS = 90

# Proposed default (DEC-04); inclusive bounds. Separate from the dynamic
# runtime risk score thresholds.
TIER_BANDS: tuple[tuple[str, int, int], ...] = (
    ("LOW", 0, 24),
    ("MEDIUM", 25, 49),
    ("HIGH", 50, 74),
    ("CRITICAL", 75, 100),
)


class AssessmentValidity(StrEnum):
    CURRENT = "CURRENT"
    NOT_APPROVED = "NOT_APPROVED"
    SUPERSEDED = "SUPERSEDED"
    EXPIRED = "EXPIRED"
    STALE = "STALE"  # configuration fingerprint no longer matches
    LEGACY_UNVERIFIED = "LEGACY_UNVERIFIED"  # approved, no recorded provenance/expiry
    WRONG_SCOPE = "WRONG_SCOPE"


class AssessmentApprovalError(ValueError):
    """Approval preconditions not met; message is safe to show to the caller."""


def tier_for_score(score: int) -> str:
    for tier, low, high in TIER_BANDS:
        if low <= score <= high:
            return tier
    raise ValueError(f"score {score} outside 0-100")


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def parse_review_date(value: Any) -> datetime | None:
    if value is None or isinstance(value, datetime):
        return _aware(value)
    return _aware(datetime.fromisoformat(str(value).replace("Z", "+00:00")))


def default_review_date(now: datetime) -> datetime:
    return now + timedelta(days=DEFAULT_REVIEW_INTERVAL_DAYS)


def validate_for_approval(
    assessment: Any,
    *,
    approver: str,
    reason: str | None,
    now: datetime,
    enforce_separation_of_duties: bool = False,
) -> datetime:
    """Validate a SUBMITTED assessment for approval; return its valid-until date."""
    if not approver:
        raise AssessmentApprovalError("An authenticated approver is required")
    if assessment.status != "SUBMITTED":
        raise AssessmentApprovalError("Only a SUBMITTED assessment can be approved")
    if not (assessment.rationale or "").strip():
        raise AssessmentApprovalError("Rationale is required for approval")
    if assessment.overall_score is None or not assessment.risk_tier:
        raise AssessmentApprovalError("overall_score and risk_tier are required")
    expected = tier_for_score(assessment.overall_score)
    if assessment.risk_tier.upper() != expected:
        raise AssessmentApprovalError(
            f"risk_tier {assessment.risk_tier} inconsistent with score "
            f"{assessment.overall_score} (methodology {METHODOLOGY_REVISION} "
            f"expects {expected})"
        )
    if enforce_separation_of_duties and assessment.assessed_by == approver:
        raise AssessmentApprovalError("Self-approval is not permitted")
    valid_until = parse_review_date(assessment.next_review_at)
    if valid_until is None:
        valid_until = default_review_date(now)
    if valid_until <= now:
        raise AssessmentApprovalError("next_review_at must be in the future")
    return valid_until


def derive_validity(
    assessment: Any,
    *,
    now: datetime,
    ai_system_id: Any,
    agent_version_id: Any,
    current_fingerprint: str | None = None,
) -> AssessmentValidity:
    """Derived validity of one record for an exact (system, version) scope."""
    if assessment.ai_system_id != ai_system_id or (
        assessment.agent_version_id != agent_version_id
    ):
        return AssessmentValidity.WRONG_SCOPE
    if assessment.status == "SUPERSEDED":
        return AssessmentValidity.SUPERSEDED
    if assessment.status != "APPROVED":
        return AssessmentValidity.NOT_APPROVED
    expires = _aware(assessment.next_review_at)
    if assessment.approved_at is None or expires is None:
        return AssessmentValidity.LEGACY_UNVERIFIED
    if expires <= now:
        return AssessmentValidity.EXPIRED
    bound = getattr(assessment, "configuration_fingerprint", None)
    if bound and current_fingerprint and bound != current_fingerprint:
        return AssessmentValidity.STALE
    return AssessmentValidity.CURRENT


@dataclass(frozen=True)
class CurrentAssessment:
    assessment: Any | None
    validity: AssessmentValidity | None
    reason: str


def resolve_current(
    candidates: list[Any],
    *,
    now: datetime,
    ai_system_id: Any,
    agent_version_id: Any,
    current_fingerprint: str | None = None,
) -> CurrentAssessment:
    """Pick the current assessment: latest approved, valid record for the scope.

    Drafts/submitted never replace it; a system-only record never satisfies a
    version requirement (and vice versa).
    """
    scoped = [
        a
        for a in candidates
        if a.ai_system_id == ai_system_id and a.agent_version_id == agent_version_id
    ]
    if not scoped:
        return CurrentAssessment(None, None, "No risk assessment for exact scope")
    approved = sorted(
        (a for a in scoped if a.status == "APPROVED"),
        key=lambda a: (a.assessment_version or 0, _aware(a.approved_at) or now),
        reverse=True,
    )
    for a in approved:
        v = derive_validity(
            a,
            now=now,
            ai_system_id=ai_system_id,
            agent_version_id=agent_version_id,
            current_fingerprint=current_fingerprint,
        )
        if v is AssessmentValidity.CURRENT:
            return CurrentAssessment(a, v, "Current approved assessment")
    if approved:
        v = derive_validity(
            approved[0],
            now=now,
            ai_system_id=ai_system_id,
            agent_version_id=agent_version_id,
            current_fingerprint=current_fingerprint,
        )
        return CurrentAssessment(
            None, v, f"Latest approved assessment is {v.value.lower()}"
        )
    return CurrentAssessment(
        None, AssessmentValidity.NOT_APPROVED, "No approved risk assessment"
    )
