"""Suite runner for safe policy red-team validation."""

from __future__ import annotations

from rai_gateway.policy_redteam.domain import CaseExecutor, PolicyCase, SuiteReport
from rai_gateway.policy_redteam.metrics import build_suite_report


def run_suite(
    suite_id: str,
    cases: list[PolicyCase],
    executor: CaseExecutor,
) -> SuiteReport:
    results = [executor(case) for case in cases]
    return build_suite_report(suite_id, results)
