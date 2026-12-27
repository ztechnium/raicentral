"""EXTERNAL_SCANNER evaluation runner."""

from __future__ import annotations

import uuid

import pytest

from rai_gateway.evaluations import runners
from rai_gateway.evaluations.errors import EvaluationConflictError
from rai_gateway.evaluations.runners import ExternalScannerRunner, get_runner
from rai_gateway.evaluations.service import EvaluationService
from rai_gateway.registry.service import RegistryService

CASE = {"case_key": "c1", "input_fixture": {"repo": "x"}, "failure_severity": "HIGH"}
CONFIG = {"endpoint_url": "http://localhost:9/scan"}


@pytest.fixture()
def scan(monkeypatch):
    sent: list[dict] = []

    def _scan(response, case=CASE, **config):
        monkeypatch.setattr(
            runners,
            "_http_json",
            lambda _url, payload, **_: sent.append(payload) or response,
        )
        return ExternalScannerRunner().execute(
            cases=[case], runner_config={**CONFIG, **config}
        )

    _scan.sent = sent
    return _scan


def test_no_relevant_finding_passes(scan):
    for findings in ([], [{"title": "note", "severity": "low"}]):
        run = scan({"findings": findings})
        assert run.status.value == "PASSED"
        assert run.evidence["assurance_class"] == "EXTERNAL_SCANNER"


def test_findings_fail_the_case(scan):
    run = scan({"findings": [{"title": "RCE", "severity": "critical"}]})
    assert run.status.value == "FAILED" and run.critical_failures == 1
    assert "RCE" in run.case_outcomes[0].explanation
    # A severity we do not know counts.
    run = scan({"findings": [{"title": "odd", "severity": "S1"}]})
    assert run.status.value == "FAILED"
    low = {"findings": [{"title": "l", "severity": "LOW"}]}
    assert scan(low, fail_on_severity="low").status.value == "FAILED"


@pytest.mark.parametrize(
    "response",
    [{}, {"findings": None}, {"findings": ["x"]}, {"findings": [], "error": "x"}],
)
def test_an_unclear_answer_is_never_a_pass(scan, response):
    run = scan(response)
    assert run.case_outcomes[0].status.value == "ERROR"
    assert run.status.value == "FAILED"


def test_configuration_errors(scan):
    outside = ExternalScannerRunner().execute(
        cases=[CASE], runner_config={"endpoint_url": "https://scanner.example/x"}
    )
    assert outside.case_outcomes[0].status.value == "ERROR"
    assert ExternalScannerRunner().execute(cases=[CASE]).status.value == "ERROR"
    assert scan({"findings": []}, fail_on_severity="x").status.value == "ERROR"


def test_disabled_case_is_skipped(scan):
    run = scan({"findings": []}, case={**CASE, "enabled": False})
    assert run.case_outcomes[0].status.value == "SKIPPED" and not scan.sent


def test_catalog_lists_only_runners_that_exist(db_session):
    service = EvaluationService(db_session)
    listed = {i["runner_type"] for i in service.list_supported_runners()["items"]}
    assert "EXTERNAL_SCANNER" in listed and "CUSTOM_RUNNER" not in listed
    for name in listed:
        assert get_runner(name).runner_type.value == name

    system = RegistryService(db_session).create_ai_system(
        system_key=f"scan-{uuid.uuid4().hex[:8]}", name="S", created_by="tester"
    )
    with pytest.raises(EvaluationConflictError):
        service.create_suite(
            ai_system_id=system.id,
            suite_key="k",
            name="n",
            category="SECURITY",
            created_by="tester",
            runner_type="CUSTOM_RUNNER",
        )
