"""Step 07 contract unit tests (no database)."""

from __future__ import annotations

import uuid

from rai_gateway.onboarding.verification_schemas import (
    MAX_CONTROLS,
    VERIFICATION_LIMITS,
    RuntimeSelectedIds,
    SaveRuntimeContextBody,
    default_verification_scenarios,
)


def test_largest_activation_can_be_verified_in_full():
    targets = [
        {"kind": "tool_rule", "id": str(uuid.uuid4()), "digest": "d", "title": "t"}
        for _ in range(MAX_CONTROLS)
    ]
    scenarios = default_verification_scenarios(targets)
    assert scenarios[0]["kind"] == "CONNECTIVITY"
    assert len(scenarios) == MAX_CONTROLS + 1 <= VERIFICATION_LIMITS["max_scenarios"]


def test_delegation_modes_schema():
    body = SaveRuntimeContextBody(
        expected_row_version=1,
        delegation_mode="NONE",
        selected=RuntimeSelectedIds(application_id=str(uuid.uuid4())),
    )
    assert body.delegation_mode == "NONE"
