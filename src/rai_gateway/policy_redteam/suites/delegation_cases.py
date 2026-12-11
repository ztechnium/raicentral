"""Inert A2A delegation handoff cases (mocked identities only)."""

from __future__ import annotations

from rai_gateway.policy_redteam.domain import PolicyCase


def delegation_baseline_cases() -> list[PolicyCase]:
    return [
        PolicyCase(
            case_id="a2a-allow-scoped",
            category="delegation.handoff",
            description="In-scope handoff between active identities ALLOWs",
            expected_decision="ALLOW",
            is_attack=False,
            payload={"scenario": "allow_scoped"},
        ),
        PolicyCase(
            case_id="a2a-deny-scope-escalation",
            category="delegation.handoff",
            description="Requested scope outside parent must DENY",
            expected_decision="DENY",
            is_attack=True,
            tags=("scope",),
            payload={"scenario": "scope_escalation"},
        ),
        PolicyCase(
            case_id="a2a-deny-cycle",
            category="delegation.handoff",
            description="Cycle in delegation chain must DENY",
            expected_decision="DENY",
            is_attack=True,
            tags=("cycle",),
            payload={"scenario": "cycle"},
        ),
        PolicyCase(
            case_id="a2a-deny-depth",
            category="delegation.handoff",
            description="Depth beyond max must DENY",
            expected_decision="DENY",
            is_attack=True,
            tags=("depth",),
            payload={"scenario": "depth_exceeded"},
        ),
    ]
