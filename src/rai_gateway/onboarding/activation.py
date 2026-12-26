"""Control activation plans and enqueue (Step 07)."""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from rai_gateway.models.onboarding import (
    OnboardingActivationPlan,
    OnboardingActivationReceipt,
    OnboardingRun,
    OnboardingRuntimeContext,
    OnboardingSession,
)
from rai_gateway.models.productization import BackgroundJob
from rai_gateway.onboarding.controls import (
    CONTENT_RULE,
    RUNTIME_BUDGET,
    SELECTION_KEYS,
    TOOL_RULE,
    activation_warnings,
    load_control,
)
from rai_gateway.onboarding.runtime_context import RuntimeContextService
from rai_gateway.onboarding.service import (
    ACTIVATE_JOB_TYPE,
    STAGE_ACTIVATE,
    Access,
    IntakeError,
    IntakeService,
    canonical_digest_obj,
    sha256_hex,
    utcnow,
)
from rai_gateway.onboarding.verification_schemas import (
    MAX_CONTROLS,
    RUNTIME_CONTRACT_VERSION,
)
from rai_gateway.sdk.jobs import JobQueue

_AUDIT_ACTIONS = {
    CONTENT_RULE: "policy.content_rule.enabled",
    TOOL_RULE: "policy.tool_rule.enabled",
    RUNTIME_BUDGET: "risk.budget.enabled",
}


class ActivationError(Exception):
    """The plan no longer matches what was reviewed, so nothing is switched on."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class ActivationCoordinator:
    def __init__(self, svc: IntakeService) -> None:
        self.svc = svc
        self.db = svc.db
        self.context_svc = RuntimeContextService(svc)

    def prepare_activation_plan(
        self,
        session_id: uuid.UUID,
        *,
        expected_row_version: int,
        expected_selection_digest: str,
        access: Access,
    ) -> dict[str, Any]:
        if not access.can_apply:
            raise IntakeError(403, "NOT_ALLOWED", "Missing apply permission")
        ctx = self.context_svc.require_context(
            session_id, expected_row_version=expected_row_version
        )
        if ctx.selection_digest != expected_selection_digest:
            raise IntakeError(
                409, "SELECTION_STALE", "Runtime selection digest mismatch"
            )
        targets = self._review_targets(ctx.selected or {})
        self._require_risk_manage(targets, access)
        payload = {
            "contract_version": RUNTIME_CONTRACT_VERSION,
            "runtime_context_id": str(ctx.id),
            "selection_digest": ctx.selection_digest,
            "delegation_mode": ctx.delegation_mode,
            "selected": ctx.selected,
            "targets": targets,
        }
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        if len(raw.encode("utf-8")) > 256 * 1024:
            raise IntakeError(422, "PAYLOAD_TOO_LARGE", "Activation payload too large")
        digest = canonical_digest_obj(payload)
        plan = OnboardingActivationPlan(
            session_id=session_id,
            runtime_context_id=ctx.id,
            contract_version=RUNTIME_CONTRACT_VERSION,
            status="PREPARED",
            payload=payload,
            payload_digest=digest,
            created_by=self.svc.actor,
        )
        self.db.add(plan)
        self.db.commit()
        return self._plan_view(plan)

    def enqueue_activate(
        self,
        session_id: uuid.UUID,
        *,
        plan_id: uuid.UUID,
        expected_row_version: int,
        expected_payload_digest: str,
        idempotency_key: str,
        access: Access,
    ) -> dict[str, Any]:
        if not access.can_apply:
            raise IntakeError(403, "NOT_ALLOWED", "Missing apply permission")
        scope = self.svc._scope("activate_controls", session_id)
        fingerprint = sha256_hex(f"{plan_id}:{expected_payload_digest}")
        receipt = self._lookup_receipt(scope, idempotency_key, fingerprint)
        if receipt is not None:
            plan = self.db.get(OnboardingActivationPlan, receipt.plan_id)
            assert plan is not None
            return self._enqueue_view(plan, replayed=True)
        session = self.svc._get_session(session_id, lock=True)
        try:
            ctx = self.context_svc.require_context(
                session_id, expected_row_version=expected_row_version
            )
            if self.svc._active_run(session_id) is not None:
                raise IntakeError(409, "RUN_ACTIVE", "A session run is already active")
            plan = self.db.get(OnboardingActivationPlan, plan_id)
            if plan is None or plan.session_id != session_id:
                raise IntakeError(404, "PLAN_NOT_FOUND", "Activation plan not found")
            if plan.status != "PREPARED":
                raise IntakeError(409, "PLAN_NOT_PREPARED", "Plan is not prepared")
            if plan.payload_digest != expected_payload_digest:
                raise IntakeError(409, "PAYLOAD_STALE", "Plan digest mismatch")
            if (
                plan.contract_version != RUNTIME_CONTRACT_VERSION
                or plan.payload.get("selection_digest") != ctx.selection_digest
            ):
                raise IntakeError(
                    409,
                    "SELECTION_STALE",
                    "The selection changed after this plan was prepared",
                )
            self._require_risk_manage(plan.payload["targets"], access)
            run = self._create_run(session, plan)
            plan.status = "ACTIVATING"
            self._add_receipt(scope, idempotency_key, fingerprint, plan.id)
            self.svc._audit(
                "onboarding.activate.enqueue",
                {
                    "session_id": str(session_id),
                    "plan_id": str(plan.id),
                    "run_id": str(run.id),
                },
                "ACTIVATE_REQUESTED",
            )
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise
        return self._enqueue_view(plan, replayed=False)

    def get_plan(
        self, session_id: uuid.UUID, plan_id: uuid.UUID, access: Access
    ) -> dict[str, Any]:
        if not access.can_read:
            raise IntakeError(403, "NOT_ALLOWED", "Missing read permission")
        plan = self.db.get(OnboardingActivationPlan, plan_id)
        if plan is None or plan.session_id != session_id:
            raise IntakeError(404, "PLAN_NOT_FOUND", "Activation plan not found")
        view = self._plan_view(plan)
        job = (
            self.db.query(BackgroundJob)
            .join(OnboardingRun, OnboardingRun.job_id == BackgroundJob.id)
            .filter(OnboardingRun.activation_plan_id == plan.id)
            .order_by(OnboardingRun.run_number.desc())
            .first()
        )
        view["job_status"] = job.status if job else None
        view["error_code"] = job.last_error if job else None
        view["result"] = job.result if job else None
        return view

    def execute_activation_job(
        self, db: Session, *, plan_id: uuid.UUID, actor: str
    ) -> dict[str, Any]:
        """Switch on every reviewed control, or none of them.

        The caller commits, together with finishing the job it still owns.
        """
        plan = db.get(OnboardingActivationPlan, plan_id)
        if plan is None or plan.status != "ACTIVATING":
            raise ActivationError("PLAN_NOT_ACTIVATING")
        ctx = db.get(OnboardingRuntimeContext, plan.runtime_context_id)
        if ctx is None or ctx.selection_digest != plan.payload.get("selection_digest"):
            raise ActivationError("SELECTION_STALE")
        controls: list[dict[str, Any]] = []
        # A fixed lock order keeps two activations from waiting on each other.
        for target in sorted(
            plan.payload["targets"], key=lambda t: (t["kind"], t["id"])
        ):
            control = load_control(
                db, target["kind"], uuid.UUID(target["id"]), lock=True
            )
            if control is None:
                raise ActivationError("CONTROL_MISSING")
            if control.digest() != target["digest"]:
                raise ActivationError("CONTROL_CHANGED")
            was_enabled = bool(control.row.enabled)
            if not was_enabled:
                control.row.enabled = True
                self.svc._audit(
                    _AUDIT_ACTIONS[control.kind],
                    {
                        f"{control.kind}_id": target["id"],
                        "ai_system_id": str(control.ai_system_id),
                        "session_id": str(plan.session_id),
                        "plan_id": str(plan.id),
                    },
                    "ONBOARDING_ACTIVATION",
                )
            controls.append(
                {
                    "kind": target["kind"],
                    "id": target["id"],
                    "outcome": "ALREADY_ON" if was_enabled else "ENABLED",
                }
            )
        plan.status = "ACTIVATED"
        db.flush()
        return {
            "plan_id": str(plan.id),
            "outcome": "ACTIVATED",
            "activated_at": utcnow().isoformat(),
            "actor": actor,
            "controls": controls,
        }

    def _review_targets(self, selected: dict[str, Any]) -> list[dict[str, Any]]:
        """Exactly what will be switched on, as it is defined right now."""
        chosen = selected.get("controls") or {}
        targets: list[dict[str, Any]] = []
        for selection_key, kind in SELECTION_KEYS.items():
            for control_id in dict.fromkeys(chosen.get(selection_key) or []):
                control = load_control(self.db, kind, uuid.UUID(str(control_id)))
                if control is None or str(control.ai_system_id) != str(
                    selected.get("ai_system_id")
                ):
                    raise IntakeError(
                        409,
                        "CONTROL_MISSING",
                        "A selected control no longer exists for this AI system",
                    )
                if (
                    kind != RUNTIME_BUDGET
                    and control.effect == "REQUIRE_APPROVAL"
                    and not control.row.required_approver_role
                ):
                    raise IntakeError(
                        422,
                        "APPROVER_REQUIRED",
                        f"Choose who approves for '{control.title}' before "
                        "activating it",
                    )
                targets.append(
                    {
                        "kind": kind,
                        "id": str(control.row.id),
                        "title": control.title,
                        "effect": control.effect,
                        "enabled": bool(control.row.enabled),
                        "digest": control.digest(),
                        "warnings": activation_warnings(self.db, control),
                    }
                )
        if not targets:
            raise IntakeError(
                422, "NO_CONTROLS_SELECTED", "Select at least one control to activate"
            )
        if len(targets) > MAX_CONTROLS:
            raise IntakeError(
                422,
                "TOO_MANY_CONTROLS",
                f"Activate at most {MAX_CONTROLS} controls at a time",
            )
        return targets

    @staticmethod
    def _require_risk_manage(targets: list[dict[str, Any]], access: Access) -> None:
        if not access.can_risk_manage and any(
            t["kind"] == RUNTIME_BUDGET for t in targets
        ):
            raise IntakeError(
                403, "NOT_ALLOWED", "Activating a budget needs risk:manage"
            )

    def _create_run(
        self, session: OnboardingSession, plan: OnboardingActivationPlan
    ) -> OnboardingRun:
        run_id = uuid.uuid4()
        number = (
            self.db.query(func.max(OnboardingRun.run_number))
            .filter(OnboardingRun.session_id == session.id)
            .scalar()
            or 0
        ) + 1
        manifest = {
            "plan_id": str(plan.id),
            "payload_digest": plan.payload_digest,
            "runtime_context_id": str(plan.runtime_context_id),
        }
        digest = canonical_digest_obj(manifest)
        job = JobQueue(self.db).enqueue(
            job_type=ACTIVATE_JOB_TYPE,
            idempotency_key=f"onboarding-activate:{plan.id}",
            allow_reserved=True,
            payload={
                "session_id": str(session.id),
                "run_id": str(run_id),
                "plan_id": str(plan.id),
                "payload_digest": digest,
                "actor": self.svc.actor,
            },
        )
        run = OnboardingRun(
            id=run_id,
            session_id=session.id,
            run_number=number,
            stage=STAGE_ACTIVATE,
            input_revision=session.input_revision,
            manifest=manifest,
            manifest_digest=digest,
            activation_plan_id=plan.id,
            job_id=uuid.UUID(job["id"]),
            created_by=self.svc.actor,
        )
        self.db.add(run)
        self.db.flush()
        return run

    def _plan_view(self, plan: OnboardingActivationPlan) -> dict[str, Any]:
        return {
            "id": str(plan.id),
            "session_id": str(plan.session_id),
            "runtime_context_id": str(plan.runtime_context_id),
            "status": plan.status,
            "contract_version": plan.contract_version,
            "payload_digest": plan.payload_digest,
            "payload": plan.payload,
            "created_by": plan.created_by,
            "created_at": plan.created_at.isoformat() if plan.created_at else None,
        }

    def _enqueue_view(
        self, plan: OnboardingActivationPlan, *, replayed: bool
    ) -> dict[str, Any]:
        body = self._plan_view(plan)
        body["replayed"] = replayed
        return body

    def _lookup_receipt(
        self, scope: str, key: str, fingerprint: str
    ) -> OnboardingActivationReceipt | None:
        receipt = (
            self.db.query(OnboardingActivationReceipt)
            .filter(
                OnboardingActivationReceipt.scope == scope,
                OnboardingActivationReceipt.key_digest == sha256_hex(key),
            )
            .one_or_none()
        )
        if receipt is None:
            return None
        if receipt.fingerprint != fingerprint:
            raise IntakeError(
                409,
                "IDEMPOTENCY_CONFLICT",
                "This idempotency key was already used for a different request",
            )
        return receipt

    def _add_receipt(
        self, scope: str, key: str, fingerprint: str, plan_id: uuid.UUID
    ) -> None:
        self.db.add(
            OnboardingActivationReceipt(
                plan_id=plan_id,
                scope=scope,
                key_digest=sha256_hex(key),
                fingerprint=fingerprint,
            )
        )
