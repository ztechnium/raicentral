"""Version-bound deployment gate evidence packages (RAI-WP32)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

GATE_EVIDENCE_SCHEMA = "rai.gate_evidence.v1"


def build_gate_evidence_package(
    *,
    agent_version_id: UUID | str,
    config_digest: str | None,
    environment: str,
    decision: str,
    runs: list[dict[str, Any]],
    condition_results: list[dict[str, Any]] | None = None,
    gate_id: UUID | str | None = None,
    material_change_status: str | None = None,
) -> dict[str, Any]:
    """Build a structured evidence package bound to one agent version + digest."""
    run_ids = [str(r.get("id")) for r in runs if r.get("id")]
    return {
        "schema": GATE_EVIDENCE_SCHEMA,
        "agent_version_id": str(agent_version_id),
        "config_digest": config_digest,
        "environment": environment,
        "gate_id": str(gate_id) if gate_id else None,
        "decision": decision,
        "material_change_status": material_change_status,
        "run_ids": run_ids,
        "runs": [
            {
                "id": str(r.get("id")),
                "suite_id": str(r["suite_id"]) if r.get("suite_id") else None,
                "requirement_id": str(r["requirement_id"])
                if r.get("requirement_id")
                else None,
                "status": r.get("status"),
                "score": r.get("score"),
                "failed_cases": r.get("failed_cases"),
                "critical_failures": r.get("critical_failures"),
                "runner_type": r.get("runner_type"),
                "dimension_scores": r.get("dimension_scores"),
            }
            for r in runs
            if r.get("id")
        ],
        "condition_results": condition_results or [],
    }


def normalize_evidence_refs(evidence_refs: Any) -> dict[str, Any] | None:
    """Return a gate evidence package if present; else None for legacy lists."""
    if (
        isinstance(evidence_refs, dict)
        and evidence_refs.get("schema") == GATE_EVIDENCE_SCHEMA
    ):
        return evidence_refs
    return None


def extract_run_ids(evidence_refs: Any) -> list[str]:
    """Extract run IDs from WP32 packages or legacy list evidence_refs."""
    package = normalize_evidence_refs(evidence_refs)
    if package is not None:
        return [str(x) for x in (package.get("run_ids") or [])]
    if isinstance(evidence_refs, list):
        return [str(x) for x in evidence_refs]
    return []


def run_snapshot_from_orm(run: Any) -> dict[str, Any]:
    """Serialize an EvaluationRun ORM row (or dict) for evidence packaging."""
    if isinstance(run, dict):
        evidence = run.get("evidence") if isinstance(run.get("evidence"), dict) else {}
        dimension_scores = run.get("dimension_scores") or evidence.get(
            "dimension_scores"
        )
        return {
            "id": run.get("id"),
            "suite_id": run.get("suite_id"),
            "requirement_id": run.get("requirement_id"),
            "status": run.get("status"),
            "score": run.get("score"),
            "failed_cases": run.get("failed_cases"),
            "critical_failures": run.get("critical_failures"),
            "runner_type": run.get("runner_type"),
            "dimension_scores": dimension_scores,
        }
    evidence = run.evidence if isinstance(getattr(run, "evidence", None), dict) else {}
    return {
        "id": run.id,
        "suite_id": getattr(run, "suite_id", None),
        "requirement_id": getattr(run, "requirement_id", None),
        "status": getattr(run, "status", None),
        "score": getattr(run, "score", None),
        "failed_cases": getattr(run, "failed_cases", None),
        "critical_failures": getattr(run, "critical_failures", None),
        "runner_type": getattr(run, "runner_type", None),
        "dimension_scores": evidence.get("dimension_scores"),
    }
