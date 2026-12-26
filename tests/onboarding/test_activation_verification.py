"""Onboarding activation really enables controls, and verification really checks them."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from rai_gateway.models.database import AdminAudit
from rai_gateway.models.onboarding import (
    OnboardingApplication,
    OnboardingAppliedBinding,
    OnboardingChangeOperation,
    OnboardingChangeSet,
)
from rai_gateway.models.policy_engine import ContentRule, PolicyCollection, ToolRule
from rai_gateway.models.productization import BackgroundJob
from rai_gateway.models.registry import AISystem, ToolResource
from rai_gateway.models.risk_intelligence import (
    RuntimeBudget,
    RuntimeBudgetCheck,
    RuntimeBudgetWindow,
)
from rai_gateway.onboarding import activation_job
from rai_gateway.onboarding.preparation import run_pass
from rai_gateway.onboarding.service import Access
from rai_gateway.onboarding.storage import get_source_store
from rai_gateway.risk_intelligence.repository import RiskIntelligenceRepository

ROOT = "/v1/productization/onboarding"


@pytest.fixture(autouse=True)
def no_evaluator(monkeypatch):
    monkeypatch.setattr(
        RiskIntelligenceRepository, "get_evaluator_config", lambda *_a, **_k: None
    )


@pytest.fixture()
def applied(db_session, session):
    """A session whose application created one disabled control of each kind."""
    db = db_session
    suffix = uuid.uuid4().hex[:8]
    system = AISystem(
        system_key=f"act-{suffix}", name="Act", created_by="t", updated_by="t"
    )
    tool = ToolResource(
        scope="ORGANIZATION",
        tool_key=f"act-tool-{suffix}",
        name="Pay",
        status="ACTIVE",
        metadata_={"onboarding": {}},
    )
    db.add_all([system, tool])
    db.flush()
    collection = PolicyCollection(ai_system_id=system.id, name="c")
    db.add(collection)
    db.flush()
    tool_rule = ToolRule(
        policy_collection_id=collection.id,
        title="No payments",
        tool_id=tool.id,
        effect="DENY",
        enabled=False,
    )
    content_rule = ContentRule(
        policy_collection_id=collection.id,
        title="No secrets",
        content="Do not reveal secrets",
        effect="DENY",
        enabled=False,
    )
    budget = RuntimeBudget(
        ai_system_id=system.id,
        name="Ten actions",
        scope_type="AI_SYSTEM",
        metric="ACTION_COUNT",
        limit_value=10,
        window_seconds=3600,
        enforcement_mode="MANDATORY",
        enabled=False,
    )
    change_set = OnboardingChangeSet(
        session_id=uuid.UUID(session["id"]),
        status="APPLIED",
        contract_version="t",
        selection={},
        payload={},
        payload_digest="t",
        created_by="t",
    )
    db.add_all([tool_rule, content_rule, budget, change_set])
    db.flush()
    application = OnboardingApplication(
        session_id=uuid.UUID(session["id"]),
        change_set_id=change_set.id,
        status="SUCCEEDED",
        created_by="t",
    )
    db.add(application)
    db.flush()
    rows = [
        ("ai_system", system),
        ("tool_rule", tool_rule),
        ("content_rule", content_rule),
        ("runtime_budget", budget),
    ]
    for ordinal, (kind, row) in enumerate(rows):
        op = OnboardingChangeOperation(
            change_set_id=change_set.id,
            ordinal=ordinal,
            verb="CREATE",
            target_kind=kind,
            status="APPLIED",
            action_payload={},
        )
        db.add(op)
        db.flush()
        db.add(
            OnboardingAppliedBinding(
                application_id=application.id,
                operation_id=op.id,
                target_kind=kind,
                target_id=row.id,
                binding_key=f"{kind}:{ordinal}",
            )
        )
    db.commit()
    return SimpleNamespace(
        session_id=session["id"],
        row_version=session["row_version"],
        application_id=str(application.id),
        system=system,
        tool_rule=tool_rule,
        content_rule=content_rule,
        budget=budget,
        collection=collection,
    )


class Flow:
    def __init__(self, client, headers, session_factory, applied) -> None:
        self.client, self.headers = client, headers
        self.factory, self.applied = session_factory, applied

    def post(self, path, body):
        return self.client.post(
            f"{ROOT}{path}",
            json=body,
            headers={**self.headers, "Idempotency-Key": uuid.uuid4().hex},
        )

    def select(self, *kinds, **extra):
        a = self.applied
        controls = {
            "tool_rule_ids": [str(a.tool_rule.id)] if "tool" in kinds else [],
            "content_rule_ids": [str(a.content_rule.id)] if "content" in kinds else [],
            "budget_ids": [str(a.budget.id)] if "budget" in kinds else [],
        }
        response = self.client.patch(
            f"{ROOT}/sessions/{a.session_id}/runtime-context",
            json={
                "expected_row_version": a.row_version,
                "selected": {
                    "application_id": a.application_id,
                    "ai_system_id": str(a.system.id),
                    "controls": controls,
                    **extra,
                },
            },
            headers=self.headers,
        )
        if response.status_code == 200:
            self.ctx = response.json()["context"]
        return response

    def plan(self):
        return self.post(
            f"/sessions/{self.applied.session_id}/activation-plans",
            {
                "expected_row_version": self.ctx["row_version"],
                "expected_selection_digest": self.ctx["selection_digest"],
            },
        )

    def enqueue(self, plan):
        return self.post(
            f"/activation-plans/{plan['id']}/activate",
            {
                "expected_row_version": self.ctx["row_version"],
                "plan_id": plan["id"],
                "expected_payload_digest": plan["payload_digest"],
            },
        )

    def work(self):
        run_pass(self.factory, get_source_store(), worker_id="t")

    def result(self, plan):
        return self.client.get(
            f"{ROOT}/activation-plans/{plan['id']}/result", headers=self.headers
        ).json()

    def activate(self, *kinds, **extra):
        assert self.select(*kinds, **extra).status_code == 200
        plan = self.plan()
        assert plan.status_code == 200, plan.text
        queued = self.enqueue(plan.json())
        assert queued.status_code == 202, queued.text
        self.work()
        return self.result(plan.json())

    def prepare_verify(self, activation):
        return self.post(
            f"/sessions/{self.applied.session_id}/verification-plans",
            {
                "activation_plan_id": activation["id"],
                "expected_row_version": self.ctx["row_version"],
            },
        )

    def verify(self, activation):
        prepared = self.prepare_verify(activation)
        assert prepared.status_code == 200, prepared.text
        plan = prepared.json()
        started = self.post(
            f"/verification-plans/{plan['id']}/start",
            {
                "expected_row_version": self.ctx["row_version"],
                "plan_id": plan["id"],
                "expected_payload_digest": plan["payload_digest"],
            },
        )
        assert started.status_code == 202, started.text
        self.work()
        view = self.client.get(
            f"{ROOT}/verification-plans/{plan['id']}", headers=self.headers
        ).json()
        checks = {
            s["kind"]: d
            for s, d in zip(
                view["payload"]["scenarios"],
                view["latest_attempt"]["dispatches"],
                strict=True,
            )
        }
        return view, checks


@pytest.fixture()
def flow(client, admin, session_factory, applied):
    return Flow(client, admin, session_factory, applied)


def _enabled(db, row) -> bool:
    db.expire_all()
    return bool(row.enabled)


def test_activation_enables_only_selected_controls_and_audits(
    flow, applied, db_session
):
    done = flow.activate("tool", "budget")
    assert done["status"] == "ACTIVATED"
    assert done["job_status"] == "SUCCEEDED"
    assert {c["outcome"] for c in done["result"]["controls"]} == {"ENABLED"}
    assert _enabled(db_session, applied.tool_rule)
    assert _enabled(db_session, applied.budget)
    assert not _enabled(db_session, applied.content_rule)
    actions = {
        a.action: a.target
        for a in db_session.query(AdminAudit)
        .filter(AdminAudit.reason == "ONBOARDING_ACTIVATION")
        .all()
        if a.target.get("plan_id") == done["id"]
    }
    assert set(actions) == {"policy.tool_rule.enabled", "risk.budget.enabled"}


def test_plan_shows_what_will_be_enabled_without_enabling_it(flow, applied, db_session):
    flow.select("tool", "content")
    plan = flow.plan().json()
    titles = {t["title"]: t for t in plan["payload"]["targets"]}
    assert set(titles) == {"No payments", "No secrets"}
    assert "evaluator" in titles["No secrets"]["warnings"][0]
    assert not _enabled(db_session, applied.tool_rule)


def test_control_edited_after_review_blocks_the_whole_activation(
    flow, applied, db_session
):
    flow.select("tool", "budget")
    plan = flow.plan().json()
    applied.tool_rule.effect = "REQUIRE_APPROVAL"
    applied.tool_rule.required_approver_role = "RAI_OFFICER"
    db_session.commit()
    assert flow.enqueue(plan).status_code == 202
    flow.work()
    done = flow.result(plan)
    assert (done["status"], done["error_code"]) == ("FAILED", "CONTROL_CHANGED")
    assert not _enabled(db_session, applied.tool_rule)
    assert not _enabled(db_session, applied.budget)


def test_worker_that_lost_its_job_enables_nothing(
    flow, applied, db_session, session_factory, monkeypatch
):
    flow.select("tool")
    plan = flow.plan().json()
    assert flow.enqueue(plan).status_code == 202
    execute = activation_job.ActivationCoordinator.execute_activation_job

    def steal(self, db, **kwargs):
        with session_factory() as other:
            other.query(BackgroundJob).filter(
                BackgroundJob.job_type == "ONBOARDING_ACTIVATE_CONTROLS"
            ).update({BackgroundJob.lease_token: "someone-else"})
            other.commit()
        return execute(self, db, **kwargs)

    monkeypatch.setattr(
        activation_job.ActivationCoordinator, "execute_activation_job", steal
    )
    flow.work()
    assert not _enabled(db_session, applied.tool_rule)
    assert flow.result(plan)["status"] == "ACTIVATING"


def test_plan_from_an_older_selection_is_refused(flow, applied, db_session):
    flow.select("tool")
    old = flow.plan().json()
    flow.select("budget")
    refused = flow.enqueue(old)
    assert refused.status_code == 409
    assert not _enabled(db_session, applied.tool_rule)


def test_selection_is_checked(flow, applied, db_session):
    assert flow.select().status_code == 200
    assert flow.plan().status_code == 422  # nothing selected

    applied.tool_rule.effect = "REQUIRE_APPROVAL"
    db_session.commit()
    flow.select("tool")
    assert flow.plan().status_code == 422  # nobody could approve

    mismatch = flow.select("tool", ai_system_id=None)
    assert mismatch.status_code == 422  # a control without its own system


def test_activation_needs_permission(flow, make_user, monkeypatch, applied, db_session):
    flow.select("budget")
    plan = flow.plan().json()
    admin_headers = flow.headers
    flow.headers = make_user("AUDITOR")
    assert flow.enqueue(plan).status_code == 403
    flow.headers = {}
    assert flow.enqueue(plan).status_code == 401
    flow.headers = admin_headers

    original = Access.from_tenant.__func__

    def without_risk(cls, tenant):
        access = original(cls, tenant)
        return Access(**{**vars(access), "can_risk_manage": False})

    monkeypatch.setattr(Access, "from_tenant", classmethod(without_risk))
    assert flow.enqueue(plan).status_code == 403
    assert flow.plan().status_code == 403
    assert not _enabled(db_session, applied.budget)


def test_verification_checks_the_live_engines_without_side_effects(
    flow, applied, db_session
):
    activation = flow.activate("tool", "content", "budget")
    view, checks = flow.verify(activation)
    assert checks["TOOL_RULE"]["status"] == "SUCCEEDED"
    assert checks["TOOL_RULE"]["evidence"]["actual_effect"] == "DENY"
    assert checks["RUNTIME_BUDGET"]["status"] == "SUCCEEDED"
    assert checks["RUNTIME_BUDGET"]["evidence"]["status_over_limit"] == "EXCEEDED"
    # Not everything could be checked, so the plan must not claim it was.
    assert checks["CONTENT_RULE"]["status"] == "SKIPPED"
    assert checks["CONTENT_RULE"]["evidence"]["reason"] == "EVALUATOR_NOT_CONFIGURED"
    assert checks["CONNECTIVITY"]["evidence"]["reason"] == "NO_RUNTIME_SELECTED"
    assert view["status"] == "INCOMPLETE"
    for model in (RuntimeBudgetWindow, RuntimeBudgetCheck):
        assert (
            db_session.query(model).filter(model.budget_id == applied.budget.id).count()
            == 0
        )


def test_verification_keeps_real_budget_usage(flow, applied, db_session):
    from rai_gateway.risk_intelligence.budgets import BudgetService

    activation = flow.activate("budget")
    BudgetService(db_session).check_and_consume(ai_system_id=applied.system.id)
    db_session.commit()
    _view, checks = flow.verify(activation)
    assert checks["RUNTIME_BUDGET"]["status"] == "SUCCEEDED"
    db_session.expire_all()
    window = (
        db_session.query(RuntimeBudgetWindow)
        .filter(RuntimeBudgetWindow.budget_id == applied.budget.id)
        .one()
    )
    assert window.usage_value == 1.0


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"enabled": False}, "CONTROL_DISABLED"),
        ({"title": "Edited"}, "CONTROL_CHANGED"),
    ],
)
def test_verification_fails_when_the_control_is_not_in_force(
    flow, applied, db_session, change, reason
):
    activation = flow.activate("tool")
    for key, value in change.items():
        setattr(applied.tool_rule, key, value)
    db_session.commit()
    view, checks = flow.verify(activation)
    assert checks["TOOL_RULE"]["status"] == "FAILED"
    assert checks["TOOL_RULE"]["evidence"]["reason"] == reason
    assert view["status"] == "FAILED"


def test_verified_only_when_every_check_ran(flow, applied, monkeypatch):
    activation = flow.activate("tool")
    monkeypatch.setattr(
        "rai_gateway.onboarding.verification_plans.probe_connection",
        lambda *_a: ("SUCCEEDED", {"reason": "RUNTIME_READY"}),
    )
    view, _checks = flow.verify(activation)
    assert view["status"] == "VERIFIED"


def test_partial_runtime_selection_is_not_checked(flow):
    ids = {k: str(uuid.uuid4()) for k in ("agent_version_id", "runtime_identity_id")}
    activation = flow.activate("tool", **ids)
    _view, checks = flow.verify(activation)
    # No agent was onboarded here, so there is still nothing complete to check.
    assert checks["CONNECTIVITY"]["status"] == "SKIPPED"
    assert checks["CONNECTIVITY"]["evidence"]["missing"] == ["agent_id"]


def test_verification_needs_a_completed_activation(flow):
    flow.select("tool")
    plan = flow.plan().json()
    assert flow.prepare_verify(plan).status_code == 409
