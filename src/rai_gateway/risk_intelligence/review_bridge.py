"""Risk Intelligence -> human reassessment bridge (WP4).

Consumes ``RiskReviewOutbox`` rows (written in the same transaction as the persisted
signal / finding / executed intervention) and opens, escalates or ignores
*reassessment triggers*. It never writes an approved ``RiskAssessment`` or
``AgentVersion.risk_tier``, never approves/restores/clears findings or
interventions, and never relaxes runtime enforcement. The only mutation beyond
triggers is, under an explicit STRICT readiness policy and a genuinely blocking
condition (open CRITICAL finding / executed emergency stop), invalidating the
affected version's current assurance.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import func
from sqlalchemy.orm import Session

from rai_gateway.evaluations.domain import (
    AssuranceStatus,
    ReassessmentStatus,
    ReassessmentTriggerType,
)
from rai_gateway.models.evaluations import AssuranceRecord, ReassessmentTrigger
from rai_gateway.models.registry import Agent, AgentVersion
from rai_gateway.models.risk_intelligence import (
    InterventionDecision,
    RiskReviewOutbox,
    RiskSignal,
    RuntimeRiskFinding,
)
from rai_gateway.risk_intelligence.domain import SEVERITY_RANK
from rai_gateway.risk_intelligence.windowed_score import recent_version_score

logger = logging.getLogger(__name__)

RULES_REVISION = 1
SOURCE_PREFIX = "RISK_"
_OPEN = (ReassessmentStatus.REQUIRED.value, ReassessmentStatus.IN_PROGRESS.value)
_INACTIVE_VERSION_STATES = frozenset({"RETIRED", "ARCHIVED", "REJECTED"})
_LEVEL_RANK = {"NONE": 0, "LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}


@dataclass(frozen=True)
class ReviewRules:
    """Versioned default rules (RULES_REVISION). Override per call for tests/shadow."""

    level_crossing: tuple[str, ...] = ("HIGH", "CRITICAL")
    finding_min_severity: str = "HIGH"
    repeat_min_severity: str = "MEDIUM"
    repeat_threshold: int = 5
    repeat_window_days: int = 7
    intervention_effects: frozenset[str] = frozenset(
        {"SUSPEND_RUNTIME_IDENTITY", "SUSPEND_AGENT_VERSION", "EMERGENCY_STOP"}
    )
    max_attempts: int = 5


def _aware(v: datetime | None) -> datetime | None:
    if v is None:
        return None
    return v if v.tzinfo else v.replace(tzinfo=timezone.utc)


def enqueue(
    db: Session,
    *,
    event_type: str,
    source_id: UUID,
    ai_system_id: UUID,
    agent_version_id: UUID | None,
) -> None:
    """Idempotent enqueue inside the caller's transaction (no commit)."""
    exists = (
        db.query(RiskReviewOutbox.id)
        .filter(
            RiskReviewOutbox.event_type == event_type,
            RiskReviewOutbox.source_id == source_id,
        )
        .first()
    )
    if exists:
        return
    db.add(
        RiskReviewOutbox(
            event_type=event_type,
            source_id=source_id,
            ai_system_id=ai_system_id,
            agent_version_id=agent_version_id,
        )
    )
    db.flush()


class RiskReviewBridge:
    def __init__(
        self,
        db: Session,
        *,
        rules: ReviewRules | None = None,
        now: datetime | None = None,
    ) -> None:
        self._db = db
        self._explicit_rules = rules
        self._rules = rules or ReviewRules()
        self._rules_revision = 0  # 0 = built-in defaults / explicitly injected
        self._now = now

    def _utcnow(self) -> datetime:
        return self._now or datetime.now(timezone.utc)

    # ------------------------------------------------------------------ driver
    def process_pending(self, *, limit: int = 100) -> dict[str, int]:
        """Process PENDING/retryable rows. Safe to call repeatedly (idempotent)."""
        rows = (
            self._db.query(RiskReviewOutbox)
            .filter(
                RiskReviewOutbox.status == "PENDING",
                RiskReviewOutbox.attempts < self._rules.max_attempts,
            )
            .order_by(RiskReviewOutbox.created_at.asc())
            .limit(limit)
            .all()
        )
        done = failed = 0
        for row in rows:
            try:
                with self._db.begin_nested():
                    self._select_rules(row.ai_system_id)
                    outcome, detail = self._handle(row)
                row.status = "DONE"
                row.outcome = outcome
                row.detail = detail
                row.last_error = None
                row.processed_at = self._utcnow()
                done += 1
            except Exception as exc:  # noqa: BLE001 - keep draining, retry later
                logger.exception("risk review bridge failed for %s", row.id)
                row.attempts = int(row.attempts or 0) + 1
                row.last_error = str(exc)[:2000]
                failed += 1
        self._db.flush()
        # Rows past max_attempts stay PENDING (never dropped) but are surfaced so
        # operators can see and replay them.
        stalled = (
            self._db.query(RiskReviewOutbox)
            .filter(
                RiskReviewOutbox.status == "PENDING",
                RiskReviewOutbox.attempts >= self._rules.max_attempts,
            )
            .count()
        )
        return {"processed": done, "failed": failed, "stalled": stalled}

    def _select_rules(self, ai_system_id: UUID | None) -> None:
        """Per-system configured rules unless rules were injected explicitly."""
        if self._explicit_rules is not None:
            return
        from rai_gateway.risk_intelligence.review_rules import effective_rules

        self._rules, self._rules_revision = effective_rules(self._db, ai_system_id)

    # ---------------------------------------------------------------- handlers
    def _handle(self, row: RiskReviewOutbox) -> tuple[str, dict[str, Any]]:
        if row.event_type == "SIGNAL":
            return self._on_signal(row)
        if row.event_type == "FINDING":
            return self._on_finding(row)
        if row.event_type == "INTERVENTION_EXECUTED":
            return self._on_intervention(row)
        return "IGNORED_UNKNOWN_EVENT", {}

    def _version(
        self, ai_system_id: UUID, version_id: UUID | None
    ) -> AgentVersion | None:
        """Validate identity/ownership: the version must belong to the system."""
        if version_id is None:
            return None
        v = self._db.query(AgentVersion).filter(AgentVersion.id == version_id).first()
        if v is None:
            return None
        agent = self._db.query(Agent).filter(Agent.id == v.agent_id).first()
        if agent is None or agent.ai_system_id != ai_system_id:
            return None
        return v

    def _on_signal(self, row: RiskReviewOutbox) -> tuple[str, dict[str, Any]]:
        sig = self._db.query(RiskSignal).filter(RiskSignal.id == row.source_id).first()
        if sig is None:
            return "SOURCE_MISSING", {}
        version = self._version(sig.ai_system_id, sig.agent_version_id)
        if version is None:
            return "UNATTRIBUTED_SYSTEM_SCOPE", {"ai_system_id": str(sig.ai_system_id)}
        opened: list[str] = []
        from rai_gateway.models.risk_intelligence import RiskState

        state = (
            self._db.query(RiskState.id, RiskState.current_level)
            .filter(
                RiskState.scope_type == "AGENT_VERSION",
                RiskState.scope_id == str(version.id),
            )
            .first()
        )
        if state and state.current_level in self._rules.level_crossing:
            t = self._open_or_escalate(
                version,
                rule="LEVEL",
                severity=state.current_level,
                blocking=False,
                evidence=[f"signal:{sig.id}", f"risk_state:{state.id}"],
                reason=f"Observed risk level {state.current_level} for agent version",
                source_time=_aware(sig.occurred_at),
                episodic=True,
                level_rank=_LEVEL_RANK[state.current_level],
            )
            if t:
                opened.append(str(t.id))
        # repeated material-risk events inside the configured window
        window_start = self._utcnow() - timedelta(days=self._rules.repeat_window_days)
        min_rank = SEVERITY_RANK[self._rules.repeat_min_severity]
        qualifying = [sev for sev, rank in SEVERITY_RANK.items() if rank >= min_rank]
        count = int(
            self._db.query(func.count(RiskSignal.id))
            .filter(
                RiskSignal.agent_version_id == version.id,
                RiskSignal.occurred_at >= window_start,
                RiskSignal.severity.in_(qualifying),
            )
            .scalar()
            or 0
        )
        if count >= self._rules.repeat_threshold:
            t = self._open_or_escalate(
                version,
                rule="REPEAT",
                severity=self._rules.repeat_min_severity,
                blocking=False,
                evidence=[f"signal:{sig.id}"],
                reason=(
                    f"{count} signals >= {self._rules.repeat_min_severity} in "
                    f"{self._rules.repeat_window_days}d"
                ),
                source_time=_aware(sig.occurred_at),
                episodic=True,
                level_rank=1,
            )
            if t:
                opened.append(str(t.id))
        return ("TRIGGERED" if opened else "NO_ACTION"), {"trigger_ids": opened}

    def _on_finding(self, row: RiskReviewOutbox) -> tuple[str, dict[str, Any]]:
        f = (
            self._db.query(RuntimeRiskFinding)
            .filter(RuntimeRiskFinding.id == row.source_id)
            .first()
        )
        if f is None:
            return "SOURCE_MISSING", {}
        if (
            SEVERITY_RANK.get(f.severity, 0)
            < SEVERITY_RANK[self._rules.finding_min_severity]
        ):
            return "BELOW_THRESHOLD", {}
        version = self._version(f.ai_system_id, f.agent_version_id)
        if version is None:
            # Never fabricate version attribution; humans resolve impacted versions.
            return "UNATTRIBUTED_SYSTEM_SCOPE", {"ai_system_id": str(f.ai_system_id)}
        blocking = f.severity == "CRITICAL" and f.status in (
            "OPEN",
            "ACKNOWLEDGED",
            "MONITORING",
        )
        t = self._open_or_escalate(
            version,
            rule=f"FINDING:{f.id}",
            severity=f.severity,
            blocking=blocking and self._strict(version),
            evidence=[f"finding:{f.id}"],
            reason=f"{f.severity} runtime risk finding: {f.title}",
            source_time=_aware(f.created_at) or self._utcnow(),
            episodic=False,
            level_rank=SEVERITY_RANK.get(f.severity, 0),
        )
        return "TRIGGERED", {"trigger_ids": [str(t.id)] if t else []}

    def _on_intervention(self, row: RiskReviewOutbox) -> tuple[str, dict[str, Any]]:
        iv = (
            self._db.query(InterventionDecision)
            .filter(InterventionDecision.id == row.source_id)
            .first()
        )
        if iv is None:
            return "SOURCE_MISSING", {}
        if iv.status != "EXECUTED" or iv.effect not in self._rules.intervention_effects:
            return "NOT_APPLICABLE", {}
        versions = self._intervention_versions(iv)
        if not versions:
            return "UNATTRIBUTED_SYSTEM_SCOPE", {"ai_system_id": str(iv.ai_system_id)}
        trigger_ids: list[str] = []
        for version in versions:
            t = self._open_or_escalate(
                version,
                rule=f"INTERVENTION:{iv.id}",
                severity="CRITICAL",
                blocking=iv.effect == "EMERGENCY_STOP" and self._strict(version),
                evidence=[f"intervention:{iv.id}"],
                reason=f"Executed intervention {iv.effect} ({iv.scope_type})",
                source_time=_aware(iv.executed_at) or self._utcnow(),
                episodic=False,
                level_rank=4,
            )
            if t:
                trigger_ids.append(str(t.id))
        return "TRIGGERED", {
            "trigger_ids": trigger_ids,
            "versions": [str(v.id) for v in versions],
            "fan_out": len(versions) > 1 or iv.scope_type in ("AI_SYSTEM", "AGENT"),
        }

    def _intervention_versions(self, iv: InterventionDecision) -> list[AgentVersion]:
        """Versions an intervention applies to, validated against the system.

        AGENT_VERSION / RUNTIME_IDENTITY resolve to one version. A system-wide
        (AI_SYSTEM) or agent-wide (AGENT) stop applies to every non-retired version
        beneath it, so a system-wide emergency stop is never left unattributed.
        """
        if iv.scope_type in ("AI_SYSTEM", "AGENT"):
            try:
                q = (
                    self._db.query(AgentVersion)
                    .join(Agent, Agent.id == AgentVersion.agent_id)
                    .filter(Agent.ai_system_id == iv.ai_system_id)
                )
                if iv.scope_type == "AI_SYSTEM":
                    if str(iv.scope_id) != str(iv.ai_system_id):
                        return []  # scope names a different system: refuse to guess
                else:
                    q = q.filter(Agent.id == UUID(str(iv.scope_id)))
                return [
                    v
                    for v in q.all()
                    if v.lifecycle_status not in _INACTIVE_VERSION_STATES
                ]
            except ValueError:
                return []
        version = self._version(iv.ai_system_id, self._intervention_version_id(iv))
        return [version] if version else []

    def _intervention_version_id(self, iv: InterventionDecision) -> UUID | None:
        try:
            if iv.scope_type == "AGENT_VERSION":
                return UUID(str(iv.scope_id))
            if iv.scope_type == "RUNTIME_IDENTITY":
                from rai_gateway.models.identity import (
                    AgentRuntimeIdentity as RuntimeIdentity,
                )

                ident = (
                    self._db.query(RuntimeIdentity)
                    .filter(RuntimeIdentity.id == UUID(str(iv.scope_id)))
                    .first()
                )
                return ident.agent_version_id if ident else None
        except (ValueError, ImportError):
            return None
        return None

    # --------------------------------------------------------------- triggers
    def _strict(self, version: AgentVersion) -> bool:
        from rai_gateway.evaluations.readiness import ReadinessMode, effective_policy

        agent = self._db.query(Agent).filter(Agent.id == version.agent_id).first()
        mode, _ = effective_policy(self._db, agent.ai_system_id, "PRODUCTION")
        return mode is ReadinessMode.STRICT

    def _open_or_escalate(
        self,
        version: AgentVersion,
        *,
        rule: str,
        severity: str,
        blocking: bool,
        evidence: list[str],
        reason: str,
        source_time: datetime | None,
        episodic: bool,
        level_rank: int,
    ) -> ReassessmentTrigger | None:
        agent = self._db.query(Agent).filter(Agent.id == version.agent_id).first()
        prefix = f"RISK:{rule}:{version.id}"
        open_t = (
            self._db.query(ReassessmentTrigger)
            .filter(
                ReassessmentTrigger.agent_version_id == version.id,
                ReassessmentTrigger.dedupe_key.like(f"{prefix}%"),
                ReassessmentTrigger.status.in_(_OPEN),
            )
            .first()
        )
        if open_t is not None:  # same episode: escalate/link evidence, no duplicate
            refs = list(open_t.evidence_refs or [])
            for e in evidence:
                if e not in refs:
                    refs.append(e)
            open_t.evidence_refs = refs[-50:]
            if SEVERITY_RANK.get(severity, 0) > SEVERITY_RANK.get(
                open_t.severity or "", -1
            ):
                open_t.severity = severity
            if blocking and not open_t.blocking:
                open_t.blocking = True
            if blocking:
                self._invalidate_assurance(version, reason)
            return open_t

        episode = 1
        if episodic:
            closed = (
                self._db.query(ReassessmentTrigger)
                .filter(
                    ReassessmentTrigger.agent_version_id == version.id,
                    ReassessmentTrigger.dedupe_key.like(f"{prefix}%"),
                    ReassessmentTrigger.status.notin_(_OPEN),
                )
                .all()
            )
            episode = len(closed) + 1
            last_close = max(
                (_aware(t.completed_at) for t in closed if t.completed_at), default=None
            )
            # Cumulative state never decays: a new episode needs *new* evidence
            # after the previous review closed.
            if last_close and source_time and source_time <= last_close:
                return None
        trig = ReassessmentTrigger(
            ai_system_id=agent.ai_system_id,
            agent_version_id=version.id,
            trigger_type=(
                ReassessmentTriggerType.BLOCKING_RISK.value
                if blocking
                else ReassessmentTriggerType.RISK_REVIEW.value
            ),
            status=ReassessmentStatus.REQUIRED.value,
            reason=reason,
            source_ref=evidence[0] if evidence else None,
            source_type=f"{SOURCE_PREFIX}{rule.split(':')[0]}",
            dedupe_key=f"{prefix}:{episode}",
            severity=severity,
            evidence_refs=list(evidence),
            policy_revision=self._rules_revision,
            source_time=source_time,
            blocking=blocking,
            created_by="risk-bridge",
        )
        self._db.add(trig)
        self._db.flush()
        if blocking:
            self._invalidate_assurance(version, reason)
        return trig

    def _invalidate_assurance(self, version: AgentVersion, reason: str) -> int:
        """STRICT + blocking only: invalidate this version's current assurance."""
        now = self._utcnow()
        rows = (
            self._db.query(AssuranceRecord)
            .filter(
                AssuranceRecord.agent_version_id == version.id,
                AssuranceRecord.status.in_(
                    [AssuranceStatus.VALID.value, AssuranceStatus.CONDITIONAL.value]
                ),
                AssuranceRecord.superseded_at.is_(None),
            )
            .all()
        )
        for r in rows:
            r.status = AssuranceStatus.INVALIDATED.value
            r.superseded_at = now
            r.reason = f"Blocking runtime risk: {reason}"
        return len(rows)


def finding_still_blocking(db: Session, evidence_refs: list[str] | None) -> bool:
    """True while any linked finding is open or any linked stop is still executed."""
    for ref in evidence_refs or []:
        kind, _, ident = str(ref).partition(":")
        try:
            uid = UUID(ident)
        except ValueError:
            continue
        if kind == "finding":
            f = (
                db.query(RuntimeRiskFinding)
                .filter(RuntimeRiskFinding.id == uid)
                .first()
            )
            if f is not None and f.status in ("OPEN", "ACKNOWLEDGED", "MONITORING"):
                return True
        if kind == "intervention":
            iv = (
                db.query(InterventionDecision)
                .filter(InterventionDecision.id == uid)
                .first()
            )
            if iv is not None and iv.status == "EXECUTED":
                return True
    return False


def version_risk_summary(
    db: Session,
    *,
    ai_system_id: UUID,
    agent_version_id: UUID,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Baseline (approved assessment) beside observed risk; never combined."""
    from rai_gateway.models.registry import RiskAssessment
    from rai_gateway.models.risk_intelligence import RiskState
    from rai_gateway.registry.assessment import resolve_current
    from rai_gateway.risk_intelligence.review_rules import effective_rules

    when = now or datetime.now(timezone.utc)
    cur = resolve_current(
        db.query(RiskAssessment)
        .filter(RiskAssessment.agent_version_id == agent_version_id)
        .all(),
        now=when,
        ai_system_id=ai_system_id,
        agent_version_id=agent_version_id,
    )
    a = cur.assessment
    state = (
        db.query(RiskState)
        .filter(
            RiskState.scope_type == "AGENT_VERSION",
            RiskState.scope_id == str(agent_version_id),
        )
        .first()
    )
    triggers = (
        db.query(ReassessmentTrigger)
        .filter(
            ReassessmentTrigger.agent_version_id == agent_version_id,
            ReassessmentTrigger.status.in_(_OPEN),
        )
        .all()
    )
    findings = (
        db.query(RuntimeRiskFinding)
        .filter(
            RuntimeRiskFinding.ai_system_id == ai_system_id,
            RuntimeRiskFinding.status.in_(["OPEN", "ACKNOWLEDGED", "MONITORING"]),
        )
        .all()
    )
    findings = [
        f
        for f in findings
        if f.agent_version_id is None or f.agent_version_id == agent_version_id
    ]
    baseline_tier = a.risk_tier if a else None
    observed_level = state.current_level if state else None
    discrepancy = bool(
        baseline_tier
        and observed_level
        and _LEVEL_RANK.get(observed_level, 0) > _LEVEL_RANK.get(baseline_tier, 0)
    )
    return {
        "agent_version_id": str(agent_version_id),
        "assessment_baseline": {
            "validity": cur.validity.value if cur.validity else "MISSING",
            "id": str(a.id) if a else None,
            "risk_tier": baseline_tier,
            "overall_score": a.overall_score if a else None,
            "methodology_revision": a.methodology_revision if a else None,
            "valid_until": a.next_review_at.isoformat()
            if a and a.next_review_at
            else None,
        },
        "observed_cumulative": {
            "score_type": "OBSERVED_CUMULATIVE",
            "score": state.cumulative_score if state else None,
            "level": observed_level,
            "signal_count": state.signal_count if state else 0,
            "score_cap": 100,
        },
        "observed_recent": recent_version_score(
            db, ai_system_id=ai_system_id, agent_version_id=agent_version_id, now=when
        ),
        # categorical only - the two scores use incompatible methods
        "baseline_vs_observed": "OBSERVED_ABOVE_BASELINE"
        if discrepancy
        else "NO_DISCREPANCY",
        "open_findings": [
            {
                "id": str(f.id),
                "severity": f.severity,
                "title": f.title,
                "status": f.status,
            }
            for f in findings[:20]
        ],
        "open_reassessment_triggers": [
            {
                "id": str(t.id),
                "trigger_type": t.trigger_type,
                "status": t.status,
                "severity": t.severity,
                "blocking": t.blocking,
                "reason": t.reason,
                "evidence_refs": t.evidence_refs or [],
            }
            for t in triggers
        ],
        "rules_revision": RULES_REVISION,
        "rules_override_revision": effective_rules(db, ai_system_id)[1],
    }
