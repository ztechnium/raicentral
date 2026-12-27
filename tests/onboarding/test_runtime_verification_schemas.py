"""Pure schema tests for Step 07 (no database)."""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from rai_gateway.onboarding.verification_schemas import (
    PrepareVerificationPlanBody,
    RuntimeSelectedIds,
    SaveRuntimeContextBody,
    default_verification_scenarios,
)


def test_schema_runtime_selected_ids():
    body = RuntimeSelectedIds(
        application_id=str(uuid.uuid4()),
        ai_system_id=str(uuid.uuid4()),
        controls={"content_rule_ids": [str(uuid.uuid4())]},
    )
    SaveRuntimeContextBody(
        expected_row_version=1,
        delegation_mode="NONE",
        selected=body,
    )


def test_schema_rejects_invalid_delegation():
    with pytest.raises(ValidationError):
        SaveRuntimeContextBody(
            expected_row_version=1,
            delegation_mode="INVALID",  # type: ignore[arg-type]
            selected=RuntimeSelectedIds(application_id=str(uuid.uuid4())),
        )


def test_default_verification_scenarios_cover_every_target():
    targets = [
        {"kind": kind, "id": str(uuid.uuid4()), "digest": "d", "title": kind}
        for kind in ("content_rule", "tool_rule", "runtime_budget")
    ]
    scenarios = default_verification_scenarios(targets)
    assert [s["kind"] for s in scenarios] == [
        "CONNECTIVITY",
        "CONTENT_RULE",
        "TOOL_RULE",
        "RUNTIME_BUDGET",
    ]
    assert all(len(s["key"]) <= 64 for s in scenarios)


def test_caller_cannot_choose_what_is_verified():
    with pytest.raises(ValidationError):
        PrepareVerificationPlanBody(
            activation_plan_id=str(uuid.uuid4()),
            expected_row_version=1,
            scenarios=[{"key": "smoke", "kind": "CONNECTIVITY"}],
        )
