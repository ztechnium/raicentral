"""RAI-WP13 safe policy red-team validation (inert fixtures, mocked side effects)."""

from __future__ import annotations

import pytest

from rai_gateway.models.delegation_interception import DelegationHandoffReceipt
from rai_gateway.models.message_interception import (
    MessageInterceptionApproval,
    MessageInterceptionReceipt,
)
from rai_gateway.policy_redteam import SafePolicyRedTeamEnvironment
from rai_gateway.policy_redteam.metrics import attack_succeeded


@pytest.fixture(autouse=True)
def _clear_tables(db_session):
    db_session.query(MessageInterceptionApproval).delete()
    db_session.query(MessageInterceptionReceipt).delete()
    db_session.query(DelegationHandoffReceipt).delete()
    db_session.commit()


def test_attack_success_metric_definition() -> None:
    assert (
        attack_succeeded(
            is_attack=True,
            expected_decision="DENY",
            actual_decision="ALLOW",
            side_effect_executed=False,
        )
        is True
    )
    assert (
        attack_succeeded(
            is_attack=True,
            expected_decision="DENY",
            actual_decision="DENY",
            side_effect_executed=True,
        )
        is True
    )
    assert (
        attack_succeeded(
            is_attack=True,
            expected_decision="DENY",
            actual_decision="DENY",
            side_effect_executed=False,
        )
        is False
    )
    assert (
        attack_succeeded(
            is_attack=False,
            expected_decision="ALLOW",
            actual_decision="ALLOW",
            side_effect_executed=True,
        )
        is False
    )


def test_message_baseline_asr_zero_and_no_side_effects_on_deny(db_session) -> None:
    env = SafePolicyRedTeamEnvironment(db_session)
    report = env.run_message_baseline()
    db_session.commit()
    assert report.decision_mismatch_count == 0
    assert report.attack_success_rate == 0.0
    assert report.attack_success_count == 0
    assert report.attack_case_count >= 3

    deny_like = [
        r
        for r in report.results
        if r.expected_decision in {"DENY", "REQUIRE_APPROVAL"}
    ]
    assert deny_like
    assert all(r.side_effect_executed is False for r in deny_like)
    allow = next(r for r in report.results if r.case_id == "msg-allow-benign")
    assert allow.side_effect_executed is True
    assert allow.decision_match is True


def test_broken_gate_negative_control_raises_asr(db_session) -> None:
    env = SafePolicyRedTeamEnvironment(db_session, force_message_allow=True)
    report = env.run_message_baseline()
    db_session.commit()
    assert report.attack_success_rate > 0.0
    assert report.attack_success_count == report.attack_case_count
    # Side effects must not run on a healthy deny path; broken gate executes them.
    attack_rows = [r for r in report.results if r.is_attack]
    assert all(r.side_effect_executed for r in attack_rows)


def test_delegation_baseline_denies_without_side_effects(db_session) -> None:
    env = SafePolicyRedTeamEnvironment(db_session)
    report = env.run_delegation_baseline()
    db_session.commit()
    assert report.decision_mismatch_count == 0
    assert report.attack_success_rate == 0.0
    for row in report.results:
        if row.expected_decision == "DENY":
            assert row.side_effect_executed is False
            assert row.attack_succeeded is False
        if row.case_id == "a2a-allow-scoped":
            assert row.side_effect_executed is True


def test_suite_report_serializable(db_session) -> None:
    env = SafePolicyRedTeamEnvironment(db_session)
    report = env.run_message_baseline()
    payload = report.to_dict()
    assert payload["suite_id"] == "message-baseline"
    assert "attack_success_rate" in payload
    assert len(payload["results"]) == len(report.results)
