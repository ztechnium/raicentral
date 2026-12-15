"""Rule-based threshold/frequency anomalies over WP34 behavior channels (RAI-WP35)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from rai_gateway.evidence.domain import EvidenceEventType
from rai_gateway.models.evidence import EvidenceEvent, RuntimeTrajectory
from rai_gateway.risk_intelligence.behavior_monitoring import (
    CHANNEL_EVENT_TYPES,
    BehaviorChannel,
)
from rai_gateway.risk_intelligence.domain import (
    AnomalyType,
    RecommendationStatus,
    RecommendationType,
    RiskSeverity,
)
from rai_gateway.risk_intelligence.repository import RiskIntelligenceRepository

EVIDENCE_SCHEMA = "rai.behavior_anomaly.v1"


@dataclass(frozen=True)
class AnomalyRuleDef:
    rule_id: str
    title: str
    description: str
    channel: BehaviorChannel
    metric: str  # EVENT_COUNT | DENY_COUNT | DENY_RATE
    window_seconds: int
    threshold: float
    min_actions: int
    severity: str
    anomaly_type: str
    recommendation_type: str
    proposed_effect: str


# Deterministic Core detectors — explainable thresholds, no ML.
BEHAVIOR_ANOMALY_RULES: tuple[AnomalyRuleDef, ...] = (
    AnomalyRuleDef(
        rule_id="behavior.action.deny_frequency",
        title="Elevated action deny frequency",
        description="Count of ACTION_DENIED events in the window exceeds the threshold.",
        channel=BehaviorChannel.ACTION,
        metric="DENY_COUNT",
        window_seconds=600,
        threshold=10.0,
        min_actions=0,
        severity=RiskSeverity.HIGH.value,
        anomaly_type=AnomalyType.BEHAVIOR_DENY_FREQUENCY.value,
        recommendation_type=RecommendationType.MONITOR_RULE.value,
        proposed_effect="MARK_AND_MONITOR",
    ),
    AnomalyRuleDef(
        rule_id="behavior.action.event_frequency",
        title="Elevated action event frequency",
        description="Count of ACTION-channel observations exceeds the threshold.",
        channel=BehaviorChannel.ACTION,
        metric="EVENT_COUNT",
        window_seconds=600,
        threshold=40.0,
        min_actions=0,
        severity=RiskSeverity.MEDIUM.value,
        anomaly_type=AnomalyType.BEHAVIOR_ACTION_FREQUENCY.value,
        recommendation_type=RecommendationType.MONITOR_RULE.value,
        proposed_effect="MARK_AND_MONITOR",
    ),
    AnomalyRuleDef(
        rule_id="behavior.action.deny_rate",
        title="Elevated action deny rate",
        description="Deny rate (denies/actions) exceeds the threshold when enough actions exist.",
        channel=BehaviorChannel.ACTION,
        metric="DENY_RATE",
        window_seconds=3600,
        threshold=0.5,
        min_actions=8,
        severity=RiskSeverity.HIGH.value,
        anomaly_type=AnomalyType.BEHAVIOR_DENY_RATE.value,
        recommendation_type=RecommendationType.MONITOR_RULE.value,
        proposed_effect="REQUIRE_APPROVAL",
    ),
    AnomalyRuleDef(
        rule_id="behavior.input.event_frequency",
        title="Elevated input event frequency",
        description="Count of INPUT-channel observations exceeds the threshold.",
        channel=BehaviorChannel.INPUT,
        metric="EVENT_COUNT",
        window_seconds=300,
        threshold=30.0,
        min_actions=0,
        severity=RiskSeverity.MEDIUM.value,
        anomaly_type=AnomalyType.BEHAVIOR_INPUT_FREQUENCY.value,
        recommendation_type=RecommendationType.MONITOR_RULE.value,
        proposed_effect="MARK_AND_MONITOR",
    ),
    AnomalyRuleDef(
        rule_id="behavior.output.event_frequency",
        title="Elevated output event frequency",
        description="Count of OUTPUT-channel observations exceeds the threshold.",
        channel=BehaviorChannel.OUTPUT,
        metric="EVENT_COUNT",
        window_seconds=300,
        threshold=30.0,
        min_actions=0,
        severity=RiskSeverity.MEDIUM.value,
        anomaly_type=AnomalyType.BEHAVIOR_OUTPUT_FREQUENCY.value,
        recommendation_type=RecommendationType.MONITOR_RULE.value,
        proposed_effect="MARK_AND_MONITOR",
    ),
)

_RULES_BY_ID: dict[str, AnomalyRuleDef] = {r.rule_id: r for r in BEHAVIOR_ANOMALY_RULES}


def list_anomaly_rules() -> dict[str, Any]:
    """Catalog of deterministic threshold/frequency detectors."""
    items = []
    for rule in BEHAVIOR_ANOMALY_RULES:
        items.append(
            {
                "rule_id": rule.rule_id,
                "title": rule.title,
                "description": rule.description,
                "channel": rule.channel.value,
                "metric": rule.metric,
                "window_seconds": rule.window_seconds,
                "threshold": rule.threshold,
                "min_actions": rule.min_actions,
                "severity": rule.severity,
                "anomaly_type": rule.anomaly_type,
                "recommendation_type": rule.recommendation_type,
                "proposed_effect": rule.proposed_effect,
                "auto_policy_change": False,
            }
        )
    return {
        "schema": "rai.anomaly_rules.v1",
        "count": len(items),
        "items": items,
        "notes": [
            "Detectors are deterministic threshold/frequency rules (no ML).",
            "Recommendations are draft-only; accepting never enables a policy.",
        ],
    }


def get_anomaly_rule(rule_id: str) -> AnomalyRuleDef | None:
    return _RULES_BY_ID.get(rule_id)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _count_channel_events(
    db: Session,
    *,
    ai_system_id: UUID,
    channel: BehaviorChannel,
    since: datetime,
    until: datetime,
) -> tuple[int, int, list[str]]:
    """Return (event_count, deny_count, sample_event_ids)."""
    event_types = CHANNEL_EVENT_TYPES[channel]
    rows = (
        db.query(EvidenceEvent)
        .join(RuntimeTrajectory, EvidenceEvent.trajectory_id == RuntimeTrajectory.id)
        .filter(
            RuntimeTrajectory.ai_system_id == ai_system_id,
            EvidenceEvent.event_type.in_(sorted(event_types)),
            EvidenceEvent.occurred_at >= since,
            EvidenceEvent.occurred_at <= until,
        )
        .order_by(EvidenceEvent.occurred_at.desc())
        .limit(2000)
        .all()
    )
    deny_count = sum(
        1 for e in rows if e.event_type == EvidenceEventType.ACTION_DENIED.value
    )
    sample_ids = [str(e.id) for e in rows[:20]]
    return len(rows), deny_count, sample_ids


def _observed_for_metric(
    metric: str,
    *,
    event_count: int,
    deny_count: int,
    min_actions: int,
) -> float | None:
    if metric == "EVENT_COUNT":
        return float(event_count)
    if metric == "DENY_COUNT":
        return float(deny_count)
    if metric == "DENY_RATE":
        if event_count < min_actions:
            return None  # insufficient sample — do not fire
        if event_count == 0:
            return None
        return float(deny_count) / float(event_count)
    raise ValueError(f"Unknown anomaly metric: {metric}")


def _build_explanation(
    rule: AnomalyRuleDef,
    *,
    observed: float,
    event_count: int,
    deny_count: int,
    sample_event_ids: list[str],
    since: datetime,
    until: datetime,
) -> dict[str, Any]:
    return {
        "schema": EVIDENCE_SCHEMA,
        "rule_id": rule.rule_id,
        "channel": rule.channel.value,
        "metric": rule.metric,
        "observed_value": observed,
        "threshold": rule.threshold,
        "window_seconds": rule.window_seconds,
        "min_actions": rule.min_actions,
        "event_count": event_count,
        "deny_count": deny_count,
        "since": since.isoformat(),
        "until": until.isoformat(),
        "sample_event_ids": sample_event_ids,
        "detector": "deterministic_threshold",
        "auto_policy_change": False,
        "drivers": [
            f"{rule.metric}={observed}",
            f"threshold={rule.threshold}",
            f"channel={rule.channel.value}",
        ],
    }


class BehaviorAnomalyService:
    """Evaluate WP34 behavior streams against rule-based thresholds."""

    def __init__(self, db: Session) -> None:
        self._db = db
        self._repo = RiskIntelligenceRepository(db)

    def evaluate(
        self,
        *,
        ai_system_id: UUID,
        rule_ids: list[str] | None = None,
        emit_recommendations: bool = True,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        rules = list(BEHAVIOR_ANOMALY_RULES)
        if rule_ids:
            unknown = [rid for rid in rule_ids if rid not in _RULES_BY_ID]
            if unknown:
                raise ValueError(f"Unknown anomaly rule id(s): {', '.join(unknown)}")
            rules = [_RULES_BY_ID[rid] for rid in rule_ids]

        until = _utcnow()
        findings_out: list[dict[str, Any]] = []
        recommendations_out: list[dict[str, Any]] = []
        evaluations: list[dict[str, Any]] = []

        for rule in rules:
            since = until - timedelta(seconds=rule.window_seconds)
            event_count, deny_count, sample_ids = _count_channel_events(
                self._db,
                ai_system_id=ai_system_id,
                channel=rule.channel,
                since=since,
                until=until,
            )
            observed = _observed_for_metric(
                rule.metric,
                event_count=event_count,
                deny_count=deny_count,
                min_actions=rule.min_actions,
            )
            triggered = observed is not None and observed >= rule.threshold
            explanation = _build_explanation(
                rule,
                observed=observed if observed is not None else 0.0,
                event_count=event_count,
                deny_count=deny_count,
                sample_event_ids=sample_ids,
                since=since,
                until=until,
            )
            evaluations.append(
                {
                    "rule_id": rule.rule_id,
                    "triggered": triggered,
                    "observed_value": observed,
                    "threshold": rule.threshold,
                    "insufficient_sample": observed is None
                    and rule.metric == "DENY_RATE",
                    "explanation": explanation,
                }
            )
            if not triggered or dry_run:
                continue

            finding = self._materialize_finding(
                ai_system_id=ai_system_id,
                rule=rule,
                observed=float(observed),
                explanation=explanation,
            )
            if finding is None:
                # Open finding already exists for this rule — still expose it
                existing = self._open_finding_for_rule(ai_system_id, rule)
                if existing:
                    findings_out.append(self._serialize_finding(existing, explanation))
                continue

            findings_out.append(self._serialize_finding(finding, explanation))

            if emit_recommendations:
                rec = self._ensure_recommendation(
                    ai_system_id=ai_system_id,
                    rule=rule,
                    finding_id=finding.id,
                    explanation=explanation,
                )
                if rec is not None:
                    recommendations_out.append(self._serialize_recommendation(rec))

        return {
            "schema": "rai.anomaly_evaluate.v1",
            "ai_system_id": str(ai_system_id),
            "dry_run": dry_run,
            "evaluations": evaluations,
            "findings": findings_out,
            "recommendations": recommendations_out,
            "triggered_count": sum(1 for e in evaluations if e["triggered"]),
            "auto_policy_change": False,
        }

    def _open_finding_for_rule(
        self, ai_system_id: UUID, rule: AnomalyRuleDef
    ) -> Any | None:
        existing = self._repo.list_findings(
            ai_system_id=ai_system_id,
            finding_type=rule.anomaly_type,
            status="OPEN",
            limit=20,
        )
        for f in existing:
            expl = f.explanation if isinstance(f.explanation, dict) else {}
            if expl.get("rule_id") == rule.rule_id:
                return f
        return None

    def _materialize_finding(
        self,
        *,
        ai_system_id: UUID,
        rule: AnomalyRuleDef,
        observed: float,
        explanation: dict[str, Any],
    ) -> Any | None:
        if self._open_finding_for_rule(ai_system_id, rule) is not None:
            return None
        return self._repo.create_finding(
            trajectory_id=None,
            ai_system_id=ai_system_id,
            agent_id=None,
            agent_version_id=None,
            runtime_identity_id=None,
            finding_type=rule.anomaly_type,
            title=rule.title,
            description=(
                f"{rule.title}: observed {observed} "
                f"(threshold {rule.threshold}) over {rule.window_seconds}s "
                f"on channel {rule.channel.value}."
            ),
            severity=rule.severity,
            confidence=1.0,
            sensitivity="HIGH" if rule.severity in ("HIGH", "CRITICAL") else "NORMAL",
            category="behavior_anomaly",
            dimensions={
                "severity": rule.severity,
                "confidence": 1.0,
                "frequency": observed,
                "channel": rule.channel.value,
                "metric": rule.metric,
            },
            signal_ids=[],
            evidence_refs=[{"type": "behavior_anomaly_explanation", **explanation}],
            status="OPEN",
            explanation=explanation,
        )

    def _ensure_recommendation(
        self,
        *,
        ai_system_id: UUID,
        rule: AnomalyRuleDef,
        finding_id: UUID,
        explanation: dict[str, Any],
    ) -> Any | None:
        pattern_key = f"behavior-anomaly:{rule.rule_id}:{ai_system_id}"
        existing = self._repo.find_recommendation_by_pattern(
            ai_system_id=ai_system_id, pattern_key=pattern_key
        )
        if existing:
            return existing

        if rule.recommendation_type == RecommendationType.MONITOR_RULE.value:
            proposed = {
                "type": "MONITOR_RULE",
                "title": f"Monitor: {rule.title}",
                "effect": rule.proposed_effect,
                "scope": "AI_SYSTEM",
                "signal_type": rule.anomaly_type,
                "window_seconds": rule.window_seconds,
                "aggregation": "COUNT",
                "threshold": rule.threshold,
                "enabled": False,
                "auto_activate": False,
            }
        else:
            proposed = {
                "type": "TOOL_RULE",
                "title": f"Require approval after {rule.title}",
                "effect": rule.proposed_effect,
                "tool_id": None,
                "tool_name": None,
                "conditions": [
                    {
                        "kind": "behavior_anomaly",
                        "rule_id": rule.rule_id,
                        "channel": rule.channel.value,
                    }
                ],
                "enabled": False,
                "auto_activate": False,
            }

        return self._repo.create_recommendation(
            ai_system_id=ai_system_id,
            recommendation_type=rule.recommendation_type,
            title=f"Draft after anomaly: {rule.title}",
            rationale=(
                f"Rule `{rule.rule_id}` triggered with observed "
                f"{explanation.get('observed_value')} "
                f"(threshold {rule.threshold}) on channel {rule.channel.value}. "
                "This recommendation is draft-only and will not enable a policy "
                "until a human accepts and separately activates it."
            ),
            evidence_refs=[{"finding_id": str(finding_id), "explanation": explanation}],
            proposed_rule=proposed,
            confidence=0.85,
            pattern_key=pattern_key,
            status=RecommendationStatus.NEW.value,
        )

    @staticmethod
    def _serialize_finding(finding: Any, explanation: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": str(finding.id),
            "ai_system_id": str(finding.ai_system_id),
            "finding_type": finding.finding_type,
            "title": finding.title,
            "description": finding.description,
            "severity": finding.severity,
            "status": finding.status,
            "category": finding.category,
            "explanation": finding.explanation or explanation,
            "created_at": finding.created_at.isoformat()
            if finding.created_at
            else None,
        }

    @staticmethod
    def _serialize_recommendation(rec: Any) -> dict[str, Any]:
        proposed = rec.proposed_rule if isinstance(rec.proposed_rule, dict) else {}
        return {
            "id": str(rec.id),
            "ai_system_id": str(rec.ai_system_id),
            "recommendation_type": rec.recommendation_type,
            "title": rec.title,
            "rationale": rec.rationale,
            "status": rec.status,
            "proposed_rule": proposed,
            "auto_policy_change": False,
            "would_enable_on_accept": False,
            "created_at": rec.created_at.isoformat() if rec.created_at else None,
        }
