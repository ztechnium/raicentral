"""RAI-WP54: policy lifecycle — versioning, lint, simulate, import/export, publish."""

from __future__ import annotations

import uuid

import pytest

from rai_gateway.policy.domain import PolicyEffect
from rai_gateway.policy.errors import (
    PolicyConflictError,
    PolicyNotFoundError,
    PolicyValidationError,
)
from rai_gateway.policy.lifecycle import PolicyLifecycleService
from rai_gateway.policy.service import PolicyCollectionService


@pytest.fixture()
def lifecycle(db_session) -> PolicyLifecycleService:
    return PolicyLifecycleService(db_session)


@pytest.fixture()
def policies(db_session) -> PolicyCollectionService:
    return PolicyCollectionService(db_session)


def test_snapshot_export_and_history(lifecycle, policies, policy_stack):
    system = policy_stack["system"]
    policies.create_content_rule(
        system.id,
        title="No secrets",
        content="Do not reveal secrets",
        effect=PolicyEffect.DENY.value,
        enabled=True,
        actor="tester",
    )
    snap = lifecycle.snapshot(system.id, actor="tester")
    assert snap["status"] == "DRAFT"
    assert snap["revision"] == 1
    assert snap["bundle"]["schema"] == "rai.policy_bundle.v1"
    assert len(snap["bundle"]["content_rules"]) >= 1

    exported = lifecycle.export_revision(system.id, uuid.UUID(snap["id"]))
    assert exported["schema"] == "rai.policy_bundle.v1"

    history = lifecycle.list_history(system.id)
    assert history["count"] == 1
    assert history["items"][0]["revision"] == 1


def test_lint_rejects_invalid_effect(lifecycle):
    report = lifecycle.lint_bundle(
        {
            "schema": "rai.policy_bundle.v1",
            "content_rules": [{"title": "bad", "effect": "BANISH", "enabled": True}],
            "tool_rules": [],
        }
    )
    assert report["ok"] is False
    assert any(e["code"] == "EFFECT" for e in report["errors"])


def test_import_and_publish_flow(lifecycle, policies, policy_stack):
    system = policy_stack["system"]
    live = policies.create_content_rule(
        system.id,
        title="Baseline",
        content="monitor",
        effect=PolicyEffect.MONITOR.value,
        enabled=True,
        actor="tester",
    )
    bundle = lifecycle.build_bundle(system.id)
    for rule in bundle["content_rules"]:
        if rule["id"] == str(live.id):
            rule["effect"] = PolicyEffect.DENY.value
            rule["title"] = "Baseline tightened"

    imported = lifecycle.import_bundle(system.id, actor="tester", bundle=bundle)
    assert imported["status"] == "DRAFT"
    rev_id = uuid.UUID(imported["id"])

    pending = lifecycle.request_publish(system.id, rev_id, actor="tester")
    assert pending["status"] == "PENDING_APPROVAL"

    published = lifecycle.approve_publish(system.id, rev_id, actor="approver")
    assert published["status"] == "PUBLISHED"
    assert published["approved_by"] == "approver"

    detail = policies.get_collection_detail(system.id)
    updated = next(r for r in detail["content_rules"] if r["id"] == str(live.id))
    assert updated["effect"] == PolicyEffect.DENY.value
    assert updated["title"] == "Baseline tightened"


def test_approve_without_pending_rejected(lifecycle, policy_stack):
    snap = lifecycle.snapshot(policy_stack["system"].id, actor="tester")
    with pytest.raises(PolicyConflictError, match="PENDING_APPROVAL"):
        lifecycle.approve_publish(
            policy_stack["system"].id, uuid.UUID(snap["id"]), actor="approver"
        )


def test_import_with_lint_errors_rejected(lifecycle, policy_stack):
    with pytest.raises(PolicyValidationError, match="lint error"):
        lifecycle.import_bundle(
            policy_stack["system"].id,
            actor="tester",
            bundle={
                "schema": "rai.policy_bundle.v1",
                "content_rules": [{"title": "", "effect": "DENY"}],
                "tool_rules": [],
            },
        )


def test_simulate_does_not_mutate(lifecycle, policies, policy_stack):
    system = policy_stack["system"]
    tool = policy_stack["tool"]
    policies.create_tool_rule(
        system.id,
        title=f"Gate {tool.name}",
        description="test",
        mcp_server_id=tool.mcp_server_id,
        tool_id=tool.id,
        match_mode="ALL",
        effect=PolicyEffect.DENY.value,
        enabled=True,
        required_approver_role=None,
        conditions=[],
        actor="tester",
    )
    before = lifecycle.build_bundle(system.id)
    result = lifecycle.simulate(
        ai_system_id=system.id,
        tool_id=str(tool.id),
    )
    assert result["mutates_live_rules"] is False
    assert result["decision"] == PolicyEffect.DENY.value
    after = lifecycle.build_bundle(system.id)
    assert before["content_rules"] == after["content_rules"]


def test_unknown_system_and_revision(lifecycle):
    with pytest.raises(PolicyNotFoundError):
        lifecycle.list_history(uuid.uuid4())
    with pytest.raises(PolicyNotFoundError):
        lifecycle.approve_publish(uuid.uuid4(), uuid.uuid4(), actor="x")
