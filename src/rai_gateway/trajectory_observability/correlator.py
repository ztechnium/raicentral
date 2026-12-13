"""Resolve trajectories from session / OTEL / correlation keys (RAI-WP28)."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import or_
from sqlalchemy.orm import Session

from rai_gateway.core.errors import ErrorCode, RaiException
from rai_gateway.models.evidence import EvidenceEvent, RuntimeTrajectory
from rai_gateway.models.runtime_enforcement import RuntimeEnforcementReceipt
from rai_gateway.trajectory_observability.domain import (
    CorrelationMatch,
    CorrelationQuery,
    ObservabilityResolveKey,
)


class SessionTraceCorrelator:
    def __init__(self, db: Session) -> None:
        self._db = db

    def resolve(
        self, query: CorrelationQuery, *, limit: int = 50
    ) -> list[CorrelationMatch]:
        keys = query.non_empty_keys()
        if not keys:
            raise RaiException(
                error_code=ErrorCode.INVALID_REQUEST,
                message="At least one correlation key is required",
                details={
                    "allowed_keys": [k.value for k in ObservabilityResolveKey],
                },
            )

        matches: dict[UUID, CorrelationMatch] = {}

        if ObservabilityResolveKey.TRAJECTORY_ID.value in keys:
            tid = UUID(keys[ObservabilityResolveKey.TRAJECTORY_ID.value])
            row = (
                self._db.query(RuntimeTrajectory)
                .filter(RuntimeTrajectory.id == tid)
                .first()
            )
            if row:
                self._merge(matches, row, matched_by=["trajectory_id"])

        if ObservabilityResolveKey.SESSION_KEY.value in keys:
            sk = keys[ObservabilityResolveKey.SESSION_KEY.value]
            for row in (
                self._db.query(RuntimeTrajectory)
                .filter(RuntimeTrajectory.session_key == sk)
                .limit(limit)
                .all()
            ):
                self._merge(matches, row, matched_by=["session_key"])

        if ObservabilityResolveKey.CLIENT_SESSION_ID.value in keys:
            cs = keys[ObservabilityResolveKey.CLIENT_SESSION_ID.value]
            for row in (
                self._db.query(RuntimeTrajectory)
                .filter(RuntimeTrajectory.client_session_id == cs)
                .limit(limit)
                .all()
            ):
                self._merge(matches, row, matched_by=["client_session_id"])

        if ObservabilityResolveKey.CORRELATION_ID.value in keys:
            cid = keys[ObservabilityResolveKey.CORRELATION_ID.value]
            for row in (
                self._db.query(RuntimeTrajectory)
                .filter(RuntimeTrajectory.correlation_id == cid)
                .limit(limit)
                .all()
            ):
                self._merge(matches, row, matched_by=["correlation_id"])
            # Also via evidence events / receipts if trajectory.correlation_id unset
            event_tids = (
                self._db.query(EvidenceEvent.trajectory_id)
                .filter(EvidenceEvent.correlation_id == cid)
                .distinct()
                .limit(limit)
                .all()
            )
            for (tid,) in event_tids:
                row = (
                    self._db.query(RuntimeTrajectory)
                    .filter(RuntimeTrajectory.id == tid)
                    .first()
                )
                if row:
                    self._merge(matches, row, matched_by=["correlation_id"])

        if ObservabilityResolveKey.OTEL_TRACE_ID.value in keys:
            tid = keys[ObservabilityResolveKey.OTEL_TRACE_ID.value]
            event_rows = (
                self._db.query(EvidenceEvent.trajectory_id)
                .filter(EvidenceEvent.trace_id == tid)
                .distinct()
                .limit(limit)
                .all()
            )
            for (trajectory_id,) in event_rows:
                row = (
                    self._db.query(RuntimeTrajectory)
                    .filter(RuntimeTrajectory.id == trajectory_id)
                    .first()
                )
                if row:
                    self._merge(
                        matches,
                        row,
                        matched_by=["otel_trace_id"],
                        otel_trace_ids=[tid],
                    )
            receipt_rows = (
                self._db.query(RuntimeEnforcementReceipt)
                .filter(RuntimeEnforcementReceipt.trace_id == tid)
                .limit(limit)
                .all()
            )
            for receipt in receipt_rows:
                # Prefer trajectories that share correlation with the receipt.
                traj_q = self._db.query(RuntimeTrajectory)
                if receipt.correlation_id:
                    traj_q = traj_q.filter(
                        or_(
                            RuntimeTrajectory.correlation_id == receipt.correlation_id,
                            RuntimeTrajectory.runtime_identity_id
                            == receipt.runtime_identity_id,
                        )
                    )
                else:
                    traj_q = traj_q.filter(
                        RuntimeTrajectory.runtime_identity_id
                        == receipt.runtime_identity_id
                    )
                for row in traj_q.limit(limit).all():
                    self._merge(
                        matches,
                        row,
                        matched_by=["otel_trace_id"],
                        otel_trace_ids=[tid],
                    )

        # Enrich otel_trace_ids from events for all matched trajectories
        for match in matches.values():
            if match.otel_trace_ids:
                continue
            traces = (
                self._db.query(EvidenceEvent.trace_id)
                .filter(
                    EvidenceEvent.trajectory_id == match.trajectory_id,
                    EvidenceEvent.trace_id.isnot(None),
                )
                .distinct()
                .limit(20)
                .all()
            )
            match.otel_trace_ids = [t for (t,) in traces if t]

        return list(matches.values())[:limit]

    def _merge(
        self,
        matches: dict[UUID, CorrelationMatch],
        row: RuntimeTrajectory,
        *,
        matched_by: list[str],
        otel_trace_ids: list[str] | None = None,
    ) -> None:
        existing = matches.get(row.id)
        if existing is None:
            matches[row.id] = CorrelationMatch(
                trajectory_id=row.id,
                session_key=row.session_key,
                correlation_id=row.correlation_id,
                client_session_id=row.client_session_id,
                conversation_id=row.conversation_id,
                matched_by=list(matched_by),
                otel_trace_ids=list(otel_trace_ids or []),
                status=row.status,
            )
            return
        for key in matched_by:
            if key not in existing.matched_by:
                existing.matched_by.append(key)
        for tid in otel_trace_ids or []:
            if tid not in existing.otel_trace_ids:
                existing.otel_trace_ids.append(tid)
