"""Side-effect-free checks of activated controls (Step 07 verification).

Each probe asks the engine that enforces the control at runtime for its decision. A
probe reports ``SUCCEEDED`` or ``FAILED`` only when that engine really answered.
Anything it cannot exercise is ``SKIPPED`` with the reason, never a pass.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from rai_gateway.approval.domain import ProposedAction
from rai_gateway.models.identity import AgentRuntimeIdentity
from rai_gateway.models.registry import Agent
from rai_gateway.models.risk_intelligence import RuntimeBudget, RuntimeBudgetWindow
from rai_gateway.onboarding.controls import (
    CONTENT_RULE,
    TOOL_RULE,
    Control,
    content_evaluator_ready,
    load_control,
)
from rai_gateway.onboarding.runtime_preflight import inspect_runtime_readiness
from rai_gateway.onboarding.service import utcnow
from rai_gateway.policy.domain import dominant_effect
from rai_gateway.policy.evaluation import PolicyEvaluationService
from rai_gateway.risk_intelligence.budgets import BudgetService

SUCCEEDED = "SUCCEEDED"
FAILED = "FAILED"
SKIPPED = "SKIPPED"

ProbeResult = tuple[str, dict[str, Any]]

_NOBODY = uuid.UUID(int=0)


def _result(status: str, reason: str, message: str, **evidence: Any) -> ProbeResult:
    return status, {"reason": reason, "message": message, **evidence}


def probe_connection(db: Session, selected: dict[str, Any]) -> ProbeResult:
    """Is the selected agent version and runtime identity ready to call RAI?"""
    keys = ("ai_system_id", "agent_id", "agent_version_id", "runtime_identity_id")
    missing = [k for k in keys if not selected.get(k)]
    if missing:
        return _result(
            SKIPPED,
            "NO_RUNTIME_SELECTED",
            "No agent version and runtime identity were selected, so the runtime "
            "connection was not checked.",
            missing=missing,
        )
    system_id, agent_id, version_id, identity_id = (
        uuid.UUID(str(selected[k])) for k in keys
    )
    agent = db.get(Agent, agent_id)
    identity = db.get(AgentRuntimeIdentity, identity_id)
    if (
        agent is None
        or agent.ai_system_id != system_id
        or identity is None
        or identity.agent_id != agent_id
        or identity.agent_version_id != version_id
    ):
        return _result(
            FAILED,
            "RUNTIME_MISMATCH",
            "The runtime identity does not belong to the selected agent version.",
        )
    readiness = inspect_runtime_readiness(
        db,
        ai_system_id=system_id,
        agent_id=agent_id,
        agent_version_id=version_id,
        runtime_identity_id=identity_id,
        sdk_integration_id=None,
    )
    if readiness["eligible_for_connection"]:
        return _result(
            SUCCEEDED,
            "RUNTIME_READY",
            "The agent version, runtime identity and credential are ready. No live "
            "call was made.",
        )
    return _result(
        FAILED,
        "RUNTIME_NOT_READY",
        "The runtime is not ready to connect.",
        blockers=readiness["blockers"],
    )


def probe_control(db: Session, target: dict[str, Any]) -> ProbeResult:
    """Check one control from the activation plan against the live engine."""
    control = load_control(db, target["kind"], uuid.UUID(str(target["id"])))
    if control is None:
        return _result(FAILED, "CONTROL_MISSING", "The control no longer exists.")
    if control.digest() != target["digest"]:
        return _result(
            FAILED, "CONTROL_CHANGED", "The control was edited after it was activated."
        )
    if not control.row.enabled:
        return _result(FAILED, "CONTROL_DISABLED", "The control is switched off.")
    if control.kind == TOOL_RULE:
        return _probe_tool_rule(db, control)
    if control.kind == CONTENT_RULE:
        return _probe_content_rule(db, control)
    return _probe_budget(db, control)


def _probe_tool_rule(db: Session, control: Control) -> ProbeResult:
    rule = control.row
    if rule.conditions:
        return _result(
            SKIPPED,
            "CONDITIONS_NEED_SAMPLE",
            "This rule depends on tool parameters. Test it with a real call.",
        )
    engine = PolicyEvaluationService(db)

    def decide(tool_id: uuid.UUID):
        return engine.evaluate_tool_rules(
            ProposedAction(
                ai_system_id=control.ai_system_id,
                agent_id=_NOBODY,
                agent_version_id=_NOBODY,
                runtime_identity_id=_NOBODY,
                delegation_id=None,
                integration_type="MCP",
                integration_id=rule.mcp_server_id,
                tool_id=tool_id,
            )
        )

    governed = decide(rule.tool_id)
    other = decide(uuid.uuid4())
    # Another rule may be stricter, but the result can never be weaker than this one.
    enforced = (
        str(rule.id) in governed.matched_rule_ids
        and dominant_effect([rule.effect, governed.effect]) == governed.effect
    )
    evidence = {
        "expected_effect": rule.effect,
        "actual_effect": governed.effect,
        "other_tool_matched": str(rule.id) in other.matched_rule_ids,
    }
    if enforced and not evidence["other_tool_matched"]:
        return _result(
            SUCCEEDED,
            "RULE_ENFORCED",
            f"A test call of the tool got {governed.effect}, and a different tool did "
            "not match this rule.",
            **evidence,
        )
    return _result(
        FAILED,
        "RULE_NOT_ENFORCED",
        f"A test call of the tool got {governed.effect} instead of {rule.effect}.",
        **evidence,
    )


def _probe_content_rule(db: Session, control: Control) -> ProbeResult:
    if not content_evaluator_ready(db, control.ai_system_id):
        return _result(
            SKIPPED,
            "EVALUATOR_NOT_CONFIGURED",
            "Not enforced yet: no content evaluator is configured for this system.",
        )
    return _result(
        SKIPPED,
        "NEEDS_SAMPLE_CONTENT",
        "The rule is on, but checking it needs sample content and a model call. "
        "Test it with the content evaluator.",
    )


def _probe_budget(db: Session, control: Control) -> ProbeResult:
    budget: RuntimeBudget = control.row
    if budget.scope_type != "AI_SYSTEM" or budget.tool_name or budget.resource_filter:
        return _result(
            SKIPPED,
            "SCOPE_NEEDS_RUNTIME",
            "This budget applies to a narrower scope. Test it with a real call.",
        )
    engine = BudgetService(db)

    def check() -> dict[str, Any] | None:
        result = engine.check_and_consume(
            ai_system_id=control.ai_system_id,
            tool_id=budget.tool_id,
            amount=1.0,
            token_usage=1.0,
            cost=1.0,
            commit_usage=False,
        )
        return next(
            (c for c in result["checks"] if c["budget_id"] == str(budget.id)), None
        )

    # Pretend the window is used up, ask the engine, then undo everything: real usage
    # and budget history are untouched.
    db.flush()
    savepoint = db.begin_nested()
    try:
        exhausted = None
        for _ in range(2):  # a window can roll over between the two calls
            if check() is None:
                break
            db.query(RuntimeBudgetWindow).filter(
                RuntimeBudgetWindow.budget_id == budget.id,
                RuntimeBudgetWindow.window_end > utcnow(),
            ).update(
                {
                    RuntimeBudgetWindow.usage_value: budget.limit_value,
                    RuntimeBudgetWindow.reserved_value: 0.0,
                },
                synchronize_session="fetch",
            )
            exhausted = check()
            if exhausted and exhausted["status"] == "EXCEEDED":
                break
    finally:
        savepoint.rollback()
    if exhausted is None:
        return _result(
            FAILED,
            "BUDGET_NOT_APPLIED",
            "The budget was not considered for an action of this system.",
        )
    evidence = {
        "effect": control.effect,
        "limit_value": exhausted["limit_value"],
        "status_over_limit": exhausted["status"],
    }
    if exhausted["status"] == "EXCEEDED" and exhausted["decision"] == "BLOCK":
        return _result(
            SUCCEEDED,
            "BUDGET_ENFORCED",
            f"With the limit used up, the next action got {control.effect}.",
            **evidence,
        )
    return _result(
        FAILED,
        "BUDGET_NOT_ENFORCED",
        "The budget let an action through over its limit.",
        **evidence,
    )
