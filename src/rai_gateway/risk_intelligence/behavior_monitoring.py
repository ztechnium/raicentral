"""Runtime behavior monitoring: inputs/outputs/actions + risk trends (RAI-WP34)."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from typing import Any
from uuid import UUID

from sqlalchemy import func, literal_column
from sqlalchemy.orm import Session

from rai_gateway.evidence.domain import EvidenceEventType
from rai_gateway.models.evidence import (
    EvidenceEvent,
    EvidenceFinding,
    RuntimeTrajectory,
)
from rai_gateway.models.risk_intelligence import RiskSignal, RuntimeRiskFinding
from rai_gateway.risk_intelligence.domain import (
    MONITOR_WINDOW_PRESETS,
    resolve_window_seconds,
)


class BehaviorChannel(StrEnum):
    INPUT = "INPUT"
    OUTPUT = "OUTPUT"
    ACTION = "ACTION"


# Evidence event types monitored under each behavior channel.
CHANNEL_EVENT_TYPES: dict[BehaviorChannel, frozenset[str]] = {
    BehaviorChannel.INPUT: frozenset(
        {
            EvidenceEventType.PROMPT_OBSERVED.value,
            EvidenceEventType.MODEL_REQUEST_OBSERVED.value,
            EvidenceEventType.CONTENT_EVALUATION_REQUESTED.value,
            EvidenceEventType.DATA_SOURCE_ACCESSED.value,
        }
    ),
    BehaviorChannel.OUTPUT: frozenset(
        {
            EvidenceEventType.MODEL_RESPONSE_OBSERVED.value,
            EvidenceEventType.AGENT_OUTPUT_OBSERVED.value,
            EvidenceEventType.TOOL_RESULT_OBSERVED.value,
            EvidenceEventType.CONTENT_EVALUATION_RESULT.value,
        }
    ),
    BehaviorChannel.ACTION: frozenset(
        {
            EvidenceEventType.TOOL_ATTEMPTED.value,
            EvidenceEventType.TOOL_EXECUTION_STARTED.value,
            EvidenceEventType.TOOL_EXECUTION_SUCCEEDED.value,
            EvidenceEventType.TOOL_EXECUTION_FAILED.value,
            EvidenceEventType.ACTION_ALLOWED.value,
            EvidenceEventType.ACTION_DENIED.value,
            EvidenceEventType.APPROVAL_REQUESTED.value,
            EvidenceEventType.APPROVAL_DECIDED.value,
            EvidenceEventType.APPROVAL_CONSUMED.value,
            EvidenceEventType.DATA_ACCESS_DENIED.value,
            EvidenceEventType.INTERVENTION_DECIDED.value,
            EvidenceEventType.RUNTIME_IDENTITY_SUSPENDED.value,
        }
    ),
}

_EVENT_TO_CHANNEL: dict[str, BehaviorChannel] = {
    event: channel
    for channel, events in CHANNEL_EVENT_TYPES.items()
    for event in events
}


def classify_event_type(event_type: str | None) -> BehaviorChannel | None:
    """Map an evidence event type to a behavior channel, or None if unmonitored."""
    if not event_type:
        return None
    return _EVENT_TO_CHANNEL.get(str(event_type).upper())


def list_behavior_channels() -> dict[str, Any]:
    """Catalog of monitored channels and their evidence event types."""
    items = []
    for channel in BehaviorChannel:
        items.append(
            {
                "channel": channel.value,
                "label": channel.value.title(),
                "event_types": sorted(CHANNEL_EVENT_TYPES[channel]),
                "description": {
                    BehaviorChannel.INPUT: "Prompts, model requests, and data intake",
                    BehaviorChannel.OUTPUT: "Model/agent outputs and tool results",
                    BehaviorChannel.ACTION: "Tool attempts, allow/deny, approvals",
                }[channel],
            }
        )
    return {
        "schema": "rai.behavior_channels.v1",
        "items": items,
        "count": len(items),
        "window_presets": MONITOR_WINDOW_PRESETS,
    }


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _bucket_start(ts: datetime, bucket_seconds: int) -> datetime:
    epoch = int(ts.timestamp())
    aligned = epoch - (epoch % bucket_seconds)
    return datetime.fromtimestamp(aligned, tz=timezone.utc)


def _bucket_epoch(column: Any, bucket_seconds: int) -> Any:
    """SQL form of :func:`_bucket_start`, as epoch seconds."""
    seconds = int(bucket_seconds)
    return func.floor(func.extract("epoch", column) / seconds) * seconds


def list_behavior_observations(
    db: Session,
    *,
    ai_system_id: UUID | None = None,
    channel: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    """List recent monitored input/output/action observations from evidence events."""
    channel_filter: BehaviorChannel | None = None
    if channel is not None:
        try:
            channel_filter = BehaviorChannel(str(channel).upper())
        except ValueError as exc:
            raise ValueError(f"Unknown behavior channel: {channel}") from exc

    since = since or (_utcnow() - timedelta(hours=24))
    until = until or _utcnow()
    if until < since:
        raise ValueError("until must be >= since")

    monitored_types = set()
    for ch, types in CHANNEL_EVENT_TYPES.items():
        if channel_filter is None or ch == channel_filter:
            monitored_types |= set(types)

    q = (
        db.query(EvidenceEvent, RuntimeTrajectory)
        .join(RuntimeTrajectory, EvidenceEvent.trajectory_id == RuntimeTrajectory.id)
        .filter(
            EvidenceEvent.event_type.in_(sorted(monitored_types)),
            EvidenceEvent.occurred_at >= since,
            EvidenceEvent.occurred_at <= until,
        )
    )
    if ai_system_id is not None:
        q = q.filter(RuntimeTrajectory.ai_system_id == ai_system_id)

    rows = (
        q.order_by(EvidenceEvent.occurred_at.desc())
        .offset(max(0, offset))
        .limit(max(1, min(limit, 500)))
        .all()
    )

    # Findings linked by trajectory (lightweight join for operators)
    traj_ids = {t.id for _, t in rows}
    findings_by_traj: dict[UUID, list[dict[str, Any]]] = defaultdict(list)
    if traj_ids:
        for finding in (
            db.query(EvidenceFinding)
            .filter(EvidenceFinding.trajectory_id.in_(traj_ids))
            .limit(500)
            .all()
        ):
            findings_by_traj[finding.trajectory_id].append(
                {
                    "id": str(finding.id),
                    "finding_type": finding.finding_type,
                    "severity": finding.severity,
                    "status": finding.status,
                }
            )

    items = []
    for event, traj in rows:
        ch = classify_event_type(event.event_type)
        if ch is None:
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        items.append(
            {
                "id": str(event.id),
                "channel": ch.value,
                "event_type": event.event_type,
                "occurred_at": event.occurred_at.isoformat()
                if event.occurred_at
                else None,
                "trajectory_id": str(traj.id),
                "ai_system_id": str(traj.ai_system_id) if traj.ai_system_id else None,
                "agent_id": str(traj.agent_id) if traj.agent_id else None,
                "agent_version_id": str(traj.agent_version_id)
                if traj.agent_version_id
                else None,
                "decision": payload.get("decision") or payload.get("effect"),
                "tool_name": payload.get("tool_name") or payload.get("tool"),
                "source_type": event.source_type,
                "findings": findings_by_traj.get(traj.id, [])[:5],
            }
        )

    return {
        "schema": "rai.behavior_observations.v1",
        "since": since.isoformat(),
        "until": until.isoformat(),
        "channel": channel_filter.value if channel_filter else None,
        "count": len(items),
        "items": items,
    }


def compute_risk_trends(
    db: Session,
    *,
    ai_system_id: UUID | None = None,
    window: str | int = "24h",
    bucket: str | int = "1h",
) -> dict[str, Any]:
    """Bucketed risk trends: observations by channel, findings, and signals."""
    window_seconds = resolve_window_seconds(window, default=86400)
    bucket_seconds = resolve_window_seconds(bucket, default=3600)
    if bucket_seconds <= 0 or window_seconds <= 0:
        raise ValueError("window and bucket must be positive")
    if bucket_seconds > window_seconds:
        raise ValueError("bucket must be <= window")

    until = _utcnow()
    since = until - timedelta(seconds=window_seconds)

    # Pre-create empty buckets for a continuous series
    buckets: dict[datetime, dict[str, Any]] = {}
    cursor = _bucket_start(since, bucket_seconds)
    end = _bucket_start(until, bucket_seconds)
    while cursor <= end:
        buckets[cursor] = {
            "bucket_start": cursor.isoformat(),
            "inputs": 0,
            "outputs": 0,
            "actions": 0,
            "findings": 0,
            "findings_high_critical": 0,
            "signals": 0,
            "denies": 0,
        }
        cursor += timedelta(seconds=bucket_seconds)

    # Observations by channel
    monitored = set().union(*CHANNEL_EVENT_TYPES.values())
    # Counted per bucket in SQL: loading the events of a week made this the slowest read
    # of the console on a busy gateway.
    event_bucket = _bucket_epoch(EvidenceEvent.occurred_at, bucket_seconds)
    q_events = (
        db.query(event_bucket, EvidenceEvent.event_type, func.count(EvidenceEvent.id))
        .join(RuntimeTrajectory, EvidenceEvent.trajectory_id == RuntimeTrajectory.id)
        .filter(
            EvidenceEvent.event_type.in_(sorted(monitored)),
            EvidenceEvent.occurred_at >= since,
            EvidenceEvent.occurred_at <= until,
        )
        .group_by(literal_column("1"), EvidenceEvent.event_type)
    )
    if ai_system_id is not None:
        q_events = q_events.filter(RuntimeTrajectory.ai_system_id == ai_system_id)

    for epoch, event_type, count in q_events.all():
        key = datetime.fromtimestamp(int(epoch), tz=timezone.utc)
        if key not in buckets:
            continue
        ch = classify_event_type(event_type)
        if ch == BehaviorChannel.INPUT:
            buckets[key]["inputs"] += count
        elif ch == BehaviorChannel.OUTPUT:
            buckets[key]["outputs"] += count
        elif ch == BehaviorChannel.ACTION:
            buckets[key]["actions"] += count
        if event_type == EvidenceEventType.ACTION_DENIED.value:
            buckets[key]["denies"] += count

    # Runtime findings
    q_findings = (
        db.query(
            _bucket_epoch(RuntimeRiskFinding.created_at, bucket_seconds),
            RuntimeRiskFinding.severity,
            func.count(RuntimeRiskFinding.id),
        )
        .filter(
            RuntimeRiskFinding.created_at >= since,
            RuntimeRiskFinding.created_at <= until,
        )
        .group_by(literal_column("1"), RuntimeRiskFinding.severity)
    )
    if ai_system_id is not None:
        q_findings = q_findings.filter(RuntimeRiskFinding.ai_system_id == ai_system_id)
    for epoch, severity, count in q_findings.all():
        key = datetime.fromtimestamp(int(epoch), tz=timezone.utc)
        if key not in buckets:
            continue
        buckets[key]["findings"] += count
        if (severity or "").upper() in {"HIGH", "CRITICAL"}:
            buckets[key]["findings_high_critical"] += count

    # Signals
    q_signals = (
        db.query(
            _bucket_epoch(RiskSignal.occurred_at, bucket_seconds),
            func.count(RiskSignal.id),
        )
        .filter(RiskSignal.occurred_at >= since, RiskSignal.occurred_at <= until)
        .group_by(literal_column("1"))
    )
    if ai_system_id is not None:
        q_signals = q_signals.filter(RiskSignal.ai_system_id == ai_system_id)
    for epoch, count in q_signals.all():
        key = datetime.fromtimestamp(int(epoch), tz=timezone.utc)
        if key in buckets:
            buckets[key]["signals"] += count

    series = [buckets[k] for k in sorted(buckets)]
    totals = {
        "inputs": sum(b["inputs"] for b in series),
        "outputs": sum(b["outputs"] for b in series),
        "actions": sum(b["actions"] for b in series),
        "findings": sum(b["findings"] for b in series),
        "findings_high_critical": sum(b["findings_high_critical"] for b in series),
        "signals": sum(b["signals"] for b in series),
        "denies": sum(b["denies"] for b in series),
    }
    return {
        "schema": "rai.risk_trends.v1",
        "since": since.isoformat(),
        "until": until.isoformat(),
        "window_seconds": window_seconds,
        "bucket_seconds": bucket_seconds,
        "totals": totals,
        "series": series,
    }
