"""Runtime budget evaluation and concurrency-safe enforcement."""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from decimal import ROUND_CEILING, Decimal, InvalidOperation
from typing import Any, Callable
from uuid import UUID

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from rai_gateway.models.evidence import RuntimeTrajectory
from rai_gateway.models.registry import Agent, AISystem
from rai_gateway.models.risk_intelligence import (
    RuntimeBudget,
    RuntimeBudgetCheck,
    RuntimeBudgetLedgerEntry,
    RuntimeBudgetReservation,
    RuntimeBudgetThresholdEvent,
    RuntimeBudgetWindow,
)
from rai_gateway.risk_intelligence.budget_scope import (
    BudgetEvaluationContext,
    resolve_applicable_budgets,
    resolve_matched_scope_id,
)
from rai_gateway.risk_intelligence.domain import (
    BUDGET_EFFECT_PRECEDENCE,
    FINANCIAL_METRICS,
    BudgetCurrencyState,
    BudgetEffect,
    BudgetEnforcementMode,
    BudgetMetric,
    BudgetOperationKind,
    BudgetReservationStatus,
    BudgetStatus,
    BudgetWindowType,
    RiskScopeType,
)
from rai_gateway.risk_intelligence.windows import (
    validate_thresholds,
    validate_window_spec,
    window_bounds,
    window_key,
)

logger = logging.getLogger(__name__)

# Re-arm margin (percentage points) for rolling/lifetime threshold events.
THRESHOLD_REARM_HYSTERESIS_PCT = 5.0
MAX_THRESHOLD_DELIVERY_ATTEMPTS = 5


def _nested_get(data: dict[str, Any], path: str) -> Any:
    cur: Any = data
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
_OPEN_RESERVATION_STATUSES = (
    BudgetReservationStatus.RESERVED.value,
    BudgetReservationStatus.PENDING_RECONCILIATION.value,
)


_ZERO = Decimal("0")
_QUANTUM = Decimal("1e-12")
_MAX_QUANTITY = Decimal("1e25")  # NUMERIC(38,12) integer range with headroom


def to_quantity(raw: Any) -> Decimal:
    """Exact Decimal for a trusted value, rounded *up* at 12 places.

    Rounding up keeps tiny increments from silently vanishing (a 1e-13 charge
    must never count as zero).
    """
    value = raw if isinstance(raw, Decimal) else Decimal(str(raw))
    return value.quantize(_QUANTUM, rounding=ROUND_CEILING)


def parse_measurement(raw: Any) -> Decimal | None:
    """Parse a measured quantity. Returns None unless finite and >= 0.

    Zero is a legitimate measurement. Booleans, NaN/Infinity, negatives,
    out-of-range values and non-numeric strings are *unavailable*, never coerced
    and never able to decrease a counter. Floats are read through their shortest
    repr (``Decimal(str(x))``), so 0.1 is exactly 0.1.
    """
    if raw is None or isinstance(raw, bool):
        return None
    try:
        value = raw if isinstance(raw, Decimal) else Decimal(str(raw).strip())
    except (InvalidOperation, ValueError):
        return None
    if not value.is_finite() or value < 0 or value >= _MAX_QUANTITY:
        return None
    return to_quantity(value)


def normalize_currency_code(raw: Any) -> str | None:
    if raw is None:
        return None
    code = str(raw).strip().upper()
    return code if _CURRENCY_RE.match(code) else None


def effective_currency_state(budget: RuntimeBudget) -> str:
    if budget.currency_state:
        return budget.currency_state
    if budget.metric in FINANCIAL_METRICS:
        return (
            BudgetCurrencyState.SET.value
            if budget.currency_code
            else BudgetCurrencyState.LEGACY_UNSPECIFIED.value
        )
    return BudgetCurrencyState.NOT_APPLICABLE.value


def _validate_currency(
    *,
    metric: str,
    currency_code: Any,
    enforcement_mode: str | None,
    strict_mandatory: bool,
) -> tuple[str | None, str]:
    """Return (normalized_code, state) or raise ValueError with a stable code."""
    if metric not in FINANCIAL_METRICS:
        if currency_code not in (None, ""):
            raise ValueError(
                f"BUDGET_CURRENCY_NOT_APPLICABLE: {metric} budgets carry no currency"
            )
        return None, BudgetCurrencyState.NOT_APPLICABLE.value
    if currency_code in (None, ""):
        if strict_mandatory and enforcement_mode == (
            BudgetEnforcementMode.MANDATORY.value
        ):
            raise ValueError(
                "BUDGET_CURRENCY_REQUIRED: a mandatory financial budget needs an "
                "explicit ISO 4217 currency_code"
            )
        return None, BudgetCurrencyState.LEGACY_UNSPECIFIED.value
    code = normalize_currency_code(currency_code)
    if not code:
        raise ValueError(
            "BUDGET_CURRENCY_INVALID: currency_code must be a 3-letter ISO 4217 code"
        )
    return code, BudgetCurrencyState.SET.value


class BudgetIdempotencyConflict(ValueError):
    """Same logical operation id reused for a different action digest."""


class BudgetService:
    """Manage RuntimeBudget config and pre-execution checks."""

    def __init__(
        self, db: Session, *, clock: Callable[[], datetime] | None = None
    ) -> None:
        self._db = db
        self._clock = clock

    def _now(self) -> datetime:
        """Injectable clock (tests drive boundaries deterministically)."""
        return self._clock() if self._clock else datetime.now(timezone.utc)

    # --- CRUD -------------------------------------------------------------

    def _owned_query(self):
        return self._db.query(RuntimeBudget)

    def create_budget(self, **fields: Any) -> RuntimeBudget:
        ai_system_id = fields.get("ai_system_id")
        if ai_system_id is not None:
            owned = self._db.query(AISystem).filter(AISystem.id == ai_system_id).first()
            if not owned:
                raise LookupError("AI system not found")
        scope_type = fields.get("scope_type") or RiskScopeType.AI_SYSTEM.value
        if scope_type == RiskScopeType.ORGANIZATION.value:
            fields.setdefault("scope_id", RiskScopeType.ORGANIZATION.value)
        self._normalize_window_fields(fields)
        metric = str(fields.get("metric") or "")
        code, state = _validate_currency(
            metric=metric,
            currency_code=fields.get("currency_code"),
            enforcement_mode=fields.get("enforcement_mode"),
            strict_mandatory=True,
        )
        fields["currency_code"] = code
        fields["currency_state"] = state
        row = RuntimeBudget(**fields)
        self._db.add(row)
        self._db.flush()
        self._invalidate_budget_cache("budget_created")
        return row

    @staticmethod
    def _invalidate_budget_cache(reason: str) -> None:
        from rai_gateway.provider_gateway.production.domain import PolicyCacheNamespace
        from rai_gateway.provider_gateway.production.policy_cache import (
            shared_policy_cache,
        )

        shared_policy_cache.invalidate(PolicyCacheNamespace.BUDGET_RULES, reason)

    @staticmethod
    def _windows_v2_enabled() -> bool:
        from rai_gateway.core.config import settings

        return bool(getattr(settings, "budget_windows_v2_enabled", True))

    def _normalize_window_fields(
        self, fields: dict[str, Any], current: RuntimeBudget | None = None
    ) -> None:
        """Validate/normalize window spec + thresholds in place (create or edit)."""
        keys = ("window_type", "window_seconds", "calendar_unit", "timezone")
        if current is None or any(k in fields for k in keys):
            spec_in = {k: fields.get(k) for k in keys}
            if current is not None:
                base = {k: getattr(current, k) for k in keys}
                new_type = spec_in["window_type"]
                if new_type and str(new_type).upper() != (current.window_type or "FIXED"):
                    # A different kind of window never inherits the old duration/zone.
                    base = {k: None for k in keys}
                spec_in = {k: (spec_in[k] if spec_in[k] is not None else base[k]) for k in keys}
            kind = str(spec_in["window_type"] or "FIXED").upper()
            if kind == "FIXED" and not spec_in["window_seconds"]:
                spec_in["window_seconds"] = 3600  # legacy default
            spec = validate_window_spec(
                window_type=spec_in["window_type"],
                window_seconds=spec_in["window_seconds"],
                calendar_unit=spec_in["calendar_unit"],
                timezone_name=spec_in["timezone"],
            )
            if spec["window_type"] != BudgetWindowType.FIXED.value and not self._windows_v2_enabled():
                raise ValueError(
                    "BUDGET_FEATURE_DISABLED: CALENDAR/ROLLING/LIFETIME windows are disabled"
                )
            if current is not None and self._spec_changes_period(current, spec):
                self._assert_no_usage_to_launder(current)
            fields.update(
                window_type=spec["window_type"],
                window_seconds=spec["window_seconds"],
                calendar_unit=spec["calendar_unit"],
                timezone=spec["timezone"],
            )
        if "warning_thresholds" in fields:
            fields["warning_thresholds"] = validate_thresholds(fields["warning_thresholds"])

    @staticmethod
    def _spec_changes_period(current: RuntimeBudget, spec: dict[str, Any]) -> bool:
        """True when the counting *period* changes (not just a FIXED duration edit)."""
        if (current.window_type or "FIXED") != spec["window_type"]:
            return True
        return (current.calendar_unit, current.timezone) != (
            spec["calendar_unit"],
            spec["timezone"],
        ) or (
            spec["window_type"] == BudgetWindowType.ROLLING.value
            and current.window_seconds != spec["window_seconds"]
        )

    def _assert_no_usage_to_launder(self, budget: RuntimeBudget) -> None:
        """Changing the period of a rule that has recorded usage would start fresh
        windows and silently erase it from enforcement (laundering)."""
        used = (
            self._db.query(RuntimeBudgetWindow.id)
            .filter(
                RuntimeBudgetWindow.budget_id == budget.id,
                (RuntimeBudgetWindow.usage_value > 0)
                | (RuntimeBudgetWindow.reserved_value > 0),
            )
            .first()
        )
        if used:
            raise ValueError(
                "BUDGET_WINDOW_CHANGE_BLOCKED: this rule has recorded usage; changing "
                "its window type, unit, timezone or rolling span would reset it. "
                "Disable it and create a new rule instead (history is preserved)."
            )

    def get_budget(
        self,
        budget_id: UUID,
    ) -> RuntimeBudget | None:
        return self._owned_query().filter(RuntimeBudget.id == budget_id).first()

    def list_budgets(
        self,
        *,
        ai_system_id: UUID | None = None,
        enabled_only: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> list[RuntimeBudget]:
        q = self._owned_query()
        if ai_system_id:
            q = q.filter(RuntimeBudget.ai_system_id == ai_system_id)
        if enabled_only:
            q = q.filter(RuntimeBudget.enabled.is_(True))
        return (
            q.order_by(RuntimeBudget.created_at.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )

    def update_budget(
        self,
        budget_id: UUID,
        **fields: Any,
    ) -> RuntimeBudget:
        row = self.get_budget(budget_id)
        if not row:
            raise LookupError("Budget not found")
        self._normalize_window_fields(fields, current=row)
        if "currency_code" in fields and fields["currency_code"] is not None:
            code, state = _validate_currency(
                metric=row.metric,
                currency_code=fields["currency_code"],
                enforcement_mode=fields.get("enforcement_mode") or row.enforcement_mode,
                strict_mandatory=True,
            )
            fields["currency_code"] = code
            fields["currency_state"] = state
        elif (
            fields.get("enforcement_mode") == BudgetEnforcementMode.MANDATORY.value
            and row.metric in FINANCIAL_METRICS
            and not row.currency_code
        ):
            # Hardening a financial rule to MANDATORY needs a declared currency.
            # Unrelated edits to legacy rules stay allowed (no silent downgrade).
            raise ValueError(
                "BUDGET_CURRENCY_REQUIRED: a mandatory financial budget needs an "
                "explicit ISO 4217 currency_code"
            )
        for key, value in fields.items():
            if value is not None or key in (
                "tool_name",
                "tool_id",
                "scope_id",
                "amount_parameter_path",
                "calendar_unit",
                "timezone",
                "warning_thresholds",
                "approval_role",
                "approval_ttl_seconds",
                "max_allowed_overage",
            ):
                setattr(row, key, value)
        self._db.flush()
        self._invalidate_budget_cache("budget_updated")
        return row

    def list_checks(
        self,
        budget_id: UUID,
        *,
        status: str | None = None,
        triggers_only: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        """Return serialized budget evaluation logs for one budget."""
        budget = self.get_budget(budget_id)
        if not budget:
            raise LookupError("Budget not found")

        q = self._db.query(RuntimeBudgetCheck).filter(
            RuntimeBudgetCheck.budget_id == budget_id
        )
        if status:
            q = q.filter(RuntimeBudgetCheck.status == status)
        elif triggers_only:
            q = q.filter(
                RuntimeBudgetCheck.status.in_(
                    [BudgetStatus.WARNING.value, BudgetStatus.EXCEEDED.value]
                )
            )

        total = q.count()
        rows = (
            q.order_by(RuntimeBudgetCheck.created_at.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )

        trajectory_ids = [r.trajectory_id for r in rows if r.trajectory_id]
        trajectories: dict[UUID, RuntimeTrajectory] = {}
        if trajectory_ids:
            for traj in (
                self._db.query(RuntimeTrajectory)
                .filter(RuntimeTrajectory.id.in_(trajectory_ids))
                .all()
            ):
                trajectories[traj.id] = traj

        system_ids: set[UUID] = set()
        agent_ids: set[UUID] = set()
        for row in rows:
            traj = trajectories.get(row.trajectory_id) if row.trajectory_id else None
            system_id = row.ai_system_id or (traj.ai_system_id if traj else None)
            agent_id = row.agent_id or (traj.agent_id if traj else None)
            if system_id:
                system_ids.add(system_id)
            if agent_id:
                agent_ids.add(agent_id)

        systems: dict[UUID, AISystem] = {}
        if system_ids:
            systems = {
                system.id: system
                for system in self._db.query(AISystem)
                .filter(AISystem.id.in_(system_ids))
                .all()
            }
        agents: dict[UUID, Agent] = {}
        if agent_ids:
            agents = {
                agent.id: agent
                for agent in self._db.query(Agent).filter(Agent.id.in_(agent_ids)).all()
            }

        economics: dict[str, dict[str, Any]] = {}
        if trajectory_ids:
            from rai_gateway.finops.metering import RuntimeMeteringService

            economics = RuntimeMeteringService(self._db).summarize_trajectories(
                trajectory_ids
            )

        return [
            self._serialize_check(r, trajectories, systems, agents, economics)
            for r in rows
        ], total

    def check_stats_for_budgets(
        self, budget_ids: list[UUID]
    ) -> dict[UUID, dict[str, int]]:
        """Aggregate check counts keyed by budget id."""
        if not budget_ids:
            return {}
        rows = (
            self._db.query(
                RuntimeBudgetCheck.budget_id,
                RuntimeBudgetCheck.status,
                func.count(RuntimeBudgetCheck.id),
            )
            .filter(RuntimeBudgetCheck.budget_id.in_(budget_ids))
            .group_by(RuntimeBudgetCheck.budget_id, RuntimeBudgetCheck.status)
            .all()
        )
        out: dict[UUID, dict[str, int]] = {
            bid: {
                "check_count": 0,
                "trigger_count": 0,
                "warning_count": 0,
                "exceeded_count": 0,
            }
            for bid in budget_ids
        }
        for budget_id, status, count in rows:
            stats = out.setdefault(
                budget_id,
                {
                    "check_count": 0,
                    "trigger_count": 0,
                    "warning_count": 0,
                    "exceeded_count": 0,
                },
            )
            n = int(count)
            stats["check_count"] += n
            if status == BudgetStatus.WARNING.value:
                stats["warning_count"] += n
                stats["trigger_count"] += n
            elif status == BudgetStatus.EXCEEDED.value:
                stats["exceeded_count"] += n
                stats["trigger_count"] += n
        return out

    def _serialize_check(
        self,
        check: RuntimeBudgetCheck,
        trajectories: dict[UUID, RuntimeTrajectory] | None = None,
        systems: dict[UUID, AISystem] | None = None,
        agents: dict[UUID, Agent] | None = None,
        economics: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        traj = None
        if check.trajectory_id and trajectories:
            traj = trajectories.get(check.trajectory_id)
        system_id = check.ai_system_id or (traj.ai_system_id if traj else None)
        agent_id = check.agent_id or (traj.agent_id if traj else None)
        system = systems.get(system_id) if system_id and systems else None
        agent = agents.get(agent_id) if agent_id and agents else None
        econ = (
            economics.get(str(check.trajectory_id))
            if check.trajectory_id and economics
            else None
        )
        return {
            "id": str(check.id),
            "budget_id": str(check.budget_id),
            "ai_system_id": str(system_id) if system_id else None,
            "ai_system_name": system.name if system else None,
            "agent_id": str(agent_id) if agent_id else None,
            "agent_name": agent.name if agent else None,
            "agent_avatar": agent.avatar if agent else None,
            "runtime_identity_id": str(check.runtime_identity_id)
            if check.runtime_identity_id
            else None,
            "trajectory_id": str(check.trajectory_id) if check.trajectory_id else None,
            "conversation_id": traj.conversation_id if traj else None,
            "runtime_conversation_id": str(traj.runtime_conversation_id)
            if traj and traj.runtime_conversation_id
            else None,
            "metric": check.metric,
            "window_seconds": check.window_seconds,
            "usage_before": float(check.usage_before),
            "attempted_increment": float(check.attempted_increment),
            "projected_usage": float(check.projected_usage),
            "limit_value": float(check.limit_value),
            "status": check.status,
            "decision": check.decision,
            "effect": check.effect,
            "economics": econ,
            "created_at": check.created_at.isoformat() if check.created_at else None,
        }

    # --- Evaluation -------------------------------------------------------

    def check_and_consume(
        self,
        *,
        ai_system_id: UUID | None = None,
        runtime_identity_id: UUID | None = None,
        agent_id: UUID | None = None,
        agent_version_id: UUID | None = None,
        delegation_id: UUID | None = None,
        model_resource_id: UUID | None = None,
        mcp_server_id: UUID | None = None,
        tool_name: str | None = None,
        tool_id: UUID | None = None,
        provider: str | None = None,
        model: str | None = None,
        environment: str | None = None,
        parameters: dict[str, Any] | None = None,
        amount: float | None = None,
        token_usage: float | None = None,
        cost: float | None = None,
        currency: str | None = None,
        operation_kind: str | None = None,
        trajectory_id: UUID | None = None,
        idempotency_key: str | None = None,
        finops_usage_reservation_id: UUID | None = None,
        commit_usage: bool = True,
        reserve_cost_token: bool = True,
        logical_operation_id: str | None = None,
        attempt_id: str | None = None,
        request_digest: str | None = None,
        preview: bool = False,
        override: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Concurrency-safe hierarchical budget check for the authorize path.

        ``preview=True`` is a pure read: no window is created or locked, nothing
        is consumed, no check row / threshold event / ledger entry is written.
        ``override`` is the envelope of an APPROVED budget-override approval: it
        relaxes only the budgets it names (same revision and window) up to the
        approved overage cap; every other control still applies.

        Two phases inside the caller's transaction:

        1. *Evaluate* every applicable budget (windows locked in a stable order).
           Nothing is consumed or reserved.
        2. *Admit* only if no budget denies, suspends or holds for approval:
           usage is committed / reserved on **all** budgets together. A denial
           therefore never leaves phantom usage on sibling budgets.

        Returns overlay flags: deny, require_approval, suspend, checks[], reservations[].
        """
        ctx = BudgetEvaluationContext(
            ai_system_id=ai_system_id,
            agent_id=agent_id,
            agent_version_id=agent_version_id,
            runtime_identity_id=runtime_identity_id,
            delegation_id=delegation_id,
            model_resource_id=model_resource_id,
            mcp_server_id=mcp_server_id,
            tool_id=tool_id,
            provider=provider,
            model=model,
            environment=environment,
            tool_name=tool_name,
        )
        op_kind = self._infer_operation_kind(
            operation_kind,
            tool_id=tool_id,
            tool_name=tool_name,
            model=model,
            model_resource_id=model_resource_id,
        )
        from rai_gateway.core.tenant_scope import session_tenant_id
        from rai_gateway.provider_gateway.production.domain import PolicyCacheNamespace
        from rai_gateway.provider_gateway.production.policy_cache import (
            shared_policy_cache,
        )

        tid = session_tenant_id(self._db)
        budget_cache_key = (
            f"{ai_system_id}:{agent_id}:{agent_version_id}:{runtime_identity_id}"
            f":{delegation_id}:{tool_id}:{model_resource_id}:{provider}:{model}"
        )
        if not preview:
            cached_budgets = shared_policy_cache.get(
                PolicyCacheNamespace.BUDGET_RULES, budget_cache_key, tenant_id=tid
            )
            if cached_budgets is not None and cached_budgets.payload.get("empty"):
                if logical_operation_id:
                    self._assert_no_digest_conflict(
                        logical_operation_id, request_digest
                    )
                return {
                    "deny": False,
                    "deny_reason": None,
                    "require_approval": False,
                    "suspend": False,
                    "monitor": False,
                    "dominant_effect": "ALLOW",
                    "warnings": 0,
                    "exceeded": 0,
                    "checks": [],
                    "reservations": [],
                    "override_applied": False,
                    "override_budget_ids": [],
                    "override_envelope": None,
                }
        # Stable lock order across concurrent callers (prevents deadlocks).
        budgets = sorted(
            resolve_applicable_budgets(self._db, ctx), key=lambda b: str(b.id)
        )
        if not budgets and not preview:
            shared_policy_cache.put(
                PolicyCacheNamespace.BUDGET_RULES,
                budget_cache_key,
                {"empty": True},
                ttl_seconds=30.0,
                tenant_id=tid,
            )
        if logical_operation_id and not preview:
            self._assert_no_digest_conflict(logical_operation_id, request_digest)
        attempt = attempt_id or "1"
        envelope_items: list[dict[str, Any]] = []
        overrides_applied: list[str] = []
        approved_items = {
            str(i.get("budget_id")): i
            for i in ((override or {}).get("budgets") or [])
        }
        preview_checks: list[dict[str, Any]] = []
        checks: list[dict[str, Any]] = []
        planned: list[dict[str, Any]] = []
        deny = False
        deny_reason = None
        require_approval = False
        suspend = False
        monitor = False
        warnings = 0
        exceeded = 0
        effects: list[str] = []

        for budget in budgets:
            if logical_operation_id and not preview:
                prior = self._find_admission(budget.id, logical_operation_id, attempt)
                if prior is not None:
                    # Replay of an already-admitted logical operation: consume
                    # nothing, never re-evaluate against our own earlier usage.
                    checks.append(
                        {
                            "budget_id": str(budget.id),
                            "budget_name": budget.name,
                            "metric": budget.metric,
                            "scope_type": budget.scope_type,
                            "status": BudgetStatus.OK.value,
                            "decision": "ALLOW",
                            "idempotent_replay": True,
                            "reservation": {"id": str(prior.reservation_id)}
                            if prior.reservation_id
                            else None,
                        }
                    )
                    continue
            increment, state, reason = self._measure(
                budget,
                op_kind=op_kind,
                amount=amount,
                token_usage=token_usage,
                cost=cost,
                currency=currency,
                parameters=parameters,
            )
            base = {
                "budget_id": str(budget.id),
                "budget_name": budget.name,
                "metric": budget.metric,
                "scope_type": budget.scope_type,
            }
            if state == BudgetStatus.NOT_APPLICABLE.value:
                checks.append(
                    {
                        **base,
                        "status": BudgetStatus.NOT_APPLICABLE.value,
                        "decision": "SKIP",
                        "reason": f"{budget.metric} not applicable to {op_kind}",
                    }
                )
                continue
            if state == BudgetStatus.UNAVAILABLE.value:
                mode = (
                    budget.enforcement_mode or BudgetEnforcementMode.BEST_EFFORT.value
                )
                if mode == BudgetEnforcementMode.MANDATORY.value:
                    checks.append(
                        {
                            **base,
                            "status": BudgetStatus.UNAVAILABLE.value,
                            "decision": "DENY",
                            "reason": reason,
                        }
                    )
                    deny = True
                    deny_reason = (
                        f"Mandatory budget {reason.removeprefix('BUDGET_').lower()}"
                        f": {budget.name} ({budget.metric})"
                    )
                    effects.append(BudgetEffect.DENY.value)
                else:
                    checks.append(
                        {
                            **base,
                            "status": BudgetStatus.UNAVAILABLE.value,
                            "decision": "SKIP",
                            "reason": reason,
                        }
                    )
                continue

            result = self._evaluate_one(
                budget, ctx=ctx, increment=increment, preview=preview
            )
            planned.append(result)
            status = result["status"]
            if status == BudgetStatus.WARNING.value:
                warnings += 1
            if status == BudgetStatus.EXCEEDED.value:
                exceeded += 1
                effect = budget.effect_on_exceed
                effects.append(effect)
                if effect == BudgetEffect.REQUIRE_APPROVAL.value:
                    entry = self._override_entry(budget, result)
                    granted = approved_items.get(str(budget.id))
                    if granted is not None and self._override_covers(
                        granted, entry
                    ):
                        # Approved overage: counted in full, flagged, never silent.
                        result["decision"] = "ALLOW_FLAGGED"
                        result["override_approval_id"] = (override or {}).get(
                            "approval_request_id"
                        )
                        overrides_applied.append(str(budget.id))
                    else:
                        require_approval = True
                        envelope_items.append(entry)
                elif effect == BudgetEffect.SUSPEND_RUNTIME_IDENTITY.value:
                    suspend = True
                    deny = True
                    deny_reason = f"Budget exceeded — suspending runtime: {budget.name}"
                elif effect == BudgetEffect.MONITOR.value:
                    monitor = True
                else:  # DENY and any unknown effect fail closed
                    deny = True
                    deny_reason = (
                        f"Budget exceeded: {budget.name} "
                        f"({float(result['projected_usage'])}/{float(result['limit_value'])} "
                        f"{budget.metric} / {budget.window_seconds}s)"
                    )

        # Admission: all-or-none. Hold/deny/suspend consume nothing.
        admit = not (deny or suspend or require_approval)
        reservations: list[dict[str, Any]] = []
        for item in planned:
            if preview:
                preview_checks.append(self._preview_check(item))
                continue
            payload = self._apply_one(
                item,
                ctx=ctx,
                admit=admit,
                trajectory_id=trajectory_id,
                commit_usage=commit_usage,
                reserve=reserve_cost_token and commit_usage,
                idempotency_key=idempotency_key,
                finops_usage_reservation_id=finops_usage_reservation_id,
                logical_operation_id=logical_operation_id,
                attempt_id=attempt,
                request_digest=request_digest,
            )
            checks.append(payload)
            if payload.get("reservation"):
                reservations.append(payload["reservation"])
        checks.extend(preview_checks)

        dominant = None
        for effect in BUDGET_EFFECT_PRECEDENCE:
            if effect in effects:
                dominant = effect
                break

        return {
            "deny": deny,
            "deny_reason": deny_reason,
            "require_approval": require_approval,
            "suspend": suspend,
            "monitor": monitor,
            "warnings": warnings,
            "exceeded": exceeded,
            "checks": checks,
            "reservations": reservations,
            "dominant_effect": dominant,
            "applicable_budget_count": len(budgets),
            "operation_kind": op_kind,
            "preview": preview,
            "override_envelope": {"budgets": envelope_items}
            if require_approval and envelope_items
            else None,
            "override_applied": bool(overrides_applied) and admit,
            "override_budget_ids": overrides_applied,
        }

    # ------------------------------------------------------------------ override
    @staticmethod
    def budget_revision(budget: RuntimeBudget) -> str:
        return budget.updated_at.isoformat() if budget.updated_at else "0"

    def _override_entry(self, budget: RuntimeBudget, item: dict[str, Any]) -> dict[str, Any]:
        limit = item["limit"]
        projected = item["projected"]
        exceeded_by = max(_ZERO, projected - limit)
        cap = (
            Decimal(budget.max_allowed_overage)
            if budget.max_allowed_overage is not None
            else exceeded_by
        )
        return {
            "budget_id": str(budget.id),
            "budget_name": budget.name,
            "revision": self.budget_revision(budget),
            "window_key": item["window_key"],
            "metric": budget.metric,
            "used": str(item["usage_before"]),
            "reserved": str(item["reserved_before"]),
            "increment": str(item["increment"]),
            "projected": str(projected),
            "limit": str(limit),
            "currency": budget.currency_code,
            "exceeded_by": str(exceeded_by),
            "max_allowed_overage": str(cap),
            "approval_role": budget.approval_role,
            "approval_ttl_seconds": budget.approval_ttl_seconds,
        }

    @staticmethod
    def _override_covers(granted: dict[str, Any], current: dict[str, Any]) -> bool:
        """An approval covers this evaluation only for the same budget revision and
        window, and only while the overage stays within the approved cap."""
        try:
            return (
                granted.get("revision") == current["revision"]
                and granted.get("window_key") == current["window_key"]
                and Decimal(current["exceeded_by"])
                <= Decimal(str(granted.get("max_allowed_overage")))
            )
        except Exception:
            return False

    def _preview_check(self, item: dict[str, Any]) -> dict[str, Any]:
        budget: RuntimeBudget = item["budget"]
        limit: Decimal = item["limit"]
        used = item["usage_before"]
        reserved = item["reserved_before"]
        pct = float((item["projected"] / limit) * 100) if limit else None
        crossed = [
            t for t in self.effective_thresholds(budget) if pct is not None and pct >= t
        ]
        return {
            "budget_id": str(budget.id),
            "budget_name": budget.name,
            "metric": budget.metric,
            "scope_type": budget.scope_type,
            "scope_id": item["scope_id"],
            "status": item["status"],
            "decision": item["decision"],
            "effect_on_exceed": budget.effect_on_exceed,
            "enforcement_mode": budget.enforcement_mode,
            "used": float(used),
            "reserved": float(reserved),
            "attempted_increment": float(item["increment"]),
            "projected_usage": float(item["projected"]),
            "limit_value": float(limit),
            "headroom": float(limit - used - reserved),
            "headroom_after": float(limit - item["projected"]),
            "percent_after": pct,
            "thresholds_crossed": crossed,
            "currency_code": budget.currency_code,
            "window_key": item["window_key"],
        }

    @staticmethod
    def _infer_operation_kind(
        explicit: str | None,
        *,
        tool_id: UUID | None,
        tool_name: str | None,
        model: str | None,
        model_resource_id: UUID | None,
    ) -> str:
        if explicit:
            try:
                return BudgetOperationKind(str(explicit).upper()).value
            except ValueError as exc:
                raise ValueError(f"Unknown operation_kind: {explicit}") from exc
        if tool_id or tool_name:
            return BudgetOperationKind.TOOL_CALL.value
        if model or model_resource_id:
            return BudgetOperationKind.MODEL_CALL.value
        return BudgetOperationKind.OTHER_GOVERNED.value

    def effective_budgets(self, ctx: BudgetEvaluationContext) -> list[dict[str, Any]]:
        """Serialize all budgets that would apply to a context (for UX)."""
        budgets = resolve_applicable_budgets(self._db, ctx)
        return [self.serialize_budget(b) for b in budgets]

    # --- Ledger -----------------------------------------------------------

    def _ledger(
        self,
        budget: RuntimeBudget,
        window: RuntimeBudgetWindow,
        entry_type: str,
        *,
        usage_delta: Decimal = _ZERO,
        reserved_delta: Decimal = _ZERO,
        reservation: RuntimeBudgetReservation | None = None,
        logical_operation_id: str | None = None,
        attempt_id: str | None = None,
        request_digest: str | None = None,
        terminal: bool = False,
        trajectory_id: UUID | None = None,
        metering_span_id: UUID | None = None,
        enforcement_receipt_id: UUID | None = None,
        actor: str | None = None,
        reason: str | None = None,
        occurred_at: datetime | None = None,
    ) -> RuntimeBudgetLedgerEntry:
        entry = RuntimeBudgetLedgerEntry(
            budget_id=budget.id,
            budget_window_id=window.id,
            scope_id=window.scope_id,
            reservation_id=reservation.id if reservation else None,
            entry_type=entry_type,
            metric=budget.metric,
            currency_code=budget.currency_code,
            usage_delta=usage_delta,
            reserved_delta=reserved_delta,
            logical_operation_id=logical_operation_id,
            attempt_id=attempt_id,
            request_digest=request_digest,
            terminal_for_reservation_id=reservation.id
            if (terminal and reservation)
            else None,
            trajectory_id=trajectory_id,
            metering_span_id=metering_span_id,
            enforcement_receipt_id=enforcement_receipt_id,
            actor=actor,
            reason=reason,
            occurred_at=occurred_at or self._now(),
        )
        self._db.add(entry)
        self._db.flush()
        return entry

    def _find_admission(
        self, budget_id: UUID, logical_operation_id: str, attempt_id: str
    ) -> RuntimeBudgetLedgerEntry | None:
        return (
            self._db.query(RuntimeBudgetLedgerEntry)
            .filter(
                RuntimeBudgetLedgerEntry.budget_id == budget_id,
                RuntimeBudgetLedgerEntry.logical_operation_id == logical_operation_id,
                RuntimeBudgetLedgerEntry.attempt_id == attempt_id,
                RuntimeBudgetLedgerEntry.entry_type.in_(("RESERVE", "COMMIT")),
            )
            .first()
        )

    def _assert_no_digest_conflict(
        self, logical_operation_id: str, request_digest: str | None
    ) -> None:
        """Same logical operation with a different action digest is rejected."""
        if not request_digest:
            return
        prior = (
            self._db.query(RuntimeBudgetLedgerEntry.request_digest)
            .filter(
                RuntimeBudgetLedgerEntry.logical_operation_id == logical_operation_id,
                RuntimeBudgetLedgerEntry.request_digest.isnot(None),
            )
            .first()
        )
        if prior and prior[0] != request_digest:
            raise BudgetIdempotencyConflict(
                "BUDGET_IDEMPOTENCY_CONFLICT: logical operation "
                f"{logical_operation_id} was already admitted for a different action"
            )

    def verify_window(self, window_id: UUID) -> dict[str, Any]:
        """Re-derive a window's counters from the ledger and compare."""
        window = self._db.query(RuntimeBudgetWindow).get(window_id)
        if window is None:
            raise LookupError("Budget window not found")
        usage, reserved = (
            self._db.query(
                func.coalesce(func.sum(RuntimeBudgetLedgerEntry.usage_delta), 0),
                func.coalesce(func.sum(RuntimeBudgetLedgerEntry.reserved_delta), 0),
            )
            .filter(RuntimeBudgetLedgerEntry.budget_window_id == window_id)
            .one()
        )
        usage, reserved = Decimal(usage), Decimal(reserved)
        return {
            "window_id": str(window_id),
            "ledger_usage": float(usage),
            "ledger_reserved": float(reserved),
            "window_usage": float(window.usage_value or 0),
            "window_reserved": float(window.reserved_value or 0),
            "consistent": usage == (window.usage_value or _ZERO)
            and reserved == (window.reserved_value or _ZERO),
        }

    def list_ledger(
        self, budget_id: UUID, *, limit: int = 100, offset: int = 0
    ) -> tuple[list[dict[str, Any]], int]:
        q = self._db.query(RuntimeBudgetLedgerEntry).filter(
            RuntimeBudgetLedgerEntry.budget_id == budget_id
        )
        total = q.count()
        rows = (
            q.order_by(RuntimeBudgetLedgerEntry.occurred_at.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )
        return [
            {
                "id": str(r.id),
                "entry_type": r.entry_type,
                "metric": r.metric,
                "currency_code": r.currency_code,
                "scope_id": r.scope_id,
                "window_id": str(r.budget_window_id),
                "reservation_id": str(r.reservation_id) if r.reservation_id else None,
                "usage_delta": str(r.usage_delta),
                "reserved_delta": str(r.reserved_delta),
                "logical_operation_id": r.logical_operation_id,
                "attempt_id": r.attempt_id,
                "trajectory_id": str(r.trajectory_id) if r.trajectory_id else None,
                "metering_span_id": str(r.metering_span_id)
                if r.metering_span_id
                else None,
                "actor": r.actor,
                "reason": r.reason,
                "occurred_at": r.occurred_at.isoformat() if r.occurred_at else None,
            }
            for r in rows
        ], total

    # --- Settlement -------------------------------------------------------

    def _open_reservations(
        self,
        *,
        idempotency_key: str | None,
        reservation_ids: list[UUID] | None,
        logical_operation_id: str | None,
        attempt_id: str | None,
        statuses: tuple[str, ...],
    ) -> list[RuntimeBudgetReservation]:
        """Address reservations by id or logical operation (+attempt).

        ``idempotency_key`` is kept only as the legacy alias of the logical
        operation id; a bare call with no address at all is rejected.
        """
        q = self._db.query(RuntimeBudgetReservation).filter(
            RuntimeBudgetReservation.status.in_(statuses)
        )
        if reservation_ids:
            q = q.filter(RuntimeBudgetReservation.id.in_(reservation_ids))
        elif logical_operation_id or idempotency_key:
            q = q.filter(
                RuntimeBudgetReservation.logical_operation_id
                == (logical_operation_id or idempotency_key)
            )
            if attempt_id:
                q = q.filter(RuntimeBudgetReservation.attempt_id == attempt_id)
        else:
            raise ValueError(
                "reservation_ids or logical_operation_id is required to address "
                "reservations"
            )
        # Stable order => stable lock order across workers.
        return q.order_by(RuntimeBudgetReservation.id).with_for_update().all()

    def _lock_window(self, window_id: UUID | None) -> RuntimeBudgetWindow | None:
        if not window_id:
            return None
        return (
            self._db.query(RuntimeBudgetWindow)
            .filter(RuntimeBudgetWindow.id == window_id)
            .with_for_update()
            .first()
        )

    @staticmethod
    def _window_status(
        budget: RuntimeBudget | None, usage: Decimal
    ) -> str | None:
        if budget is None:
            return None
        limit = Decimal(budget.limit_value)
        warning_at = limit * Decimal(str(budget.warning_threshold or 0.8))
        if usage > limit:
            return BudgetStatus.EXCEEDED.value
        if usage >= warning_at:
            return BudgetStatus.WARNING.value
        return BudgetStatus.OK.value

    def _settle_row(
        self,
        row: RuntimeBudgetReservation,
        settled: Decimal,
        *,
        metering_span_id: UUID | None = None,
        enforcement_receipt_id: UUID | None = None,
        actor: str | None = None,
        reason: str | None = None,
    ) -> dict[str, Any]:
        """Settle once: reserved hold -> actual usage, recording variance."""
        now = self._now()
        reserved = Decimal(row.reserved_value or 0)
        delta = settled - reserved
        window = self._lock_window(row.budget_window_id)
        budget = self.get_budget(row.budget_id)
        if window and budget:
            window.reserved_value = max(_ZERO, Decimal(window.reserved_value or 0) - reserved)
            window.usage_value = Decimal(window.usage_value or 0) + settled
            row.status = BudgetReservationStatus.SETTLED.value
            row.settled_value = settled
            row.delta_value = delta
            row.settled_at = now
            self._ledger(
                budget,
                window,
                "SETTLE",
                usage_delta=settled,
                reserved_delta=-reserved,
                reservation=row,
                logical_operation_id=row.logical_operation_id,
                attempt_id=row.attempt_id,
                terminal=True,
                trajectory_id=row.trajectory_id,
                metering_span_id=metering_span_id,
                enforcement_receipt_id=enforcement_receipt_id,
                actor=actor,
                reason=reason,
                # Bind to the original event: a late report stays in (or ages out
                # with) the window the action actually belongs to.
                occurred_at=row.created_at or now,
            )
            window.status = self._window_status(
                budget, self._effective_usage(budget, window, now)
            )
        else:  # orphaned row: still close it, never leave it counting forever
            row.status = BudgetReservationStatus.SETTLED.value
            row.settled_value = settled
            row.delta_value = delta
            row.settled_at = now
        return {
            "reservation_id": str(row.id),
            "status": BudgetReservationStatus.SETTLED.value,
            "reserved_value": float(reserved),
            "settled_value": float(settled),
            "delta_value": float(delta),
            "overrun": bool(delta > 0),
            "metering_span_id": str(metering_span_id) if metering_span_id else None,
        }

    def reconcile_reservations(
        self,
        *,
        idempotency_key: str | None = None,
        reservation_ids: list[UUID] | None = None,
        logical_operation_id: str | None = None,
        attempt_id: str | None = None,
        settled_cost: Any = None,
        settled_tokens: Any = None,
        metering_span_id: UUID | None = None,
        enforcement_receipt_id: UUID | None = None,
    ) -> list[dict[str, Any]]:
        """Settle COST/TOKEN reservations against actual metered values.

        Exactly once per reservation: a settled/released row is never selected
        again, and a unique ledger constraint backs that up at the DB level.
        """
        rows = self._open_reservations(
            idempotency_key=idempotency_key,
            reservation_ids=reservation_ids,
            logical_operation_id=logical_operation_id,
            attempt_id=attempt_id,
            statuses=_OPEN_RESERVATION_STATUSES,
        )
        results: list[dict[str, Any]] = []
        for row in rows:
            if row.metric == BudgetMetric.COST.value:
                settled = parse_measurement(settled_cost)
            elif row.metric == BudgetMetric.TOKEN_USAGE.value:
                settled = parse_measurement(settled_tokens)
            else:
                settled = None
            if settled is None:
                # Dispatched but no actual measurement: never release as if
                # nothing happened. Keep counting the reserved value
                # (conservative) until settled or corrected by an audited action.
                already_pending = (
                    row.status == BudgetReservationStatus.PENDING_RECONCILIATION.value
                )
                row.status = BudgetReservationStatus.PENDING_RECONCILIATION.value
                if not already_pending:
                    window = self._lock_window(row.budget_window_id)
                    budget = self.get_budget(row.budget_id)
                    if window and budget:
                        self._ledger(
                            budget,
                            window,
                            "PENDING",
                            reservation=row,
                            trajectory_id=row.trajectory_id,
                            reason="actual measurement unavailable",
                        )
                results.append(
                    {
                        "reservation_id": str(row.id),
                        "status": BudgetReservationStatus.PENDING_RECONCILIATION.value,
                        "reserved_value": float(row.reserved_value or 0),
                        "reason": "unavailable_metered",
                    }
                )
                continue
            results.append(
                self._settle_row(
                    row,
                    settled,
                    metering_span_id=metering_span_id,
                    enforcement_receipt_id=enforcement_receipt_id,
                )
            )
        self._db.flush()
        return results

    def correct_pending_reservation(
        self,
        reservation_id: UUID,
        *,
        actual_value: Any,
        actor: str,
        reason: str,
    ) -> dict[str, Any]:
        """Audited manual resolution of a PENDING_RECONCILIATION reservation."""
        if not actor or not reason:
            raise ValueError("actor and reason are required for a correction")
        value = parse_measurement(actual_value)
        if value is None:
            raise ValueError("actual_value must be a finite, non-negative number")
        rows = self._open_reservations(
            idempotency_key=None,
            reservation_ids=[reservation_id],
            logical_operation_id=None,
            attempt_id=None,
            statuses=(BudgetReservationStatus.PENDING_RECONCILIATION.value,),
        )
        if not rows:
            raise LookupError("No pending reservation with that id")
        out = self._settle_row(rows[0], value, actor=actor, reason=reason)
        self._db.flush()
        return out

    def expire_stale_reservations(
        self, *, now: datetime | None = None, limit: int = 500
    ) -> list[dict[str, Any]]:
        """Move holds past their TTL to PENDING_RECONCILIATION (never silently freed).

        We cannot prove from a bare hold that the action never dispatched, so the
        reserved value keeps counting (conservative) and the hold is surfaced for
        an audited correction (``correct_pending_reservation``). Safe to run from
        several workers at once: rows are claimed with ``SKIP LOCKED``.
        """
        now = now or self._now()
        rows = (
            self._db.query(RuntimeBudgetReservation)
            .filter(
                RuntimeBudgetReservation.status
                == BudgetReservationStatus.RESERVED.value,
                RuntimeBudgetReservation.expires_at.isnot(None),
                RuntimeBudgetReservation.expires_at < now,
            )
            .order_by(RuntimeBudgetReservation.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
            .all()
        )
        out: list[dict[str, Any]] = []
        for row in rows:
            row.status = BudgetReservationStatus.PENDING_RECONCILIATION.value
            window = self._lock_window(row.budget_window_id)
            budget = self.get_budget(row.budget_id)
            if window and budget:
                self._ledger(
                    budget,
                    window,
                    "PENDING",
                    reservation=row,
                    trajectory_id=row.trajectory_id,
                    reason="hold expired without settlement",
                )
            out.append(
                {
                    "reservation_id": str(row.id),
                    "status": row.status,
                    "reserved_value": float(row.reserved_value or 0),
                    "reason": "expired_without_settlement",
                }
            )
        self._db.flush()
        return out

    def list_threshold_events(
        self,
        budget_id: UUID,
        *,
        delivery_status: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        q = self._db.query(RuntimeBudgetThresholdEvent).filter(
            RuntimeBudgetThresholdEvent.budget_id == budget_id
        )
        if delivery_status:
            q = q.filter(RuntimeBudgetThresholdEvent.delivery_status == delivery_status)
        total = q.count()
        rows = (
            q.order_by(RuntimeBudgetThresholdEvent.created_at.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )
        return [
            {
                "id": str(r.id),
                "event_kind": r.event_kind,
                "threshold_pct": r.threshold_pct,
                "pressure_pct": r.pressure_pct,
                "at_capacity": r.event_kind == "THRESHOLD" and r.threshold_pct >= 100,
                "scope_id": r.scope_id,
                "window_key": r.window_key,
                "used": float(r.used),
                "reserved": float(r.reserved),
                "limit_value": float(r.limit_value),
                "metric": r.metric,
                "currency_code": r.currency_code,
                "delivery_status": r.delivery_status,
                "delivery_attempts": r.delivery_attempts,
                "delivery_error": r.delivery_error,
                "created_at": r.created_at.isoformat() if r.created_at else None,
                "delivered_at": r.delivered_at.isoformat() if r.delivered_at else None,
                "rearmed_at": r.rearmed_at.isoformat() if r.rearmed_at else None,
            }
            for r in rows
        ], total

    def list_reservations(
        self,
        *,
        status: str | None = None,
        budget_id: UUID | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        q = self._db.query(RuntimeBudgetReservation)
        if status:
            q = q.filter(RuntimeBudgetReservation.status == status)
        if budget_id:
            q = q.filter(RuntimeBudgetReservation.budget_id == budget_id)
        total = q.count()
        rows = (
            q.order_by(RuntimeBudgetReservation.created_at.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )
        return [
            {
                "id": str(r.id),
                "budget_id": str(r.budget_id),
                "metric": r.metric,
                "status": r.status,
                "reserved_value": str(r.reserved_value),
                "settled_value": str(r.settled_value)
                if r.settled_value is not None
                else None,
                "delta_value": str(r.delta_value) if r.delta_value is not None else None,
                "logical_operation_id": r.logical_operation_id,
                "attempt_id": r.attempt_id,
                "trajectory_id": str(r.trajectory_id) if r.trajectory_id else None,
                "created_at": r.created_at.isoformat() if r.created_at else None,
                "expires_at": r.expires_at.isoformat() if r.expires_at else None,
                "settled_at": r.settled_at.isoformat() if r.settled_at else None,
            }
            for r in rows
        ], total

    def release_reservations(
        self,
        *,
        idempotency_key: str | None = None,
        reservation_ids: list[UUID] | None = None,
        logical_operation_id: str | None = None,
        attempt_id: str | None = None,
        reason: str | None = None,
    ) -> int:
        """Release holds that were never dispatched. Dispatched/pending holds are
        not releasable: they settle or are corrected, never silently dropped."""
        rows = self._open_reservations(
            idempotency_key=idempotency_key,
            reservation_ids=reservation_ids,
            logical_operation_id=logical_operation_id,
            attempt_id=attempt_id,
            statuses=(BudgetReservationStatus.RESERVED.value,),
        )
        for row in rows:
            self._release_one_reservation(row, reason=reason)
        self._db.flush()
        return len(rows)

    def _release_one_reservation(
        self, row: RuntimeBudgetReservation, *, reason: str | None = None
    ) -> None:
        reserved = Decimal(row.reserved_value or 0)
        window = self._lock_window(row.budget_window_id)
        budget = self.get_budget(row.budget_id)
        if window:
            window.reserved_value = max(
                _ZERO, Decimal(window.reserved_value or 0) - reserved
            )
            if budget:
                self._ledger(
                    budget,
                    window,
                    "RELEASE",
                    reserved_delta=-reserved,
                    reservation=row,
                    logical_operation_id=row.logical_operation_id,
                    attempt_id=row.attempt_id,
                    terminal=True,
                    trajectory_id=row.trajectory_id,
                    reason=reason,
                )
        row.status = BudgetReservationStatus.RELEASED.value
        row.settled_at = self._now()

    def _budget_applies(
        self,
        budget: RuntimeBudget,
        *,
        runtime_identity_id: UUID | None,
        agent_version_id: UUID | None,
        tool_name: str | None,
        tool_id: UUID | None,
    ) -> bool:
        # Kept for backward-compatible call sites; prefer resolve_applicable_budgets.
        if budget.tool_name and tool_name and budget.tool_name != tool_name:
            return False
        if budget.tool_id and tool_id and budget.tool_id != tool_id:
            return False
        if budget.tool_name and not tool_name:
            return False
        if budget.scope_type == RiskScopeType.RUNTIME_IDENTITY.value:
            if budget.scope_id and runtime_identity_id:
                return str(runtime_identity_id) == budget.scope_id
            return runtime_identity_id is not None
        if budget.scope_type == RiskScopeType.AGENT_VERSION.value:
            if budget.scope_id and agent_version_id:
                return str(agent_version_id) == budget.scope_id
            return agent_version_id is not None
        if budget.scope_type in {
            RiskScopeType.AI_SYSTEM.value,
            RiskScopeType.ORGANIZATION.value,
            RiskScopeType.AGENT.value,
            RiskScopeType.DELEGATION.value,
            RiskScopeType.MODEL.value,
            RiskScopeType.MCP_SERVER.value,
            RiskScopeType.TOOL.value,
        }:
            return True
        return True

    def _measure(
        self,
        budget: RuntimeBudget,
        *,
        op_kind: str,
        amount: Any,
        token_usage: Any,
        cost: Any,
        currency: str | None,
        parameters: dict[str, Any] | None,
    ) -> tuple[Decimal, str | None, str | None]:
        """Return (increment, state, reason).

        state is None when measured; otherwise NOT_APPLICABLE (metric irrelevant
        for this operation) or UNAVAILABLE (relevant but not measurable). A known
        zero is a valid measurement and is never confused with either.
        """
        metric = budget.metric
        na = (_ZERO, BudgetStatus.NOT_APPLICABLE.value, None)
        unavailable = (
            _ZERO,
            BudgetStatus.UNAVAILABLE.value,
            "BUDGET_MEASUREMENT_UNAVAILABLE",
        )
        is_tool = op_kind == BudgetOperationKind.TOOL_CALL.value
        one = Decimal(1)
        if metric == BudgetMetric.ACTION_COUNT.value:
            return one, None, None
        if metric == BudgetMetric.TOOL_COUNT.value:
            return (one, None, None) if is_tool else na
        if metric not in (
            BudgetMetric.AMOUNT.value,
            BudgetMetric.TOKEN_USAGE.value,
            BudgetMetric.COST.value,
        ):
            return one, None, None

        if metric == BudgetMetric.AMOUNT.value:
            raw = amount
            if raw is None and budget.amount_parameter_path and parameters:
                raw = _nested_get(parameters, budget.amount_parameter_path)
        elif metric == BudgetMetric.TOKEN_USAGE.value:
            raw = token_usage
        else:
            raw = cost
        value = parse_measurement(raw)
        if value is None:
            if raw is None and is_tool and metric == BudgetMetric.TOKEN_USAGE.value:
                # Tool calls consume no model tokens: irrelevant, not unmeasurable.
                # COST stays unavailable-when-missing so a tool-side cost cannot
                # silently bypass a mandatory cost budget.
                return na
            return unavailable

        if metric in FINANCIAL_METRICS and budget.currency_code:
            incoming = currency
            if budget.currency_parameter_path:
                incoming = _nested_get(parameters or {}, budget.currency_parameter_path)
                if incoming is None:
                    return unavailable
            if incoming is not None:
                if normalize_currency_code(incoming) != budget.currency_code:
                    return (
                        _ZERO,
                        BudgetStatus.UNAVAILABLE.value,
                        "BUDGET_CURRENCY_MISMATCH",
                    )
        return value, None, None

    def _scope_for_budget(
        self,
        budget: RuntimeBudget,
        *,
        runtime_identity_id: UUID | None,
        agent_version_id: UUID | None,
    ) -> tuple[str, str]:
        ctx = BudgetEvaluationContext(
            ai_system_id=budget.ai_system_id,
            agent_version_id=agent_version_id,
            runtime_identity_id=runtime_identity_id,
        )
        return resolve_matched_scope_id(budget, ctx)

    # --- Windows & thresholds --------------------------------------------

    def _bounds(self, budget: RuntimeBudget, now: datetime) -> tuple[datetime, datetime]:
        return window_bounds(
            budget.window_type,
            now,
            window_seconds=budget.window_seconds,
            calendar_unit=budget.calendar_unit,
            timezone_name=budget.timezone,
        )

    def _effective_usage(
        self, budget: RuntimeBudget, window: RuntimeBudgetWindow, now: datetime
    ) -> Decimal:
        """Usage that counts against the limit *right now*.

        FIXED / CALENDAR / LIFETIME: the window counter. ROLLING: the sum of
        ledger usage inside ``(now - span, now]`` for this scope. Settlements are
        stamped with the original event time, so late settlement ages out with
        the event it belongs to rather than the moment it was reported.
        """
        if budget.window_type != BudgetWindowType.ROLLING.value:
            return Decimal(window.usage_value or 0)
        cutoff = now - timedelta(seconds=budget.window_seconds)
        total = (
            self._db.query(
                func.coalesce(func.sum(RuntimeBudgetLedgerEntry.usage_delta), 0)
            )
            .filter(
                RuntimeBudgetLedgerEntry.budget_id == budget.id,
                RuntimeBudgetLedgerEntry.scope_id == window.scope_id,
                RuntimeBudgetLedgerEntry.occurred_at > cutoff,
                RuntimeBudgetLedgerEntry.occurred_at <= now,
            )
            .scalar()
        )
        return max(_ZERO, Decimal(total))

    def next_release_at(
        self, budget: RuntimeBudget, scope_id: str | None = None, now: datetime | None = None
    ) -> datetime | None:
        """ROLLING only: when the oldest counted usage ages out (capacity returns)."""
        if budget.window_type != BudgetWindowType.ROLLING.value:
            return None
        now = now or self._now()
        q = self._db.query(func.min(RuntimeBudgetLedgerEntry.occurred_at)).filter(
            RuntimeBudgetLedgerEntry.budget_id == budget.id,
            RuntimeBudgetLedgerEntry.usage_delta > 0,
            RuntimeBudgetLedgerEntry.occurred_at > now - timedelta(seconds=budget.window_seconds),
        )
        if scope_id is not None:
            q = q.filter(RuntimeBudgetLedgerEntry.scope_id == scope_id)
        oldest = q.scalar()
        return oldest + timedelta(seconds=budget.window_seconds) if oldest else None

    @staticmethod
    def effective_thresholds(budget: RuntimeBudget) -> list[float]:
        """Configured percentages, or the legacy single threshold as a percentage."""
        if budget.warning_thresholds:
            return [float(t) for t in budget.warning_thresholds]
        return [round(float(budget.warning_threshold or 0.8) * 100, 6)]

    def _rearm_events(
        self, budget: RuntimeBudget, window: RuntimeBudgetWindow, now: datetime
    ) -> None:
        """Rolling/lifetime pools never reset, so a notified threshold re-arms once
        pressure falls below it by the hysteresis margin (no per-request spam)."""
        if budget.window_type not in (
            BudgetWindowType.ROLLING.value,
            BudgetWindowType.LIFETIME.value,
        ):
            return
        active = (
            self._db.query(RuntimeBudgetThresholdEvent)
            .filter(
                RuntimeBudgetThresholdEvent.budget_id == budget.id,
                RuntimeBudgetThresholdEvent.scope_id == window.scope_id,
                RuntimeBudgetThresholdEvent.rearmed_at.is_(None),
            )
            .all()
        )
        if not active:
            return
        limit = Decimal(budget.limit_value)
        if limit <= 0:
            return
        pressure = float(
            (self._effective_usage(budget, window, now) + Decimal(window.reserved_value or 0))
            / limit
            * 100
        )
        for ev in active:
            if pressure < ev.threshold_pct - THRESHOLD_REARM_HYSTERESIS_PCT:
                ev.rearmed_at = now

    def _record_thresholds(
        self,
        budget: RuntimeBudget,
        window: RuntimeBudgetWindow,
        item: dict[str, Any],
        *,
        admitted: bool,
        as_reservation: bool = False,
    ) -> list[dict[str, Any]]:
        """Create at most one event per (window instance, threshold).

        ``THRESHOLD`` fires when pressure (used + reserved) first reaches a
        configured percentage; reaching exactly 100% is at-capacity, not exceeded.
        ``EXCEEDED`` fires once when an attempt goes strictly past the limit,
        whether it is blocked or (MONITOR / approved overage) admitted.
        """
        limit: Decimal = item["limit"]
        if limit <= 0:
            return []
        now: datetime = item["now"]
        base = item["usage_before"] + item["reserved_before"]
        after = base + item["increment"]
        before_pct = float(base / limit * 100)
        after_pct = float((after if admitted else base) / limit * 100)
        key = window_key(budget.window_type, window.window_start)
        wanted: list[tuple[str, float]] = [
            ("THRESHOLD", t)
            for t in self.effective_thresholds(budget)
            if before_pct < t <= after_pct
        ]
        if after > limit:
            wanted.append(("EXCEEDED", 100.0))
        created: list[dict[str, Any]] = []
        for kind, pct in wanted:
            already = (
                self._db.query(RuntimeBudgetThresholdEvent.id)
                .filter(
                    RuntimeBudgetThresholdEvent.budget_id == budget.id,
                    RuntimeBudgetThresholdEvent.scope_id == window.scope_id,
                    RuntimeBudgetThresholdEvent.window_key == key,
                    RuntimeBudgetThresholdEvent.threshold_pct == pct,
                    RuntimeBudgetThresholdEvent.event_kind == kind,
                    RuntimeBudgetThresholdEvent.rearmed_at.is_(None),
                )
                .first()
            )
            if already:
                continue
            event = RuntimeBudgetThresholdEvent(
                budget_id=budget.id,
                budget_window_id=window.id,
                scope_id=window.scope_id,
                window_key=key,
                event_kind=kind,
                threshold_pct=pct,
                pressure_pct=round(
                    float((after if (admitted or kind == "EXCEEDED") else base) / limit * 100),
                    4,
                ),
                # Show where the increment actually landed: a hold is "reserved",
                # not "used", until it settles.
                used=item["usage_before"]
                + (item["increment"] if admitted and not as_reservation else _ZERO),
                reserved=item["reserved_before"]
                + (item["increment"] if admitted and as_reservation else _ZERO),
                limit_value=limit,
                metric=budget.metric,
                currency_code=budget.currency_code,
                created_at=now,
            )
            try:
                with self._db.begin_nested():
                    self._db.add(event)
                    self._db.flush()
            except IntegrityError:
                continue  # another worker recorded it first: exactly one wins
            created.append(
                {
                    "id": str(event.id),
                    "kind": kind,
                    "threshold_pct": pct,
                    "pressure_pct": event.pressure_pct,
                    "at_capacity": kind == "THRESHOLD" and pct >= 100.0,
                }
            )
        return created

    def _evaluate_one(
        self,
        budget: RuntimeBudget,
        *,
        ctx: BudgetEvaluationContext,
        increment: Decimal,
        preview: bool = False,
    ) -> dict[str, Any]:
        """Lock the window and compute the outcome. Consumes nothing."""
        now = self._now()
        window_start, window_end = self._bounds(budget, now)
        scope_type, scope_id = resolve_matched_scope_id(budget, ctx)

        def _locked() -> RuntimeBudgetWindow | None:
            return (
                self._db.query(RuntimeBudgetWindow)
                .filter(
                    RuntimeBudgetWindow.budget_id == budget.id,
                    RuntimeBudgetWindow.window_start == window_start,
                    RuntimeBudgetWindow.scope_id == scope_id,
                )
                .with_for_update()
                .first()
            )

        if preview:
            # Read-only: never create or lock a window. A missing window means
            # zero usage; the transient row is never added to the session.
            window = (
                self._db.query(RuntimeBudgetWindow)
                .filter(
                    RuntimeBudgetWindow.budget_id == budget.id,
                    RuntimeBudgetWindow.window_start == window_start,
                    RuntimeBudgetWindow.scope_id == scope_id,
                )
                .first()
            ) or RuntimeBudgetWindow(
                budget_id=budget.id,
                scope_type=scope_type,
                scope_id=scope_id,
                window_start=window_start,
                window_end=window_end,
                usage_value=_ZERO,
                reserved_value=_ZERO,
                status=BudgetStatus.OK.value,
            )
        else:
            window = _locked()
        if not preview and not window:
            try:
                with self._db.begin_nested():
                    self._db.add(
                        RuntimeBudgetWindow(
                            budget_id=budget.id,
                            ai_system_id=budget.ai_system_id or ctx.ai_system_id,
                            scope_type=scope_type,
                            scope_id=scope_id,
                            window_start=window_start,
                            window_end=window_end,
                            usage_value=_ZERO,
                            reserved_value=_ZERO,
                            status=BudgetStatus.OK.value,
                        )
                    )
                    self._db.flush()
            except Exception:
                pass  # lost the concurrent-create race; re-select below
            window = _locked()
            if not window:
                raise RuntimeError("budget window could not be created or locked")

        if not preview:
            self._rearm_events(budget, window, now)
        # Effective usage: for ROLLING budgets the cumulative counter is ignored and
        # the in-span total is derived from the ledger (events age out one by one).
        usage_before = self._effective_usage(budget, window, now)
        reserved_before = Decimal(window.reserved_value or 0)
        projected = usage_before + reserved_before + increment
        limit = Decimal(budget.limit_value)
        warning_at = limit * Decimal(str(budget.warning_threshold or 0.8))

        if projected > limit:  # == limit is at-capacity, still allowed
            status = BudgetStatus.EXCEEDED.value
            # Threshold exceedance is not the final effect: MONITOR is allowed
            # (and keeps counting); every other effect holds/denies.
            decision = (
                "ALLOW_FLAGGED"
                if budget.effect_on_exceed == BudgetEffect.MONITOR.value
                else "BLOCK"
            )
        elif projected >= warning_at:
            status, decision = BudgetStatus.WARNING.value, "ALLOW"
        else:
            status, decision = BudgetStatus.OK.value, "ALLOW"

        return {
            "budget": budget,
            "window": window,
            "scope_id": scope_id,
            "window_key": f"{window_start.isoformat()}|{scope_id}",
            "increment": increment,
            "now": now,
            "usage_before": usage_before,
            "reserved_before": reserved_before,
            "projected": projected,
            "limit": limit,
            "warning_at": warning_at,
            "status": status,
            "decision": decision,
            "projected_usage": projected,
            "limit_value": limit,
        }

    def _apply_one(
        self,
        item: dict[str, Any],
        *,
        ctx: BudgetEvaluationContext,
        admit: bool,
        trajectory_id: UUID | None,
        commit_usage: bool,
        reserve: bool,
        idempotency_key: str | None,
        finops_usage_reservation_id: UUID | None,
        logical_operation_id: str | None = None,
        attempt_id: str | None = None,
        request_digest: str | None = None,
    ) -> dict[str, Any]:
        """Persist evidence; consume/reserve only when the whole op is admitted.

        Every counter change writes exactly one append-only ledger entry in the
        same transaction.
        """
        budget: RuntimeBudget = item["budget"]
        window: RuntimeBudgetWindow = item["window"]
        increment: Decimal = item["increment"]
        usage_before: Decimal = item["usage_before"]
        reserved_before: Decimal = item["reserved_before"]
        limit: Decimal = item["limit"]
        status = item["status"]
        decision = item["decision"]
        now = self._now()

        use_reserve = reserve and budget.metric in {
            BudgetMetric.COST.value,
            BudgetMetric.TOKEN_USAGE.value,
        }
        reservation_payload = None
        if admit and use_reserve and idempotency_key:
            existing = (
                self._db.query(RuntimeBudgetReservation)
                .filter(
                    RuntimeBudgetReservation.budget_id == budget.id,
                    RuntimeBudgetReservation.idempotency_key == idempotency_key,
                )
                .first()
            )
            if existing:
                reservation_payload = {
                    "id": str(existing.id),
                    "status": existing.status,
                    "reserved_value": float(existing.reserved_value),
                }
            else:
                logical = logical_operation_id or idempotency_key
                attempt = attempt_id or "1"
                window.reserved_value = Decimal(window.reserved_value or 0) + increment
                reservation = RuntimeBudgetReservation(
                    budget_id=budget.id,
                    budget_window_id=window.id,
                    runtime_identity_id=ctx.runtime_identity_id,
                    delegation_id=ctx.delegation_id,
                    trajectory_id=trajectory_id,
                    finops_usage_reservation_id=finops_usage_reservation_id,
                    idempotency_key=idempotency_key,
                    logical_operation_id=logical,
                    attempt_id=attempt,
                    request_digest=request_digest,
                    metric=budget.metric,
                    reserved_value=increment,
                    status=BudgetReservationStatus.RESERVED.value,
                    created_at=now,
                    expires_at=now + timedelta(hours=24),
                )
                self._db.add(reservation)
                self._db.flush()
                self._ledger(
                    budget,
                    window,
                    "RESERVE",
                    reserved_delta=increment,
                    reservation=reservation,
                    logical_operation_id=logical,
                    attempt_id=attempt,
                    request_digest=request_digest,
                    trajectory_id=trajectory_id,
                )
                reservation_payload = {
                    "id": str(reservation.id),
                    "status": reservation.status,
                    "reserved_value": float(reservation.reserved_value),
                }
        elif admit and commit_usage:
            # Counts/amounts (and cost/token without a reservation key) commit
            # now; MONITOR keeps counting past the limit so overrun stays visible.
            window.usage_value = Decimal(window.usage_value or 0) + increment
            window.status = self._window_status(budget, usage_before + increment)
            self._ledger(
                budget,
                window,
                "COMMIT",
                usage_delta=increment,
                logical_operation_id=logical_operation_id,
                attempt_id=attempt_id if logical_operation_id else None,
                request_digest=request_digest,
                trajectory_id=trajectory_id,
            )

        reserved_path = bool(reservation_payload)
        threshold_events = self._record_thresholds(
            budget,
            window,
            item,
            admitted=bool(admit and (reserved_path or commit_usage)),
            as_reservation=reserved_path,
        )

        check = RuntimeBudgetCheck(
            budget_id=budget.id,
            ai_system_id=budget.ai_system_id or ctx.ai_system_id,
            runtime_identity_id=ctx.runtime_identity_id,
            agent_id=ctx.agent_id,
            agent_version_id=ctx.agent_version_id,
            delegation_id=ctx.delegation_id,
            model_resource_id=ctx.model_resource_id,
            tool_id=ctx.tool_id,
            trajectory_id=trajectory_id,
            reservation_id=UUID(reservation_payload["id"])
            if reservation_payload
            else None,
            metric=budget.metric,
            window_seconds=budget.window_seconds,
            usage_before=usage_before,
            attempted_increment=increment,
            projected_usage=item["projected"],
            limit_value=limit,
            status=status,
            decision=decision,
            effect=budget.effect_on_exceed
            if status == BudgetStatus.EXCEEDED.value
            else None,
        )
        self._db.add(check)
        self._db.flush()

        # API payloads stay JSON floats for compatibility; the database holds
        # the exact Decimal truth.
        payload = {
            "budget_id": str(budget.id),
            "budget_name": budget.name,
            "metric": budget.metric,
            "scope_type": budget.scope_type,
            "scope_id": item["scope_id"],
            "status": status,
            "decision": decision,
            "usage_before": float(usage_before),
            "reserved_before": float(reserved_before),
            "attempted_increment": float(increment),
            "projected_usage": float(item["projected"]),
            "limit_value": float(limit),
            "check_id": str(check.id),
            "currency_code": budget.currency_code,
            "currency_state": effective_currency_state(budget),
        }
        if reservation_payload:
            payload["reservation"] = reservation_payload
        if item.get("override_approval_id"):
            payload["override_approval_id"] = str(item["override_approval_id"])
        if threshold_events:
            payload["threshold_events"] = threshold_events
        return payload

    def serialize_budget(
        self,
        budget: RuntimeBudget,
        *,
        include_usage: bool = True,
        check_stats: dict[str, int] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": str(budget.id),
            "ai_system_id": str(budget.ai_system_id) if budget.ai_system_id else None,
            "name": budget.name,
            "scope_type": budget.scope_type,
            "scope_id": budget.scope_id,
            "metric": budget.metric,
            "tool_name": budget.tool_name,
            "tool_id": str(budget.tool_id) if budget.tool_id else None,
            "resource_filter": budget.resource_filter,
            "limit_value": float(budget.limit_value),
            "window_seconds": budget.window_seconds,
            "warning_threshold": budget.warning_threshold,
            "effect_on_exceed": budget.effect_on_exceed,
            "amount_parameter_path": budget.amount_parameter_path,
            "currency_code": budget.currency_code,
            "currency_state": effective_currency_state(budget),
            "currency_parameter_path": budget.currency_parameter_path,
            "window_type": budget.window_type or BudgetWindowType.FIXED.value,
            "calendar_unit": budget.calendar_unit,
            "timezone": budget.timezone,
            "warning_thresholds": self.effective_thresholds(budget),
            "warning_thresholds_configured": bool(budget.warning_thresholds),
            "approval_role": budget.approval_role,
            "approval_ttl_seconds": budget.approval_ttl_seconds,
            "max_allowed_overage": float(budget.max_allowed_overage)
            if budget.max_allowed_overage is not None
            else None,
            "enforcement_mode": budget.enforcement_mode
            or BudgetEnforcementMode.BEST_EFFORT.value,
            "enabled": budget.enabled,
            "created_at": budget.created_at.isoformat() if budget.created_at else None,
        }
        if include_usage:
            usage = self._current_usage_snapshot(budget)
            payload.update(usage)
        if check_stats is not None:
            payload.update(check_stats)
        else:
            payload.update(
                {
                    "check_count": 0,
                    "trigger_count": 0,
                    "warning_count": 0,
                    "exceeded_count": 0,
                }
            )
        return payload

    def _current_usage_snapshot(self, budget: RuntimeBudget) -> dict[str, Any]:
        now = self._now()
        window_start, window_end = self._bounds(budget, now)
        windows = (
            self._db.query(RuntimeBudgetWindow)
            .filter(
                RuntimeBudgetWindow.budget_id == budget.id,
                RuntimeBudgetWindow.window_start == window_start,
            )
            .all()
        )
        usage = sum((self._effective_usage(budget, w, now) for w in windows), _ZERO)
        reserved = sum((Decimal(w.reserved_value or 0) for w in windows), _ZERO)
        limit = Decimal(budget.limit_value)
        # `remaining` stays >= 0 for backward compatibility; `overrun` carries the
        # true excess so negative headroom is never clipped away.
        remaining = max(_ZERO, limit - usage)
        utilization = (usage / limit * 100) if limit else _ZERO
        status = self._window_status(budget, usage)
        kind = budget.window_type or BudgetWindowType.FIXED.value
        resets = kind in (BudgetWindowType.FIXED.value, BudgetWindowType.CALENDAR.value)
        release = self.next_release_at(budget, now=now)
        return {
            "current_usage": float(usage),
            "reserved": float(reserved),
            "remaining": float(remaining),
            "overrun": float(max(_ZERO, usage - limit)),
            "utilization_pct": round(float(utilization), 2),
            "status": status,
            "window_type": kind,
            "window_start": window_start.isoformat() if resets else None,
            "window_end": window_end.isoformat() if resets else None,
            # Exactly one of these describes when capacity returns.
            "reset_at": window_end.isoformat() if resets else None,
            "next_release_at": release.isoformat() if release else None,
            "never_resets": kind == BudgetWindowType.LIFETIME.value,
            "effect": budget.effect_on_exceed,
        }

    def count_by_status(
        self,
        *,
        ai_system_id: UUID | None = None,
    ) -> dict[str, int]:
        budgets = self.list_budgets(
            ai_system_id=ai_system_id,
            enabled_only=True,
            limit=500,
        )
        warning = 0
        exceeded = 0
        for b in budgets:
            snap = self._current_usage_snapshot(b)
            if snap["status"] == BudgetStatus.WARNING.value:
                warning += 1
            elif snap["status"] == BudgetStatus.EXCEEDED.value:
                exceeded += 1
        return {"warning": warning, "exceeded": exceeded}
