"""Record guardrail results on the trajectory. Never stores the matched text."""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from rai_gateway.guardrails.engine import Outcome
from rai_gateway.guardrails.templates import BLOCK, ENFORCE, MASK

logger = logging.getLogger(__name__)


def summarize(outcome: Outcome, *, enforced: bool = True) -> str:
    parts = []
    for finding in outcome.findings:
        if finding.mode != ENFORCE or not enforced:
            verb = "observed"
        else:
            verb = "masked" if finding.action == MASK else "blocked"
        parts.append(
            f"{finding.template_name}: {finding.label} x{finding.count} ({verb})"
        )
    return "; ".join(parts)


def record_outcomes(
    session: Session,
    receipt_id: UUID,
    outcomes: list[tuple[str, Outcome, bool]],
    *,
    trajectory_id: UUID | None = None,
) -> None:
    """``outcomes`` is ``[(direction, outcome, enforced)]``. Best effort.

    ``enforced`` is False for a streamed response, which was already delivered.
    """
    outcomes = [o for o in outcomes if o[1].findings]
    if not outcomes:
        return
    try:
        from rai_gateway.evidence.domain import (
            EvidenceEventType,
            EvidenceFindingType,
            EvidenceSourceType,
            FindingSeverity,
        )
        from rai_gateway.evidence.service import TrajectoryService
        from rai_gateway.models.runtime_enforcement import RuntimeEnforcementReceipt

        receipt = (
            session.query(RuntimeEnforcementReceipt)
            .filter(RuntimeEnforcementReceipt.id == receipt_id)
            .first()
        )
        evidence = TrajectoryService(session)
        trajectory = (
            evidence.trajectory_of(receipt_id, trajectory_id) if receipt else None
        )
        if trajectory is None:
            return
        for direction, outcome, enforced in outcomes:
            blocked = enforced and outcome.decision == BLOCK
            masked = enforced and outcome.decision == MASK
            summary = summarize(outcome, enforced=enforced)
            evidence.append_event(
                trajectory,
                event_type=EvidenceEventType.CONTENT_EVALUATION_RESULT.value,
                source_type=EvidenceSourceType.DERIVED.value,
                source_reference=f"receipt:{receipt_id}:guardrail:{direction.lower()}",
                payload={
                    "content_type": direction,
                    "decision": "BLOCKED"
                    if blocked
                    else "MASKED"
                    if masked
                    else "VIOLATION_OBSERVED",
                    "summary": f"{direction.title()} guardrails: {summary}",
                    "blocked": blocked,
                    "provider": "guardrails",
                    "rules": [_rule_row(f) for f in outcome.findings],
                },
                occurred_at=receipt.started_at,
                correlation_id=receipt.correlation_id,
                content_handling_mode="METADATA_ONLY",
            )
            if not blocked:
                continue
            names = ", ".join(outcome.blocking_names)
            explanation = f"{direction.title()} blocked by guardrail: {names}"
            evidence.append_event(
                trajectory,
                event_type=EvidenceEventType.ACTION_DENIED.value,
                source_type=EvidenceSourceType.RAI_AUTHORITATIVE.value,
                source_reference=(
                    f"receipt:{receipt_id}:guardrail_decision:{direction.lower()}"
                ),
                payload={
                    "enforcement_decision": "DENY",
                    "reason_code": "GUARDRAIL_DENIED",
                    "human_explanation": explanation,
                    "decided_by": "GUARDRAIL",
                    "content_type": direction,
                    "rule_ids": ", ".join(outcome.template_keys),
                },
                occurred_at=receipt.started_at,
                correlation_id=receipt.correlation_id,
                trace_id=receipt.trace_id,
            )
            evidence.ensure_finding(
                trajectory,
                finding_type=EvidenceFindingType.POLICY_DENIAL.value,
                severity=FindingSeverity.HIGH.value,
                title="Blocked by guardrail",
                description=explanation,
            )
        session.commit()
    except Exception:  # noqa: BLE001 - evidence must not break a finished call
        session.rollback()
        logger.exception("Recording guardrail evidence failed for %s", receipt_id)


def _rule_row(finding: Any) -> dict[str, Any]:
    return {
        "rule_id": f"{finding.template_key}:{finding.detector}",
        "title": f"{finding.template_name}: {finding.label}",
        "effect": finding.action if finding.mode == ENFORCE else "MONITOR",
        "violated": True,
        "severity": finding.severity,
        "reason": f"{finding.count} match(es) in {finding.surface}",
    }
