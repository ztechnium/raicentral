"""WP2: accepted baseline, semantic diff, comparison history, trigger dedupe."""

from __future__ import annotations

import uuid

import pytest

from rai_gateway.evaluations.domain import IMPACT_MAP, impacted_categories
from rai_gateway.models.registry import AgentVersion, AgentVersionDependency
from rai_gateway.registry.fingerprint import compute_fingerprint
from rai_gateway.registry.material_change import compare_versions


def _dep(rt="data_source", rid=None, **kw):
    return AgentVersionDependency(
        resource_type=rt, resource_id=rid or uuid.uuid4(), **kw
    )


def _ver(**kw):
    return AgentVersion(agent_id=uuid.uuid4(), version_number=1, created_by="t", **kw)


# ---- pure (no DB) -------------------------------------------------------
def test_fingerprint_ignores_noise_and_order():
    a, b = _dep(rid=uuid.uuid4()), _dep("model", rid=uuid.uuid4())
    v1 = _ver(
        configuration_digest="d", risk_tier="LOW", change_summary="x", version_label="a"
    )
    v2 = _ver(
        configuration_digest="d", risk_tier="LOW", change_summary="y", version_label="b"
    )
    assert compute_fingerprint(v1, [a, b]) == compute_fingerprint(v2, [b, a])


@pytest.mark.parametrize(
    "field,before,after",
    [
        ("access_mode", "READ", "WRITE"),
        ("usage_purpose", "lookup", "refund"),
        ("capability_declaration", "read", "write"),
        ("required", True, False),
    ],
)
def test_shared_dependency_field_change_is_material(field, before, after):
    rid = uuid.uuid4()
    old = _dep(rid=rid, **{field: before})
    new = _dep(rid=rid, **{field: after})
    changes = compare_versions(None, _ver(), _ver(), [old], [new])
    assert len(changes) == 1 and changes[0].is_material
    assert compute_fingerprint(_ver(), [old]) != compute_fingerprint(_ver(), [new])


def test_digest_present_to_missing_and_back():
    assert any(
        c.change_description == "Configuration snapshot changed"
        for c in compare_versions(None, _ver(configuration_digest="d"), _ver(), [], [])
    )
    assert compare_versions(None, _ver(), _ver(configuration_digest="d"), [], [])


def test_description_only_edit_not_material():
    rid = uuid.uuid4()
    old = _dep(rid=rid, usage_purpose=None)
    new = _dep(rid=rid, usage_purpose="")  # formatting noise: None vs empty
    assert compare_versions(None, _ver(), _ver(), [old], [new]) == []


def test_impact_map_external_service_and_unknown_is_conservative():
    assert {"TOOL_USE", "SECURITY", "PRIVACY", "COMPLIANCE", "BUSINESS_RULE"} == set(
        IMPACT_MAP["EXTERNAL_SERVICE"]
    )
    full = impacted_categories(["NOT_A_CATEGORY"])
    assert {"SAFETY", "SECURITY", "PRIVACY"} <= full and "CUSTOM" not in full
    assert impacted_categories(["MODEL"]) == set(IMPACT_MAP["MODEL"])


# ---- DB-backed (CI: needs Postgres) ----------------------------------------
@pytest.fixture()
def stack(db_session, test_organization):
    from rai_gateway.registry.service import RegistryService

    reg = RegistryService(db_session)
    system = reg.create_ai_system(
        system_key=f"mc-{uuid.uuid4().hex[:8]}", name="S", created_by="t"
    )
    agent = reg.create_agent(
        system.id,
        agent_key=f"a-{uuid.uuid4().hex[:6]}",
        name="A",
        created_by="t",
    )
    return reg, system, agent


def _approve(reg, v):
    for st in ("UNDER_REVIEW", "APPROVED"):
        reg.transition_agent_version(v.id, st, updated_by="t")


def test_baseline_is_accepted_not_intervening_draft(stack):
    reg, _, agent = stack
    v1 = reg.create_agent_version(agent.id, created_by="t", risk_tier="LOW")
    assert v1.baseline_state == "FIRST_VERSION"
    _approve(reg, v1)
    v2 = reg.create_agent_version(agent.id, created_by="t", risk_tier="LOW")  # draft
    v3 = reg.create_agent_version(agent.id, created_by="t", risk_tier="HIGH")
    assert v3.baseline_version_id == v1.id  # not the draft v2
    assert v3.material_change_status == "MATERIAL"
    assert v2.baseline_version_id == v1.id


def test_no_accepted_baseline_is_reported_missing_not_unchanged(stack):
    reg, _, agent = stack
    reg.create_agent_version(agent.id, created_by="t")
    v2 = reg.create_agent_version(agent.id, created_by="t")
    assert v2.baseline_state == "BASELINE_MISSING"


def test_repeat_analysis_is_idempotent_and_history_kept(stack, db_session):
    from rai_gateway.evaluations.domain import ReassessmentStatus
    from rai_gateway.models.evaluations import ReassessmentTrigger
    from rai_gateway.registry.material_change import apply_material_change_analysis

    reg, _, agent = stack
    v1 = reg.create_agent_version(agent.id, created_by="t", risk_tier="LOW")
    _approve(reg, v1)
    v2 = reg.create_agent_version(agent.id, created_by="t", risk_tier="HIGH")
    for _ in range(3):
        apply_material_change_analysis(db_session, v2)
        db_session.commit()
    triggers = (
        db_session.query(ReassessmentTrigger)
        .filter(ReassessmentTrigger.agent_version_id == v2.id)
        .all()
    )
    assert (
        len(triggers) == 1 and triggers[0].status == ReassessmentStatus.REQUIRED.value
    )
    assert len(reg.get_material_changes(v2.id)) == 1
    # revert the change -> comparison superseded (history kept), no longer current
    reg.update_draft_version(v2.id, risk_tier="LOW")
    assert reg.get_material_changes(v2.id) == []
    assert len(reg.get_material_changes(v2.id, include_history=True)) == 1


def test_reopened_version_diffs_against_own_frozen_snapshot(stack):
    reg, _, agent = stack
    v1 = reg.create_agent_version(agent.id, created_by="t", risk_tier="LOW")
    _approve(reg, v1)
    frozen = v1.accepted_fingerprint
    assert frozen
    reg.transition_agent_version(v1.id, "REASSESSMENT_REQUIRED", updated_by="t")
    assert v1.accepted_fingerprint == frozen  # snapshot survives reopen
