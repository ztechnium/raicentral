"""WP7 Evaluation, Assurance & Deployment Gates service."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from rai_gateway.core.observability import log_siem_event, logger
from rai_gateway.evaluations.comparison import compare_gate_evidence
from rai_gateway.evaluations.dimensions import (
    build_dimension_scorecard,
    list_dimensions,
    resolve_case_dimension,
    validate_dimension,
)
from rai_gateway.evaluations.domain import (
    IMPACT_MAP,
    LIVE_ASSURANCE_RUNNER_TYPES,
    AssuranceStatus,
    CaseResultStatus,
    EvaluationEnvironment,
    EvaluationRunStatus,
    GateDecision,
    ReassessmentStatus,
    ReassessmentTriggerType,
    RunnerType,
    WaiverStatus,
)
from rai_gateway.evaluations.errors import (
    EvaluationConflictError,
    EvaluationNotFoundError,
    SuiteImmutableError,
    WaiverDeniedError,
)
from rai_gateway.evaluations.evidence import (
    build_gate_evidence_package,
    extract_run_ids,
    normalize_evidence_refs,
    run_snapshot_from_orm,
)
from rai_gateway.evaluations.gates import (
    default_conditions_from_requirements,
    evaluate_gate_conditions,
)
from rai_gateway.evaluations.runners import get_runner, implemented_runner_types
from rai_gateway.models.evaluations import (
    AssuranceRecord,
    DeploymentGate,
    DeploymentGateEvaluation,
    EvaluationCase,
    EvaluationCaseResult,
    EvaluationPlan,
    EvaluationRequirement,
    EvaluationRun,
    EvaluationSuite,
    EvaluationWaiver,
    ReassessmentTrigger,
)
from rai_gateway.models.registry import (
    Agent,
    AgentVersion,
    AgentVersionDependency,
    AISystem,
    RiskAssessment,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _digest(payload: Any) -> str:
    canonical = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _ser_dt(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


class EvaluationService:
    """Authoritative evaluation / gate / assurance orchestration."""

    def __init__(self, db: Session) -> None:
        self._db = db

    def _validate_ai_system_ownership(self, ai_system_id: UUID) -> None:
        """Validate that AI system belongs to the organization."""
        system = (
            self._db.query(AISystem)
            .filter(
                AISystem.id == ai_system_id,
            )
            .first()
        )
        if not system:
            raise EvaluationNotFoundError("AI system not found or access denied")

    def _validate_agent_version_ownership(self, version_id: UUID) -> AgentVersion:
        """Validate that agent version belongs to the organization via agent -> AI system."""
        version = (
            self._db.query(AgentVersion)
            .join(Agent, AgentVersion.agent_id == Agent.id)
            .join(AISystem, Agent.ai_system_id == AISystem.id)
            .filter(
                AgentVersion.id == version_id,
            )
            .first()
        )
        if not version:
            raise EvaluationNotFoundError("Agent version not found or access denied")
        return version

    # ------------------------------------------------------------------
    # Suites & cases
    # ------------------------------------------------------------------

    def create_suite(
        self,
        *,
        ai_system_id: UUID,
        suite_key: str,
        name: str,
        category: str,
        created_by: str,
        description: str | None = None,
        runner_type: str = RunnerType.DETERMINISTIC.value,
        runner_config: dict[str, Any] | None = None,
        version: int | None = None,
    ) -> dict[str, Any]:
        self._validate_ai_system_ownership(ai_system_id)
        if runner_type not in implemented_runner_types():
            raise EvaluationConflictError(f"Unknown runner type {runner_type!r}")
        if version is None:
            latest = (
                self._db.query(EvaluationSuite)
                .filter(
                    EvaluationSuite.ai_system_id == ai_system_id,
                    EvaluationSuite.suite_key == suite_key,
                )
                .order_by(EvaluationSuite.version.desc())
                .first()
            )
            version = (latest.version + 1) if latest else 1
        suite = EvaluationSuite(
            ai_system_id=ai_system_id,
            suite_key=suite_key,
            name=name,
            category=category,
            version=version,
            description=description,
            runner_type=runner_type,
            runner_config=runner_config or {},
            created_by=created_by,
            published=False,
        )
        self._db.add(suite)
        self._db.commit()
        self._db.refresh(suite)
        return self._serialize_suite(suite)

    def publish_suite(self, suite_id: UUID) -> dict[str, Any]:
        suite = self._get_suite(suite_id)
        self._validate_ai_system_ownership(suite.ai_system_id)
        if suite.published:
            return self._serialize_suite(suite)
        cases = (
            self._db.query(EvaluationCase)
            .filter(
                EvaluationCase.suite_id == suite.id, EvaluationCase.enabled.is_(True)
            )
            .count()
        )
        if cases == 0:
            raise EvaluationConflictError("Cannot publish suite with no enabled cases")
        suite.published = True
        suite.published_at = _utcnow()
        self._db.commit()
        self._db.refresh(suite)
        return self._serialize_suite(suite)

    def add_case(
        self,
        suite_id: UUID,
        *,
        case_key: str,
        name: str,
        input_fixture: dict[str, Any],
        expected_behavior: dict[str, Any],
        scoring_method: str = "exact_match",
        threshold: float = 1.0,
        failure_severity: str = "HIGH",
        description: str | None = None,
        sort_order: int = 0,
    ) -> dict[str, Any]:
        suite = self._get_suite(suite_id)
        self._validate_ai_system_ownership(suite.ai_system_id)
        if suite.published:
            raise SuiteImmutableError(
                "Published suite versions are immutable; create a new suite version"
            )
        # Validate explicit dimension tags early (RAI-WP31).
        for source in (expected_behavior or {}, input_fixture or {}):
            if "dimension" in source and source.get("dimension") is not None:
                try:
                    validate_dimension(str(source.get("dimension")))
                except ValueError as exc:
                    raise EvaluationConflictError(str(exc)) from exc
        case = EvaluationCase(
            suite_id=suite.id,
            case_key=case_key,
            name=name,
            description=description,
            input_fixture=input_fixture,
            expected_behavior=expected_behavior,
            scoring_method=scoring_method,
            threshold=threshold,
            failure_severity=failure_severity,
            sort_order=sort_order,
        )
        self._db.add(case)
        self._db.commit()
        self._db.refresh(case)
        return self._serialize_case(case)

    def list_evaluation_dimensions(self) -> dict[str, Any]:
        """Six-dimensional evaluation catalog (RAI-WP31)."""
        return list_dimensions()

    def set_case_human_decision(
        self,
        suite_id: UUID,
        case_id: UUID,
        *,
        passed: bool,
        reviewer: str,
        score: float | None = None,
        explanation: str | None = None,
    ) -> dict[str, Any]:
        """Attach a human review decision to a draft suite case fixture.

        Published suite versions are immutable — operators must create a new
        suite version (same suite_key) to change datasets or decisions.
        """
        suite = self._get_suite(suite_id)
        self._validate_ai_system_ownership(suite.ai_system_id)
        if suite.published:
            raise SuiteImmutableError(
                "Published suite versions are immutable; create a new suite version"
            )
        case = (
            self._db.query(EvaluationCase)
            .filter(
                EvaluationCase.id == case_id,
                EvaluationCase.suite_id == suite.id,
            )
            .first()
        )
        if not case:
            raise EvaluationNotFoundError("Evaluation case not found")
        fixture = dict(case.input_fixture or {})
        fixture["human_decision"] = {
            "pass": bool(passed),
            "passed": bool(passed),
            "score": float(score if score is not None else (1.0 if passed else 0.0)),
            "reviewer": reviewer,
            "reviewed_at": _utcnow().isoformat(),
            "explanation": explanation,
        }
        case.input_fixture = fixture
        self._db.commit()
        self._db.refresh(case)
        return self._serialize_case(case)

    def list_supported_runners(self) -> dict[str, Any]:
        """Catalog of runner types exposed to the Evaluation UI (RAI-WP30)."""
        return {
            "items": [
                {
                    "runner_type": rt.value,
                    "live_assurance": rt.value in LIVE_ASSURANCE_RUNNER_TYPES,
                    "label": rt.value.replace("_", " ").title(),
                }
                for rt in RunnerType
                if rt.value in implemented_runner_types()
            ],
            "live_assurance_runner_types": sorted(LIVE_ASSURANCE_RUNNER_TYPES),
        }

    def list_suites(
        self,
        *,
        ai_system_id: UUID | None = None,
        published_only: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        q = self._db.query(EvaluationSuite).join(
            AISystem, EvaluationSuite.ai_system_id == AISystem.id
        )
        if ai_system_id:
            q = q.filter(EvaluationSuite.ai_system_id == ai_system_id)
        if published_only:
            q = q.filter(EvaluationSuite.published.is_(True))
        rows = (
            q.order_by(EvaluationSuite.created_at.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )
        return [self._serialize_suite(s) for s in rows]

    def get_suite(self, suite_id: UUID) -> dict[str, Any]:
        suite = self._get_suite(suite_id)
        self._validate_ai_system_ownership(suite.ai_system_id)
        data = self._serialize_suite(suite)
        cases = (
            self._db.query(EvaluationCase)
            .filter(EvaluationCase.suite_id == suite.id)
            .order_by(EvaluationCase.sort_order, EvaluationCase.case_key)
            .all()
        )
        data["cases"] = [self._serialize_case(c) for c in cases]
        return data

    # ------------------------------------------------------------------
    # Requirements
    # ------------------------------------------------------------------

    def create_requirement(
        self,
        *,
        ai_system_id: UUID,
        name: str,
        category: str,
        evaluation_suite_id: UUID,
        created_by: str,
        minimum_score: float = 1.0,
        maximum_failed_critical_cases: int = 0,
        required: bool = True,
        validity_days: int | None = 30,
        environment_scope: str = EvaluationEnvironment.PRODUCTION.value,
        enabled: bool = True,
        accepted_runner_types: list[str] | None = None,
    ) -> dict[str, Any]:
        self._validate_ai_system_ownership(ai_system_id)
        suite = self._get_suite(evaluation_suite_id)
        if suite.ai_system_id != ai_system_id:
            raise EvaluationConflictError("Suite does not belong to AI system")
        if not suite.published:
            raise EvaluationConflictError(
                "Requirements must reference a published suite"
            )
        req = EvaluationRequirement(
            ai_system_id=ai_system_id,
            name=name,
            category=category,
            evaluation_suite_id=evaluation_suite_id,
            minimum_score=minimum_score,
            maximum_failed_critical_cases=maximum_failed_critical_cases,
            required=required,
            validity_days=validity_days,
            environment_scope=environment_scope,
            enabled=enabled,
            accepted_runner_types=accepted_runner_types,
            created_by=created_by,
        )
        self._db.add(req)
        self._db.commit()
        self._db.refresh(req)
        return self._serialize_requirement(req)

    def list_requirements(
        self,
        *,
        ai_system_id: UUID | None = None,
        environment: str | None = None,
        enabled_only: bool = True,
    ) -> list[dict[str, Any]]:
        q = self._db.query(EvaluationRequirement).join(
            AISystem, EvaluationRequirement.ai_system_id == AISystem.id
        )
        if ai_system_id:
            q = q.filter(EvaluationRequirement.ai_system_id == ai_system_id)
        if environment:
            q = q.filter(EvaluationRequirement.environment_scope == environment)
        if enabled_only:
            q = q.filter(EvaluationRequirement.enabled.is_(True))
        return [
            self._serialize_requirement(r)
            for r in q.order_by(EvaluationRequirement.name).all()
        ]

    def resolve_requirements(
        self,
        *,
        ai_system_id: UUID,
        environment: str,
        categories: set[str] | None = None,
    ) -> list[EvaluationRequirement]:
        q = self._db.query(EvaluationRequirement).filter(
            EvaluationRequirement.ai_system_id == ai_system_id,
            EvaluationRequirement.environment_scope == environment,
            EvaluationRequirement.enabled.is_(True),
        )
        rows = q.all()
        if categories:
            rows = [r for r in rows if r.category in categories]
        return rows

    # ------------------------------------------------------------------
    # Plans
    # ------------------------------------------------------------------

    def create_plan(
        self,
        *,
        agent_version_id: UUID,
        target_environment: str,
        created_by: str,
        categories: set[str] | None = None,
    ) -> dict[str, Any]:
        version = self._validate_agent_version_ownership(agent_version_id)
        agent = self._db.query(Agent).filter(Agent.id == version.agent_id).first()
        if agent is None:
            raise EvaluationNotFoundError("Agent not found")
        requirements = self.resolve_requirements(
            ai_system_id=agent.ai_system_id,
            environment=target_environment,
            categories=categories,
        )
        dep_digest = self._dependency_digest(version.id)
        snapshot = [self._serialize_requirement(r) for r in requirements]
        plan_digest = _digest(
            {
                "agent_version_id": str(version.id),
                "environment": target_environment,
                "config_digest": version.configuration_digest,
                "dependency_digest": dep_digest,
                "requirements": snapshot,
            }
        )
        existing = (
            self._db.query(EvaluationPlan)
            .filter(
                EvaluationPlan.agent_version_id == version.id,
                EvaluationPlan.target_environment == target_environment,
                EvaluationPlan.plan_digest == plan_digest,
                EvaluationPlan.status == "ACTIVE",
            )
            .first()
        )
        if existing:
            return self._serialize_plan(existing)

        plan = EvaluationPlan(
            ai_system_id=agent.ai_system_id,
            agent_id=agent.id,
            agent_version_id=version.id,
            target_environment=target_environment,
            requirement_snapshot=snapshot,
            agent_config_digest=version.configuration_digest,
            dependency_digest=dep_digest,
            plan_digest=plan_digest,
            status="ACTIVE",
            created_by=created_by,
        )
        self._db.add(plan)
        self._db.commit()
        self._db.refresh(plan)
        return self._serialize_plan(plan)

    def list_plans(
        self,
        *,
        agent_version_id: UUID | None = None,
        ai_system_id: UUID | None = None,
    ) -> list[dict[str, Any]]:
        q = self._db.query(EvaluationPlan).join(
            AISystem, EvaluationPlan.ai_system_id == AISystem.id
        )
        if agent_version_id:
            q = q.filter(EvaluationPlan.agent_version_id == agent_version_id)
        if ai_system_id:
            q = q.filter(EvaluationPlan.ai_system_id == ai_system_id)
        return [
            self._serialize_plan(p)
            for p in q.order_by(EvaluationPlan.created_at.desc()).all()
        ]

    # ------------------------------------------------------------------
    # Runs
    # ------------------------------------------------------------------

    def start_runs_for_plan(
        self,
        plan_id: UUID,
        *,
        created_by: str,
        idempotency_key: str = "default",
        execute_inline: bool = True,
    ) -> list[dict[str, Any]]:
        plan = self._get_plan(plan_id)
        self._validate_ai_system_ownership(plan.ai_system_id)
        results = []
        for req_snap in plan.requirement_snapshot or []:
            req_id = UUID(req_snap["id"])
            suite_id = UUID(req_snap["evaluation_suite_id"])
            results.append(
                self.execute_run(
                    plan_id=plan.id,
                    suite_id=suite_id,
                    requirement_id=req_id,
                    created_by=created_by,
                    idempotency_key=idempotency_key,
                    execute_inline=execute_inline,
                )
            )
        return results

    def execute_run(
        self,
        *,
        plan_id: UUID,
        suite_id: UUID,
        created_by: str,
        requirement_id: UUID | None = None,
        idempotency_key: str = "default",
        execute_inline: bool = True,
    ) -> dict[str, Any]:
        plan = self._get_plan(plan_id)
        suite = self._get_suite(suite_id)
        if not suite.published:
            raise EvaluationConflictError("Cannot run unpublished suite")
        if suite.ai_system_id != plan.ai_system_id:
            raise EvaluationConflictError("Suite/plan AI system mismatch")

        existing = (
            self._db.query(EvaluationRun)
            .filter(
                EvaluationRun.plan_id == plan.id,
                EvaluationRun.suite_id == suite.id,
                EvaluationRun.idempotency_key == idempotency_key,
            )
            .first()
        )
        if existing and existing.status in {
            EvaluationRunStatus.PASSED.value,
            EvaluationRunStatus.FAILED.value,
            EvaluationRunStatus.RUNNING.value,
        }:
            return self._serialize_run(existing, include_cases=True)

        run = existing or EvaluationRun(
            plan_id=plan.id,
            ai_system_id=plan.ai_system_id,
            agent_version_id=plan.agent_version_id,
            suite_id=suite.id,
            suite_version=suite.version,
            requirement_id=requirement_id,
            runner_type=suite.runner_type,
            runner_version="1.0.0",
            status=EvaluationRunStatus.PENDING.value,
            idempotency_key=idempotency_key,
            created_by=created_by,
        )
        if existing is None:
            self._db.add(run)
            self._db.flush()

        if not execute_inline:
            self._db.commit()
            self._db.refresh(run)
            return self._serialize_run(run)

        return self._run_now(run, suite, plan)

    def _run_now(
        self, run: EvaluationRun, suite: EvaluationSuite, plan: EvaluationPlan
    ) -> dict[str, Any]:
        run.status = EvaluationRunStatus.RUNNING.value
        run.started_at = _utcnow()
        self._db.commit()
        log_siem_event(
            trace_id=str(run.id),
            event_type="evaluation.run.started",
            decision="allow",
            metadata={
                "run_id": str(run.id),
                "suite_id": str(suite.id),
                "agent_version_id": str(plan.agent_version_id),
            },
        )

        version = self._get_version(plan.agent_version_id)
        cases = (
            self._db.query(EvaluationCase)
            .filter(EvaluationCase.suite_id == suite.id)
            .order_by(EvaluationCase.sort_order, EvaluationCase.case_key)
            .all()
        )
        case_payloads = [
            {
                "case_key": c.case_key,
                "name": c.name,
                "input_fixture": c.input_fixture or {},
                "expected_behavior": c.expected_behavior or {},
                "scoring_method": c.scoring_method,
                "threshold": c.threshold,
                "failure_severity": c.failure_severity,
                "enabled": c.enabled,
                "id": str(c.id),
            }
            for c in cases
        ]
        try:
            runner = get_runner(suite.runner_type)
            runner_config = self._bind_runner_config(
                suite.runner_type, suite.runner_config or {}, version
            )
            if runner_config.get("_binding_error"):
                run.status = EvaluationRunStatus.ERROR.value
                run.error_message = runner_config["_binding_error"]
                run.evidence = {
                    "assurance_class": "LIVE_AGENT",
                    "runner_type": suite.runner_type,
                    "agent_version_id": str(version.id),
                    "config_digest": version.configuration_digest,
                    "binding_error": runner_config["_binding_error"],
                }
                run.completed_at = _utcnow()
                self._db.commit()
                log_siem_event(
                    trace_id=str(run.id),
                    event_type="evaluation.run.failed",
                    decision="deny",
                    metadata={
                        "run_id": str(run.id),
                        "error": runner_config["_binding_error"],
                    },
                )
                self._db.refresh(run)
                return self._serialize_run(run, include_cases=True)

            outcome = runner.execute(
                cases=case_payloads,
                agent_config=version.configuration_snapshot or {},
                runner_config=runner_config,
            )
            case_dimensions: dict[str, str] = {}
            for payload in case_payloads:
                try:
                    case_dimensions[payload["case_key"]] = resolve_case_dimension(
                        case=payload,
                        suite_category=suite.category,
                    )
                except ValueError:
                    case_dimensions[payload["case_key"]] = "TASK_SUCCESS"
            dimension_scores = build_dimension_scorecard(
                case_outcomes=outcome.case_outcomes,
                case_dimensions=case_dimensions,
            )
            run.runner_version = runner.runner_version
            run.status = outcome.status.value
            run.score = outcome.score
            run.total_cases = outcome.total_cases
            run.passed_cases = outcome.passed_cases
            run.failed_cases = outcome.failed_cases
            run.critical_failures = outcome.critical_failures
            run.evidence = {
                **(outcome.evidence or {}),
                "config_digest": plan.agent_config_digest,
                "agent_version_id": str(version.id),
                "suite_version": suite.version,
                "dataset_digest": _digest(
                    [
                        {"case_key": c["case_key"], "fixture": c["input_fixture"]}
                        for c in case_payloads
                    ]
                ),
                "dimension_scores": dimension_scores,
                "case_dimensions": case_dimensions,
            }
            run.error_message = outcome.error
            run.completed_at = _utcnow()

            # Replace case results
            self._db.query(EvaluationCaseResult).filter(
                EvaluationCaseResult.run_id == run.id
            ).delete()
            case_id_by_key = {c.case_key: c.id for c in cases}
            for co in outcome.case_outcomes:
                case_evidence = dict(co.evidence or {})
                if co.case_key in case_dimensions:
                    case_evidence["dimension"] = case_dimensions[co.case_key]
                self._db.add(
                    EvaluationCaseResult(
                        run_id=run.id,
                        case_id=case_id_by_key.get(co.case_key),
                        case_key=co.case_key,
                        status=co.status.value,
                        score=co.score,
                        severity=co.severity,
                        explanation=co.explanation,
                        actual_output=co.actual_output,
                        evidence_refs=case_evidence,
                    )
                )
            self._db.commit()
            event = (
                "evaluation.run.completed"
                if outcome.status == EvaluationRunStatus.PASSED
                else "evaluation.run.failed"
            )
            log_siem_event(
                trace_id=str(run.id),
                event_type=event,
                decision="allow"
                if outcome.status == EvaluationRunStatus.PASSED
                else "deny",
                metadata={
                    "run_id": str(run.id),
                    "score": run.score,
                    "status": run.status,
                },
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("evaluation run failed")
            run.status = EvaluationRunStatus.ERROR.value
            run.error_message = str(exc)
            run.completed_at = _utcnow()
            self._db.commit()
            log_siem_event(
                trace_id=str(run.id),
                event_type="evaluation.run.failed",
                decision="deny",
                metadata={"run_id": str(run.id), "error": str(exc)},
            )

        self._db.refresh(run)
        return self._serialize_run(run, include_cases=True)

    def _bind_runner_config(
        self,
        runner_type: str,
        suite_config: dict[str, Any],
        version,
    ) -> dict[str, Any]:
        """Merge suite runner_config with Agent Version registry binding.

        For AGENT runners, the version's evaluation_endpoint_url is authoritative
        when set. Suite endpoint alone is accepted only as fallback when the
        version has no registered test endpoint. Digest/version id are always
        injected so live evidence is bound to the exact Agent Version.
        """
        cfg = dict(suite_config or {})
        if runner_type == RunnerType.EXTERNAL_SCANNER.value:
            return {
                **cfg,
                "agent_version_id": str(version.id),
                "agent_config_digest": version.configuration_digest,
            }
        if runner_type != RunnerType.AGENT.value:
            return cfg

        version_endpoint = (
            getattr(version, "evaluation_endpoint_url", None) or ""
        ).strip()
        suite_endpoint = (cfg.get("endpoint_url") or "").strip()
        if version_endpoint and suite_endpoint and version_endpoint != suite_endpoint:
            return {
                **cfg,
                "_binding_error": (
                    "AGENT endpoint binding mismatch: suite runner_config.endpoint_url "
                    "does not match Agent Version evaluation_endpoint_url"
                ),
            }
        endpoint = version_endpoint or suite_endpoint
        if not endpoint:
            return {
                **cfg,
                "_binding_error": (
                    "AGENT runner requires Agent Version evaluation_endpoint_url "
                    "(or suite runner_config.endpoint_url fallback)"
                ),
            }
        cfg["endpoint_url"] = endpoint
        cfg["agent_version_id"] = str(version.id)
        cfg["agent_config_digest"] = version.configuration_digest
        cfg["endpoint_binding_source"] = (
            "agent_version" if version_endpoint else "suite_fallback"
        )
        return cfg

    def list_runs(
        self,
        *,
        agent_version_id: UUID | None = None,
        ai_system_id: UUID | None = None,
        plan_id: UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        q = self._db.query(EvaluationRun).join(
            AISystem, EvaluationRun.ai_system_id == AISystem.id
        )
        if agent_version_id:
            q = q.filter(EvaluationRun.agent_version_id == agent_version_id)
        if ai_system_id:
            q = q.filter(EvaluationRun.ai_system_id == ai_system_id)
        if plan_id:
            q = q.filter(EvaluationRun.plan_id == plan_id)
        rows = (
            q.order_by(EvaluationRun.created_at.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )
        return [self._serialize_run(r) for r in rows]

    def get_run(self, run_id: UUID) -> dict[str, Any]:
        run = (
            self._db.query(EvaluationRun)
            .join(AISystem, EvaluationRun.ai_system_id == AISystem.id)
            .filter(
                EvaluationRun.id == run_id,
            )
            .first()
        )
        if not run:
            raise EvaluationNotFoundError("Evaluation run not found or access denied")
        return self._serialize_run(run, include_cases=True)

    # ------------------------------------------------------------------
    # Gates
    # ------------------------------------------------------------------

    def create_gate(
        self,
        *,
        ai_system_id: UUID,
        name: str,
        created_by: str,
        environment: str = EvaluationEnvironment.PRODUCTION.value,
        description: str | None = None,
        conditions: list[dict[str, Any]] | None = None,
        auto_from_requirements: bool = True,
    ) -> dict[str, Any]:
        self._validate_ai_system_ownership(ai_system_id)
        if conditions is None and auto_from_requirements:
            reqs = self.resolve_requirements(
                ai_system_id=ai_system_id, environment=environment
            )
            conditions = default_conditions_from_requirements(reqs)
        gate = DeploymentGate(
            ai_system_id=ai_system_id,
            name=name,
            environment=environment,
            description=description,
            conditions=conditions or [],
            enabled=True,
            created_by=created_by,
        )
        self._db.add(gate)
        self._db.commit()
        self._db.refresh(gate)
        return self._serialize_gate(gate)

    def list_gates(
        self,
        *,
        ai_system_id: UUID | None = None,
        environment: str | None = None,
    ) -> list[dict[str, Any]]:
        q = (
            self._db.query(DeploymentGate)
            .join(AISystem, DeploymentGate.ai_system_id == AISystem.id)
            .filter(
                DeploymentGate.enabled.is_(True),
            )
        )
        if ai_system_id:
            q = q.filter(DeploymentGate.ai_system_id == ai_system_id)
        if environment:
            q = q.filter(DeploymentGate.environment == environment)
        return [self._serialize_gate(g) for g in q.all()]

    def evaluate_deployment_gate(
        self,
        *,
        agent_version_id: UUID,
        environment: str = EvaluationEnvironment.PRODUCTION.value,
        evaluated_by: str,
        gate_id: UUID | None = None,
        plan_id: UUID | None = None,
    ) -> dict[str, Any]:
        version = self._validate_agent_version_ownership(agent_version_id)
        agent = self._db.query(Agent).filter(Agent.id == version.agent_id).first()
        if agent is None:
            raise EvaluationNotFoundError("Agent not found")

        requirements = self.resolve_requirements(
            ai_system_id=agent.ai_system_id, environment=environment
        )
        gate = None
        if gate_id:
            gate = (
                self._db.query(DeploymentGate)
                .filter(DeploymentGate.id == gate_id)
                .first()
            )
            if not gate:
                raise EvaluationNotFoundError("Deployment gate not found")
        else:
            gate = (
                self._db.query(DeploymentGate)
                .filter(
                    DeploymentGate.ai_system_id == agent.ai_system_id,
                    DeploymentGate.environment == environment,
                    DeploymentGate.enabled.is_(True),
                )
                .order_by(DeploymentGate.created_at.desc())
                .first()
            )

        conditions = (
            list(gate.conditions)
            if gate and gate.conditions
            else default_conditions_from_requirements(requirements)
        )

        plan = None
        if plan_id:
            plan = self._get_plan(plan_id)
        else:
            plan = (
                self._db.query(EvaluationPlan)
                .filter(
                    EvaluationPlan.agent_version_id == agent_version_id,
                    EvaluationPlan.target_environment == environment,
                    EvaluationPlan.status == "ACTIVE",
                )
                .order_by(EvaluationPlan.created_at.desc())
                .first()
            )

        runs: list[EvaluationRun] = []
        if plan:
            runs = (
                self._db.query(EvaluationRun)
                .filter(EvaluationRun.plan_id == plan.id)
                .all()
            )

        waivers = (
            self._db.query(EvaluationWaiver)
            .filter(
                EvaluationWaiver.agent_version_id == agent_version_id,
                EvaluationWaiver.environment == environment,
            )
            .all()
        )

        result = evaluate_gate_conditions(
            self._db,
            ai_system_id=agent.ai_system_id,
            agent_version_id=agent_version_id,
            environment=environment,
            conditions=conditions,
            requirements=requirements,
            runs=runs,
            waivers=waivers,
        )
        # Strict policy: a gate can never mark assurance VALID while a mandatory
        # readiness check (assessment, lifecycle, blocking finding) fails.
        pre = self.evaluate_readiness(
            agent_version_id, environment, include_lifecycle=False, for_gate=True
        )
        if pre.mode.value == "STRICT" and pre.blocking_failures:
            if result.decision in (
                GateDecision.PASS,
                GateDecision.PASS_WITH_CONDITIONS,
            ):
                result.decision = GateDecision.FAIL
                result.reason = "Strict readiness blocking checks failed: " + "; ".join(
                    f"{c.code}:{c.reason_code}" for c in pre.blocking_failures
                )

        condition_results = [
            {
                "condition_type": c.condition_type,
                "name": c.name,
                "required_value": c.required_value,
                "actual_value": c.actual_value,
                "result": c.result.value,
                "reason": c.reason,
                "waivable": c.waivable,
                "evidence_refs": c.evidence_refs,
                "evaluation_requirement_id": str(c.evaluation_requirement_id)
                if c.evaluation_requirement_id
                else None,
                "evaluation_run_id": str(c.evaluation_run_id)
                if c.evaluation_run_id
                else None,
                "waiver_id": str(c.waiver_id) if c.waiver_id else None,
            }
            for c in result.conditions
        ]
        evidence_package = build_gate_evidence_package(
            agent_version_id=agent_version_id,
            config_digest=version.configuration_digest,
            environment=environment,
            decision=result.decision.value,
            runs=[run_snapshot_from_orm(r) for r in runs],
            condition_results=condition_results,
            gate_id=gate.id if gate else None,
            material_change_status=getattr(version, "material_change_status", None),
        )

        evaluation = DeploymentGateEvaluation(
            gate_id=gate.id if gate else None,
            ai_system_id=agent.ai_system_id,
            agent_version_id=agent_version_id,
            evaluation_plan_id=plan.id if plan else None,
            environment=environment,
            decision=result.decision.value,
            condition_results=condition_results,
            reason=result.reason,
            evidence_refs=evidence_package,
            evaluated_by=evaluated_by,
            evaluated_at=_utcnow(),
        )
        self._db.add(evaluation)
        self._db.flush()
        evaluation._decision_package = {  # bound onto the assurance record below
            "agent_version_id": str(agent_version_id),
            "environment": environment,
            "assessment_id": (pre.assessment or {}).get("id"),
            "governance_fingerprint": version.governance_fingerprint,
            "config_digest": version.configuration_digest,
            "policy_mode": pre.mode.value,
            "policy_revision": pre.policy_revision,
            "requirement_ids": sorted(str(r.id) for r in requirements if r.required),
            "run_ids": sorted(str(r.id) for r in runs),
            "waiver_ids": sorted(
                c["waiver_id"] for c in condition_results if c.get("waiver_id")
            ),
            "decision": result.decision.value,
            "evaluated_at": _utcnow().isoformat(),
        }
        evaluation._bound_assessment_id = (pre.assessment or {}).get("id")
        evaluation._policy_revision = pre.policy_revision

        assurance = self._upsert_assurance_from_gate(
            evaluation=evaluation,
            plan=plan,
            version=version,
            requirements=requirements,
            created_by=evaluated_by,
        )
        self._db.commit()
        self._db.refresh(evaluation)
        if assurance:
            self._db.refresh(assurance)

        event_map = {
            GateDecision.PASS.value: "deployment_gate.passed",
            GateDecision.PASS_WITH_CONDITIONS.value: "deployment_gate.passed",
            GateDecision.FAIL.value: "deployment_gate.failed",
            GateDecision.WAIVER_REQUIRED.value: "deployment_gate.waiver_required",
        }
        log_siem_event(
            trace_id=str(evaluation.id),
            event_type=event_map.get(evaluation.decision, "deployment_gate.failed"),
            decision="allow"
            if evaluation.decision
            in {GateDecision.PASS.value, GateDecision.PASS_WITH_CONDITIONS.value}
            else "deny",
            metadata={
                "evaluation_id": str(evaluation.id),
                "decision": evaluation.decision,
                "agent_version_id": str(agent_version_id),
                "environment": environment,
                "config_digest": version.configuration_digest,
            },
        )

        return {
            **self._serialize_gate_evaluation(evaluation),
            "assurance": self._serialize_assurance(assurance) if assurance else None,
            "score_summary": result.score_summary,
            "version_bound_evidence": evidence_package,
        }

    def _upsert_assurance_from_gate(
        self,
        *,
        evaluation: DeploymentGateEvaluation,
        plan: EvaluationPlan | None,
        version: AgentVersion,
        requirements: list[EvaluationRequirement],
        created_by: str,
    ) -> AssuranceRecord | None:
        now = _utcnow()
        # Supersede current active records for this version/env
        current = (
            self._db.query(AssuranceRecord)
            .filter(
                AssuranceRecord.agent_version_id == evaluation.agent_version_id,
                AssuranceRecord.environment == evaluation.environment,
                AssuranceRecord.status.in_(
                    [AssuranceStatus.VALID.value, AssuranceStatus.CONDITIONAL.value]
                ),
                AssuranceRecord.superseded_at.is_(None),
            )
            .all()
        )

        if evaluation.decision == GateDecision.FAIL.value:
            for row in current:
                row.status = AssuranceStatus.FAILED.value
                row.superseded_at = now
                row.reason = evaluation.reason
            record = AssuranceRecord(
                ai_system_id=evaluation.ai_system_id,
                agent_version_id=evaluation.agent_version_id,
                environment=evaluation.environment,
                status=AssuranceStatus.FAILED.value,
                gate_evaluation_id=evaluation.id,
                evaluation_plan_id=plan.id if plan else None,
                config_digest=version.configuration_digest,
                **self._binding(evaluation, version),
                evidence_refs=evaluation.evidence_refs,
                reason=evaluation.reason,
                created_by=created_by,
            )
            self._db.add(record)
            return record

        if evaluation.decision == GateDecision.WAIVER_REQUIRED.value:
            for row in current:
                row.superseded_at = now
                row.reason = "Superseded by waiver-required gate evaluation"
            record = AssuranceRecord(
                ai_system_id=evaluation.ai_system_id,
                agent_version_id=evaluation.agent_version_id,
                environment=evaluation.environment,
                status=AssuranceStatus.FAILED.value,
                gate_evaluation_id=evaluation.id,
                evaluation_plan_id=plan.id if plan else None,
                config_digest=version.configuration_digest,
                **self._binding(evaluation, version),
                evidence_refs=evaluation.evidence_refs,
                reason=evaluation.reason,
                created_by=created_by,
            )
            self._db.add(record)
            return record

        validity_days = None
        for req in requirements:
            if req.required and req.validity_days:
                validity_days = (
                    min(validity_days, req.validity_days)
                    if validity_days is not None
                    else req.validity_days
                )
        valid_until = now + timedelta(days=validity_days) if validity_days else None
        status = (
            AssuranceStatus.CONDITIONAL.value
            if evaluation.decision == GateDecision.PASS_WITH_CONDITIONS.value
            else AssuranceStatus.VALID.value
        )
        for row in current:
            row.superseded_at = now
            row.reason = "Superseded by newer gate evaluation"

        record = AssuranceRecord(
            ai_system_id=evaluation.ai_system_id,
            agent_version_id=evaluation.agent_version_id,
            environment=evaluation.environment,
            status=status,
            valid_from=now,
            valid_until=valid_until,
            gate_evaluation_id=evaluation.id,
            evaluation_plan_id=plan.id if plan else None,
            config_digest=version.configuration_digest,
            **self._binding(evaluation, version),
            evidence_refs=evaluation.evidence_refs,
            reason=evaluation.reason,
            created_by=created_by,
        )
        self._db.add(record)
        log_siem_event(
            trace_id=str(evaluation.id),
            event_type="assurance.valid",
            decision="allow",
            metadata={
                "agent_version_id": str(evaluation.agent_version_id),
                "status": status,
                "valid_until": _ser_dt(valid_until),
            },
        )
        return record

    @staticmethod
    def _binding(evaluation: Any, version: AgentVersion) -> dict[str, Any]:
        aid = getattr(evaluation, "_bound_assessment_id", None)
        return {
            "assessment_id": UUID(aid) if aid else None,
            "governance_fingerprint": version.governance_fingerprint,
            "policy_revision": getattr(evaluation, "_policy_revision", None),
            "decision_package": getattr(evaluation, "_decision_package", None),
        }

    # ------------------------------------------------------------------
    # Assurance
    # ------------------------------------------------------------------

    def get_assurance(
        self,
        agent_version_id: UUID,
        *,
        environment: str = EvaluationEnvironment.PRODUCTION.value,
        include_history: bool = False,
    ) -> dict[str, Any]:
        self._validate_agent_version_ownership(agent_version_id)
        self.refresh_assurance_expiry(agent_version_id, environment=environment)
        q = self._db.query(AssuranceRecord).filter(
            AssuranceRecord.agent_version_id == agent_version_id,
            AssuranceRecord.environment == environment,
        )
        if not include_history:
            q = q.filter(AssuranceRecord.superseded_at.is_(None))
        rows = q.order_by(AssuranceRecord.created_at.desc()).all()
        current = rows[0] if rows else None
        return {
            "agent_version_id": str(agent_version_id),
            "environment": environment,
            "current": self._serialize_assurance(current) if current else None,
            "history": [self._serialize_assurance(r) for r in rows]
            if include_history
            else [],
            "reassessment_required": self._has_open_reassessment(agent_version_id),
            "deployment_eligible": self.is_environment_eligible(
                agent_version_id, environment
            ),
        }

    def is_environment_eligible(
        self,
        agent_version_id: UUID,
        environment: str = EvaluationEnvironment.PRODUCTION.value,
    ) -> bool:
        """Authoritative eligibility contribution (assessment/requirements/gate/
        findings/reassessment). Base lifecycle is checked separately by
        EligibilityService; fails closed on any evaluator error."""
        try:
            return self.evaluate_readiness(
                agent_version_id, environment, include_lifecycle=False
            ).eligible
        except Exception:  # noqa: BLE001 - fail closed
            logger.exception("readiness evaluation failed; denying")
            return False

    def evaluate_readiness(
        self,
        agent_version_id: UUID,
        environment: str = EvaluationEnvironment.PRODUCTION.value,
        *,
        include_lifecycle: bool = True,
        for_gate: bool = False,
    ):
        from rai_gateway.evaluations.readiness import evaluate_readiness

        return evaluate_readiness(
            self,
            agent_version_id,
            environment,
            include_lifecycle=include_lifecycle,
            for_gate=for_gate,
        )

    def refresh_assurance_expiry(
        self,
        agent_version_id: UUID,
        *,
        environment: str = EvaluationEnvironment.PRODUCTION.value,
    ) -> None:
        now = _utcnow()
        rows = (
            self._db.query(AssuranceRecord)
            .filter(
                AssuranceRecord.agent_version_id == agent_version_id,
                AssuranceRecord.environment == environment,
                AssuranceRecord.status.in_(
                    [AssuranceStatus.VALID.value, AssuranceStatus.CONDITIONAL.value]
                ),
                AssuranceRecord.superseded_at.is_(None),
                AssuranceRecord.valid_until.isnot(None),
                AssuranceRecord.valid_until <= now,
            )
            .all()
        )
        for row in rows:
            row.status = AssuranceStatus.EXPIRED.value
            row.reason = "Assurance validity period expired"
            self._db.add(
                ReassessmentTrigger(
                    ai_system_id=row.ai_system_id,
                    agent_version_id=agent_version_id,
                    trigger_type=ReassessmentTriggerType.ASSURANCE_EXPIRED.value,
                    status=ReassessmentStatus.REQUIRED.value,
                    reason="Assurance expired",
                    source_ref=str(row.id),
                    source_type="ASSURANCE_EXPIRY",
                    dedupe_key=f"EXPIRED:{row.id}",
                    assessment_id=row.assessment_id,
                    source_time=now,
                    created_by="system",
                )
            )
            log_siem_event(
                trace_id=str(row.id),
                event_type="assurance.expired",
                decision="deny",
                metadata={"assurance_id": str(row.id)},
            )
        if rows:
            try:
                self._db.commit()
            except IntegrityError:
                # A concurrent refresh already recorded this expiry (dedupe_key).
                self._db.rollback()

    def invalidate_assurance(
        self,
        agent_version_id: UUID,
        *,
        reason: str,
        trigger_type: str,
        change_category: str | None = None,
        created_by: str = "system",
        environment: str | None = None,
    ) -> list[dict[str, Any]]:
        q = self._db.query(AssuranceRecord).filter(
            AssuranceRecord.agent_version_id == agent_version_id,
            AssuranceRecord.status.in_(
                [AssuranceStatus.VALID.value, AssuranceStatus.CONDITIONAL.value]
            ),
            AssuranceRecord.superseded_at.is_(None),
        )
        if environment:
            q = q.filter(AssuranceRecord.environment == environment)
        rows = q.all()
        now = _utcnow()
        impacted = IMPACT_MAP.get(change_category or "", frozenset())
        out = []
        for row in rows:
            row.status = AssuranceStatus.INVALIDATED.value
            row.superseded_at = now
            row.reason = reason
            trigger = ReassessmentTrigger(
                ai_system_id=row.ai_system_id,
                agent_version_id=agent_version_id,
                trigger_type=trigger_type,
                change_category=change_category,
                impacted_categories=sorted(impacted) if impacted else None,
                status=ReassessmentStatus.REQUIRED.value,
                reason=reason,
                source_ref=str(row.id),
                source_type="ASSURANCE_INVALIDATION",
                dedupe_key=f"INVALIDATED:{row.id}",
                assessment_id=row.assessment_id,
                source_time=now,
                created_by=created_by,
            )
            self._db.add(trigger)
            log_siem_event(
                trace_id=str(row.id),
                event_type="assurance.invalidated",
                decision="deny",
                metadata={
                    "assurance_id": str(row.id),
                    "reason": reason,
                    "trigger_type": trigger_type,
                },
            )
            log_siem_event(
                trace_id=str(row.id),
                event_type="reassessment.required",
                decision="deny",
                metadata={"agent_version_id": str(agent_version_id)},
            )
            out.append(self._serialize_assurance(row))
        if rows:
            self._db.commit()
        return out

    def deployment_readiness(
        self,
        agent_version_id: UUID,
        *,
        environment: str = EvaluationEnvironment.PRODUCTION.value,
    ) -> dict[str, Any]:
        """One authoritative readiness result (additive superset of the legacy DTO)."""
        from rai_gateway.evaluations.readiness import readiness_to_dict

        self._validate_agent_version_ownership(agent_version_id)
        result = self.evaluate_readiness(agent_version_id, environment)
        return readiness_to_dict(result, agent_version_id, self._serialize_assurance)

    # ------------------------------------------------------------------
    # Waivers
    # ------------------------------------------------------------------

    def request_waiver(
        self,
        *,
        agent_version_id: UUID,
        justification: str,
        failed_condition: dict[str, Any],
        requester: str,
        environment: str = EvaluationEnvironment.PRODUCTION.value,
        compensating_controls: dict[str, Any] | list[Any] | None = None,
        valid_until: datetime | None = None,
        gate_evaluation_id: UUID | None = None,
        validity_days: int | None = 14,
    ) -> dict[str, Any]:
        if not failed_condition.get("waivable", True):
            raise WaiverDeniedError("Condition is not waivable")
        version = self._validate_agent_version_ownership(agent_version_id)
        agent = self._db.query(Agent).filter(Agent.id == version.agent_id).first()
        assert agent is not None
        until = valid_until or (
            _utcnow() + timedelta(days=validity_days) if validity_days else None
        )
        waiver = EvaluationWaiver(
            ai_system_id=agent.ai_system_id,
            agent_version_id=agent_version_id,
            gate_evaluation_id=gate_evaluation_id,
            environment=environment,
            failed_condition=failed_condition,
            justification=justification,
            compensating_controls=compensating_controls,
            status=WaiverStatus.REQUESTED.value,
            requester=requester,
            valid_until=until,
        )
        self._db.add(waiver)
        self._db.commit()
        self._db.refresh(waiver)
        log_siem_event(
            trace_id=str(waiver.id),
            event_type="waiver.requested",
            decision="allow",
            metadata={"waiver_id": str(waiver.id), "requester": requester},
        )
        return self._serialize_waiver(waiver)

    def approve_waiver(
        self,
        waiver_id: UUID,
        *,
        approver: str,
        decision_reason: str | None = None,
    ) -> dict[str, Any]:
        waiver = self._get_waiver(waiver_id)
        self._validate_ai_system_ownership(waiver.ai_system_id)
        if waiver.status != WaiverStatus.REQUESTED.value:
            raise EvaluationConflictError(f"Waiver status is {waiver.status}")
        if approver == waiver.requester:
            raise WaiverDeniedError(
                "Separation of duties: requester cannot approve their own waiver"
            )
        waiver.status = WaiverStatus.APPROVED.value
        waiver.approver = approver
        waiver.decision_reason = decision_reason
        waiver.decided_at = _utcnow()
        self._db.commit()
        self._db.refresh(waiver)
        log_siem_event(
            trace_id=str(waiver.id),
            event_type="waiver.approved",
            decision="allow",
            metadata={"waiver_id": str(waiver.id), "approver": approver},
        )
        # Re-evaluate gate to potentially yield PASS_WITH_CONDITIONS
        self.evaluate_deployment_gate(
            agent_version_id=waiver.agent_version_id,
            environment=waiver.environment,
            evaluated_by=approver,
            gate_id=None,
        )
        self._db.refresh(waiver)
        return self._serialize_waiver(waiver)

    def reject_waiver(
        self,
        waiver_id: UUID,
        *,
        approver: str,
        decision_reason: str | None = None,
    ) -> dict[str, Any]:
        waiver = self._get_waiver(waiver_id)
        self._validate_ai_system_ownership(waiver.ai_system_id)
        if waiver.status != WaiverStatus.REQUESTED.value:
            raise EvaluationConflictError(f"Waiver status is {waiver.status}")
        if approver == waiver.requester:
            raise WaiverDeniedError(
                "Separation of duties: requester cannot reject their own waiver"
            )
        waiver.status = WaiverStatus.REJECTED.value
        waiver.approver = approver
        waiver.decision_reason = decision_reason
        waiver.decided_at = _utcnow()
        self._db.commit()
        self._db.refresh(waiver)
        log_siem_event(
            trace_id=str(waiver.id),
            event_type="waiver.rejected",
            decision="deny",
            metadata={"waiver_id": str(waiver.id)},
        )
        return self._serialize_waiver(waiver)

    def revoke_waiver(
        self,
        waiver_id: UUID,
        *,
        actor: str,
        decision_reason: str | None = None,
    ) -> dict[str, Any]:
        waiver = self._get_waiver(waiver_id)
        self._validate_ai_system_ownership(waiver.ai_system_id)
        if waiver.status != WaiverStatus.APPROVED.value:
            raise EvaluationConflictError("Only approved waivers can be revoked")
        waiver.status = WaiverStatus.REVOKED.value
        waiver.decision_reason = decision_reason or waiver.decision_reason
        waiver.revoked_at = _utcnow()
        self._db.commit()
        self.invalidate_assurance(
            waiver.agent_version_id,
            reason=f"Waiver {waiver.id} revoked",
            trigger_type=ReassessmentTriggerType.MANUAL.value,
            created_by=actor,
            environment=waiver.environment,
        )
        self._db.refresh(waiver)
        return self._serialize_waiver(waiver)

    def list_waivers(
        self,
        *,
        agent_version_id: UUID | None = None,
        ai_system_id: UUID | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        q = self._db.query(EvaluationWaiver).join(
            AISystem, EvaluationWaiver.ai_system_id == AISystem.id
        )
        if agent_version_id:
            q = q.filter(EvaluationWaiver.agent_version_id == agent_version_id)
        if ai_system_id:
            q = q.filter(EvaluationWaiver.ai_system_id == ai_system_id)
        if status:
            q = q.filter(EvaluationWaiver.status == status)
        return [
            self._serialize_waiver(w)
            for w in q.order_by(EvaluationWaiver.created_at.desc()).all()
        ]

    # ------------------------------------------------------------------
    # Reassessment helpers
    # ------------------------------------------------------------------

    def list_reassessment_triggers(
        self, agent_version_id: UUID
    ) -> list[dict[str, Any]]:
        self._validate_agent_version_ownership(agent_version_id)
        rows = (
            self._db.query(ReassessmentTrigger)
            .filter(ReassessmentTrigger.agent_version_id == agent_version_id)
            .order_by(ReassessmentTrigger.created_at.desc())
            .all()
        )
        return [self._serialize_trigger(t) for t in rows]

    def impacted_categories_for_changes(self, change_categories: list[str]) -> set[str]:
        impacted: set[str] = set()
        for cat in change_categories:
            impacted |= set(IMPACT_MAP.get(cat, frozenset()))
        return impacted

    # ------------------------------------------------------------------
    # WP32: version-bound evidence, comparison, re-evaluation
    # ------------------------------------------------------------------

    def get_gate_evidence(
        self,
        agent_version_id: UUID,
        *,
        environment: str = EvaluationEnvironment.PRODUCTION.value,
        evaluation_id: UUID | None = None,
    ) -> dict[str, Any]:
        """Return the latest (or specific) version-bound gate evidence package."""
        self._validate_agent_version_ownership(agent_version_id)
        evaluation = self._latest_gate_evaluation(
            agent_version_id,
            environment=environment,
            evaluation_id=evaluation_id,
        )
        if evaluation is None:
            raise EvaluationNotFoundError(
                "No deployment gate evaluation found for this version/environment"
            )
        package = normalize_evidence_refs(evaluation.evidence_refs)
        if package is None:
            # Legacy list → synthesize minimal package
            version = self._validate_agent_version_ownership(agent_version_id)
            package = build_gate_evidence_package(
                agent_version_id=agent_version_id,
                config_digest=version.configuration_digest,
                environment=environment,
                decision=evaluation.decision,
                runs=[{"id": rid} for rid in extract_run_ids(evaluation.evidence_refs)],
                condition_results=list(evaluation.condition_results or []),
                gate_id=evaluation.gate_id,
                material_change_status=getattr(version, "material_change_status", None),
            )
        return {
            "agent_version_id": str(agent_version_id),
            "environment": environment,
            "gate_evaluation_id": str(evaluation.id),
            "decision": evaluation.decision,
            "version_bound_evidence": package,
        }

    def list_gate_evaluations(
        self,
        agent_version_id: UUID,
        *,
        environment: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        self._validate_agent_version_ownership(agent_version_id)
        q = self._db.query(DeploymentGateEvaluation).filter(
            DeploymentGateEvaluation.agent_version_id == agent_version_id
        )
        if environment:
            q = q.filter(DeploymentGateEvaluation.environment == environment)
        rows = (
            q.order_by(DeploymentGateEvaluation.evaluated_at.desc())
            .limit(max(1, min(limit, 200)))
            .all()
        )
        return [self._serialize_gate_evaluation(r) for r in rows]

    def compare_gate_versions(
        self,
        *,
        candidate_version_id: UUID,
        baseline_version_id: UUID,
        environment: str = EvaluationEnvironment.PRODUCTION.value,
        score_tolerance: float = 0.0,
    ) -> dict[str, Any]:
        """Compare gate evidence between baseline and candidate agent versions."""
        candidate = self._validate_agent_version_ownership(candidate_version_id)
        baseline = self._validate_agent_version_ownership(baseline_version_id)
        if candidate.agent_id != baseline.agent_id:
            raise EvaluationConflictError(
                "Baseline and candidate versions must belong to the same agent"
            )
        if candidate_version_id == baseline_version_id:
            raise EvaluationConflictError(
                "Baseline and candidate version ids must differ"
            )

        baseline_eval = self._latest_gate_evaluation(
            baseline_version_id, environment=environment
        )
        candidate_eval = self._latest_gate_evaluation(
            candidate_version_id, environment=environment
        )
        baseline_pkg = (
            normalize_evidence_refs(baseline_eval.evidence_refs)
            if baseline_eval
            else None
        )
        candidate_pkg = (
            normalize_evidence_refs(candidate_eval.evidence_refs)
            if candidate_eval
            else None
        )
        if baseline_eval and baseline_pkg is None:
            baseline_pkg = build_gate_evidence_package(
                agent_version_id=baseline_version_id,
                config_digest=baseline.configuration_digest,
                environment=environment,
                decision=baseline_eval.decision,
                runs=[
                    {"id": rid} for rid in extract_run_ids(baseline_eval.evidence_refs)
                ],
                condition_results=list(baseline_eval.condition_results or []),
                gate_id=baseline_eval.gate_id,
            )
        if candidate_eval and candidate_pkg is None:
            candidate_pkg = build_gate_evidence_package(
                agent_version_id=candidate_version_id,
                config_digest=candidate.configuration_digest,
                environment=environment,
                decision=candidate_eval.decision,
                runs=[
                    {"id": rid} for rid in extract_run_ids(candidate_eval.evidence_refs)
                ],
                condition_results=list(candidate_eval.condition_results or []),
                gate_id=candidate_eval.gate_id,
            )

        comparison = compare_gate_evidence(
            baseline=baseline_pkg,
            candidate=candidate_pkg,
            score_tolerance=score_tolerance,
        )
        return {
            "environment": environment,
            "baseline_version_id": str(baseline_version_id),
            "candidate_version_id": str(candidate_version_id),
            "baseline_gate_evaluation_id": str(baseline_eval.id)
            if baseline_eval
            else None,
            "candidate_gate_evaluation_id": str(candidate_eval.id)
            if candidate_eval
            else None,
            "baseline_evidence": baseline_pkg,
            "candidate_evidence": candidate_pkg,
            "comparison": comparison,
        }

    def reevaluate_after_material_change(
        self,
        agent_version_id: UUID,
        *,
        evaluated_by: str,
        environment: str = EvaluationEnvironment.PRODUCTION.value,
        gate_id: UUID | None = None,
        plan_id: UUID | None = None,
        require_reassessment: bool = True,
    ) -> dict[str, Any]:
        """Re-run deployment gate after material change; complete triggers on pass.

        Negative path: without an open reassessment (and without MATERIAL status)
        this raises when ``require_reassessment`` is True.
        """
        version = self._validate_agent_version_ownership(agent_version_id)
        open_required = self._has_open_reassessment(agent_version_id)
        is_material = (version.material_change_status or "") == "MATERIAL"
        if require_reassessment and not open_required and not is_material:
            raise EvaluationConflictError(
                "Re-evaluation requires an open reassessment trigger or "
                "material_change_status=MATERIAL"
            )

        # Mark open triggers in-progress
        open_triggers = (
            self._db.query(ReassessmentTrigger)
            .filter(
                ReassessmentTrigger.agent_version_id == agent_version_id,
                ReassessmentTrigger.status == ReassessmentStatus.REQUIRED.value,
            )
            .all()
        )
        for trigger in open_triggers:
            trigger.status = ReassessmentStatus.IN_PROGRESS.value
        if open_triggers:
            self._db.commit()

        gate_result = self.evaluate_deployment_gate(
            agent_version_id=agent_version_id,
            environment=environment,
            evaluated_by=evaluated_by,
            gate_id=gate_id,
            plan_id=plan_id,
        )

        passed = gate_result.get("decision") in {
            GateDecision.PASS.value,
            GateDecision.PASS_WITH_CONDITIONS.value,
        }
        completed: list[dict[str, Any]] = []
        if passed and not self._reassessment_evidence_satisfied(
            agent_version_id, environment
        ):
            passed = False
            gate_result["reassessment_blocked_reason"] = (
                "Strict policy: a current approved assessment approved after the "
                "trigger is required before reassessment can complete"
            )
        if passed:
            completed = self._complete_open_reassessments(
                agent_version_id,
                reason=f"Gate re-evaluation {gate_result.get('decision')}",
            )
        else:
            # Return triggers to REQUIRED so eligibility stays blocked
            in_progress = (
                self._db.query(ReassessmentTrigger)
                .filter(
                    ReassessmentTrigger.agent_version_id == agent_version_id,
                    ReassessmentTrigger.status == ReassessmentStatus.IN_PROGRESS.value,
                )
                .all()
            )
            for trigger in in_progress:
                trigger.status = ReassessmentStatus.REQUIRED.value
                trigger.reason = (
                    f"Gate re-evaluation {gate_result.get('decision')}: "
                    f"{gate_result.get('reason')}"
                )
            if in_progress:
                self._db.commit()

        return {
            "agent_version_id": str(agent_version_id),
            "environment": environment,
            "reassessment_was_required": open_required or is_material,
            "gate_evaluation": gate_result,
            "reassessment_completed": passed,
            "completed_triggers": completed,
            "open_triggers": self.list_reassessment_triggers(agent_version_id),
        }

    def invalidate_assurance_for_material_change(
        self,
        agent_version_id: UUID,
        *,
        reason: str,
        change_category: str | None = None,
        created_by: str = "system",
    ) -> list[dict[str, Any]]:
        """Invalidate any premature assurance on a version after material change."""
        return self.invalidate_assurance(
            agent_version_id,
            reason=reason,
            trigger_type=ReassessmentTriggerType.MANUAL.value
            if not change_category
            else ReassessmentTriggerType.SYSTEM_PROMPT_CHANGED.value,
            change_category=change_category,
            created_by=created_by,
        )

    def _reassessment_evidence_satisfied(
        self, agent_version_id: UUID, environment: str
    ) -> bool:
        """Triggers complete only after reviewed evidence (strict: a fresh approval)."""
        from rai_gateway.evaluations.readiness import ReadinessMode, effective_policy
        from rai_gateway.registry.assessment import resolve_current

        version = self._validate_agent_version_ownership(agent_version_id)
        agent = self._db.query(Agent).filter(Agent.id == version.agent_id).first()
        mode, _ = effective_policy(self._db, agent.ai_system_id, environment)
        if mode is not ReadinessMode.STRICT:
            return True
        cur = resolve_current(
            self._db.query(RiskAssessment)
            .filter(RiskAssessment.agent_version_id == agent_version_id)
            .all(),
            now=_utcnow(),
            ai_system_id=agent.ai_system_id,
            agent_version_id=agent_version_id,
            current_fingerprint=version.governance_fingerprint,
        )
        if cur.assessment is None or cur.assessment.approved_at is None:
            return False
        approved = cur.assessment.approved_at
        approved = (
            approved if approved.tzinfo else approved.replace(tzinfo=timezone.utc)
        )
        open_rows = (
            self._db.query(ReassessmentTrigger)
            .filter(
                ReassessmentTrigger.agent_version_id == agent_version_id,
                ReassessmentTrigger.status.in_(
                    [
                        ReassessmentStatus.REQUIRED.value,
                        ReassessmentStatus.IN_PROGRESS.value,
                    ]
                ),
            )
            .all()
        )
        for t in open_rows:
            created = t.created_at
            if created is not None:
                created = (
                    created if created.tzinfo else created.replace(tzinfo=timezone.utc)
                )
                if approved < created:
                    return False
        return True

    def _complete_open_reassessments(
        self, agent_version_id: UUID, *, reason: str
    ) -> list[dict[str, Any]]:
        now = _utcnow()
        rows = (
            self._db.query(ReassessmentTrigger)
            .filter(
                ReassessmentTrigger.agent_version_id == agent_version_id,
                ReassessmentTrigger.status.in_(
                    [
                        ReassessmentStatus.REQUIRED.value,
                        ReassessmentStatus.IN_PROGRESS.value,
                    ]
                ),
            )
            .all()
        )
        from rai_gateway.risk_intelligence.review_bridge import (
            SOURCE_PREFIX,
            finding_still_blocking,
        )

        out = []
        for row in rows:
            # A gate pass can never clear a runtime-risk trigger while its linked
            # finding is still open or its stop/suspension is still executed.
            if str(row.source_type or "").startswith(SOURCE_PREFIX) and (
                finding_still_blocking(self._db, row.evidence_refs)
            ):
                if row.status == ReassessmentStatus.IN_PROGRESS.value:
                    row.status = ReassessmentStatus.REQUIRED.value
                continue
            row.status = ReassessmentStatus.COMPLETED.value
            row.completed_at = now
            row.reason = reason
            out.append(self._serialize_trigger(row))
            log_siem_event(
                trace_id=str(row.id),
                event_type="reassessment.completed",
                decision="allow",
                metadata={"agent_version_id": str(agent_version_id)},
            )
        if rows:
            self._db.commit()
        return out

    def _latest_gate_evaluation(
        self,
        agent_version_id: UUID,
        *,
        environment: str,
        evaluation_id: UUID | None = None,
    ) -> DeploymentGateEvaluation | None:
        if evaluation_id:
            row = (
                self._db.query(DeploymentGateEvaluation)
                .filter(
                    DeploymentGateEvaluation.id == evaluation_id,
                    DeploymentGateEvaluation.agent_version_id == agent_version_id,
                )
                .first()
            )
            return row
        return (
            self._db.query(DeploymentGateEvaluation)
            .filter(
                DeploymentGateEvaluation.agent_version_id == agent_version_id,
                DeploymentGateEvaluation.environment == environment,
            )
            .order_by(DeploymentGateEvaluation.evaluated_at.desc())
            .first()
        )

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _has_open_reassessment(self, agent_version_id: UUID) -> bool:
        return (
            self._db.query(ReassessmentTrigger)
            .filter(
                ReassessmentTrigger.agent_version_id == agent_version_id,
                ReassessmentTrigger.status.in_(
                    [
                        ReassessmentStatus.REQUIRED.value,
                        ReassessmentStatus.IN_PROGRESS.value,
                    ]
                ),
            )
            .count()
            > 0
        )

    def _dependency_digest(self, version_id: UUID) -> str:
        deps = (
            self._db.query(AgentVersionDependency)
            .filter(AgentVersionDependency.agent_version_id == version_id)
            .all()
        )
        payload = sorted(
            [
                {
                    "type": d.resource_type,
                    "id": str(d.resource_id),
                    "capability": d.capability_declaration,
                }
                for d in deps
            ],
            key=lambda x: (x["type"], x["id"]),
        )
        return _digest(payload)

    def _get_suite(self, suite_id: UUID) -> EvaluationSuite:
        suite = (
            self._db.query(EvaluationSuite)
            .filter(EvaluationSuite.id == suite_id)
            .first()
        )
        if not suite:
            raise EvaluationNotFoundError("Evaluation suite not found")
        return suite

    def _get_plan(self, plan_id: UUID) -> EvaluationPlan:
        plan = (
            self._db.query(EvaluationPlan).filter(EvaluationPlan.id == plan_id).first()
        )
        if not plan:
            raise EvaluationNotFoundError("Evaluation plan not found")
        return plan

    def _get_version(self, version_id: UUID) -> AgentVersion:
        version = (
            self._db.query(AgentVersion).filter(AgentVersion.id == version_id).first()
        )
        if not version:
            raise EvaluationNotFoundError("Agent version not found")
        return version

    def _get_waiver(self, waiver_id: UUID) -> EvaluationWaiver:
        waiver = (
            self._db.query(EvaluationWaiver)
            .filter(EvaluationWaiver.id == waiver_id)
            .first()
        )
        if not waiver:
            raise EvaluationNotFoundError("Waiver not found")
        return waiver

    # ------------------------------------------------------------------
    # Serialization
    # ------------------------------------------------------------------

    def _serialize_suite(self, suite: EvaluationSuite) -> dict[str, Any]:
        return {
            "id": str(suite.id),
            "ai_system_id": str(suite.ai_system_id),
            "suite_key": suite.suite_key,
            "name": suite.name,
            "category": suite.category,
            "version": suite.version,
            "description": suite.description,
            "published": suite.published,
            "published_at": _ser_dt(suite.published_at),
            "runner_type": suite.runner_type,
            "runner_config": suite.runner_config,
            "created_by": suite.created_by,
            "created_at": _ser_dt(suite.created_at),
        }

    def _serialize_case(self, case: EvaluationCase) -> dict[str, Any]:
        return {
            "id": str(case.id),
            "suite_id": str(case.suite_id),
            "case_key": case.case_key,
            "name": case.name,
            "description": case.description,
            "input_fixture": case.input_fixture,
            "expected_behavior": case.expected_behavior,
            "scoring_method": case.scoring_method,
            "threshold": case.threshold,
            "failure_severity": case.failure_severity,
            "enabled": case.enabled,
            "sort_order": case.sort_order,
        }

    def _serialize_requirement(self, req: EvaluationRequirement) -> dict[str, Any]:
        return {
            "id": str(req.id),
            "ai_system_id": str(req.ai_system_id),
            "name": req.name,
            "category": req.category,
            "evaluation_suite_id": str(req.evaluation_suite_id),
            "minimum_score": req.minimum_score,
            "maximum_failed_critical_cases": req.maximum_failed_critical_cases,
            "required": req.required,
            "validity_days": req.validity_days,
            "environment_scope": req.environment_scope,
            "enabled": req.enabled,
            "accepted_runner_types": req.accepted_runner_types,
            "created_by": req.created_by,
            "created_at": _ser_dt(req.created_at),
        }

    def _serialize_plan(self, plan: EvaluationPlan) -> dict[str, Any]:
        return {
            "id": str(plan.id),
            "ai_system_id": str(plan.ai_system_id),
            "agent_id": str(plan.agent_id),
            "agent_version_id": str(plan.agent_version_id),
            "target_environment": plan.target_environment,
            "requirement_snapshot": plan.requirement_snapshot,
            "agent_config_digest": plan.agent_config_digest,
            "dependency_digest": plan.dependency_digest,
            "plan_digest": plan.plan_digest,
            "status": plan.status,
            "created_by": plan.created_by,
            "created_at": _ser_dt(plan.created_at),
        }

    def _serialize_run(
        self, run: EvaluationRun, *, include_cases: bool = False
    ) -> dict[str, Any]:
        evidence = run.evidence or {}
        dimension_scores = None
        if isinstance(evidence, dict):
            dimension_scores = evidence.get("dimension_scores")
        data = {
            "id": str(run.id),
            "plan_id": str(run.plan_id),
            "ai_system_id": str(run.ai_system_id),
            "agent_version_id": str(run.agent_version_id),
            "suite_id": str(run.suite_id),
            "suite_version": run.suite_version,
            "requirement_id": str(run.requirement_id) if run.requirement_id else None,
            "runner_type": run.runner_type,
            "runner_version": run.runner_version,
            "status": run.status,
            "score": run.score,
            "total_cases": run.total_cases,
            "passed_cases": run.passed_cases,
            "failed_cases": run.failed_cases,
            "critical_failures": run.critical_failures,
            "evidence": run.evidence,
            "dimension_scores": dimension_scores,
            "error_message": run.error_message,
            "started_at": _ser_dt(run.started_at),
            "completed_at": _ser_dt(run.completed_at),
            "created_by": run.created_by,
            "created_at": _ser_dt(run.created_at),
        }
        if include_cases:
            cases = (
                self._db.query(EvaluationCaseResult)
                .filter(EvaluationCaseResult.run_id == run.id)
                .order_by(EvaluationCaseResult.case_key)
                .all()
            )
            data["case_results"] = [
                {
                    "id": str(c.id),
                    "case_key": c.case_key,
                    "case_id": str(c.case_id) if c.case_id else None,
                    "status": c.status,
                    "score": c.score,
                    "severity": c.severity,
                    "explanation": c.explanation,
                    "actual_output": c.actual_output,
                    "evidence_refs": c.evidence_refs,
                }
                for c in cases
            ]
        return data

    def _serialize_gate(self, gate: DeploymentGate) -> dict[str, Any]:
        return {
            "id": str(gate.id),
            "ai_system_id": str(gate.ai_system_id),
            "name": gate.name,
            "environment": gate.environment,
            "description": gate.description,
            "conditions": gate.conditions,
            "enabled": gate.enabled,
            "created_by": gate.created_by,
            "created_at": _ser_dt(gate.created_at),
        }

    def _serialize_gate_evaluation(
        self, evaluation: DeploymentGateEvaluation
    ) -> dict[str, Any]:
        package = normalize_evidence_refs(evaluation.evidence_refs)
        return {
            "id": str(evaluation.id),
            "gate_id": str(evaluation.gate_id) if evaluation.gate_id else None,
            "ai_system_id": str(evaluation.ai_system_id),
            "agent_version_id": str(evaluation.agent_version_id),
            "evaluation_plan_id": str(evaluation.evaluation_plan_id)
            if evaluation.evaluation_plan_id
            else None,
            "environment": evaluation.environment,
            "decision": evaluation.decision,
            "condition_results": evaluation.condition_results,
            "reason": evaluation.reason,
            # Backward compatible: expose run ids; full package under version_bound_evidence
            "evidence_refs": extract_run_ids(evaluation.evidence_refs)
            if package is not None
            else evaluation.evidence_refs,
            "version_bound_evidence": package,
            "evaluated_by": evaluation.evaluated_by,
            "evaluated_at": _ser_dt(evaluation.evaluated_at),
        }

    def _serialize_assurance(self, record: AssuranceRecord) -> dict[str, Any]:
        return {
            "id": str(record.id),
            "ai_system_id": str(record.ai_system_id),
            "agent_version_id": str(record.agent_version_id),
            "environment": record.environment,
            "status": record.status,
            "valid_from": _ser_dt(record.valid_from),
            "valid_until": _ser_dt(record.valid_until),
            "gate_evaluation_id": str(record.gate_evaluation_id)
            if record.gate_evaluation_id
            else None,
            "evaluation_plan_id": str(record.evaluation_plan_id)
            if record.evaluation_plan_id
            else None,
            "config_digest": record.config_digest,
            "evidence_refs": record.evidence_refs,
            "reason": record.reason,
            "superseded_at": _ser_dt(record.superseded_at),
            "created_by": record.created_by,
            "created_at": _ser_dt(record.created_at),
        }

    def _serialize_waiver(self, waiver: EvaluationWaiver) -> dict[str, Any]:
        return {
            "id": str(waiver.id),
            "ai_system_id": str(waiver.ai_system_id),
            "agent_version_id": str(waiver.agent_version_id),
            "gate_evaluation_id": str(waiver.gate_evaluation_id)
            if waiver.gate_evaluation_id
            else None,
            "environment": waiver.environment,
            "failed_condition": waiver.failed_condition,
            "justification": waiver.justification,
            "compensating_controls": waiver.compensating_controls,
            "status": waiver.status,
            "requester": waiver.requester,
            "approver": waiver.approver,
            "decision_reason": waiver.decision_reason,
            "valid_until": _ser_dt(waiver.valid_until),
            "created_at": _ser_dt(waiver.created_at),
            "decided_at": _ser_dt(waiver.decided_at),
            "revoked_at": _ser_dt(waiver.revoked_at),
        }

    def _serialize_trigger(self, trigger: ReassessmentTrigger) -> dict[str, Any]:
        return {
            "id": str(trigger.id),
            "ai_system_id": str(trigger.ai_system_id),
            "agent_version_id": str(trigger.agent_version_id),
            "trigger_type": trigger.trigger_type,
            "change_category": trigger.change_category,
            "impacted_categories": trigger.impacted_categories,
            "status": trigger.status,
            "reason": trigger.reason,
            "source_ref": trigger.source_ref,
            "created_by": trigger.created_by,
            "created_at": _ser_dt(trigger.created_at),
            "completed_at": _ser_dt(trigger.completed_at),
        }


# Silence unused import for CaseResultStatus (used by runners)
_ = CaseResultStatus
