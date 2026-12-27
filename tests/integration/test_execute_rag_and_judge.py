"""Retrieval and the LLM judge on ``/v1/execute``."""

from __future__ import annotations

import json
import uuid

import pytest

from rai_gateway.core import ai_provider
from rai_gateway.core.config import settings
from rai_gateway.models.database import (
    ExecutionAudit,
    PromptVersion,
    RagDomain,
    RagSource,
)
from rai_gateway.services import execute_judge, rag_retrieval

LEAVE = (
    "Annual leave is 21 days for every employee in the first year.\n\n"
    "Sick leave needs a medical report {name}."
)


@pytest.fixture()
def admin(monkeypatch) -> dict[str, str]:
    monkeypatch.setattr(settings, "admin_token", "rag-token")
    monkeypatch.setattr(settings, "require_step_up", False)
    return {"X-Admin-Token": "rag-token", "X-Admin-Role": "admin"}


@pytest.fixture()
def domain(test_client, admin, db_session):
    domain_id = f"hr-{uuid.uuid4().hex[:8]}"
    base = f"/admin/api/rag-domains/{domain_id}"
    created = test_client.post(
        "/admin/api/rag-domains",
        json={"domain_id": domain_id, "name": "HR"},
        headers=admin,
    )
    assert created.status_code == 200, created.text

    def add(content=LEAVE, approve=True, **extra) -> str:
        source_id = f"s-{uuid.uuid4().hex[:8]}"
        body = {
            "source_id": source_id,
            "source_name": "Leave policy",
            "source_type": "document",
            "content": content,
            **extra,
        }
        res = test_client.post(f"{base}/sources", json=body, headers=admin)
        assert res.status_code == 200, res.text
        if approve:
            res = test_client.post(f"{base}/sources/{source_id}/approve", headers=admin)
            assert res.status_code == 200, res.text
        return source_id

    add.id, add.base = domain_id, base
    test_client.post(f"{base}/approve", json={}, headers=admin)
    yield add
    db_session.rollback()
    db_session.query(RagSource).filter_by(domain_id=domain_id).delete()
    db_session.query(RagDomain).filter_by(domain_id=domain_id).delete()
    db_session.commit()


@pytest.fixture()
def run(test_client, api_key_header, seed_prompt, db_session, monkeypatch):
    sent: list[str] = []
    answer = {"output": "You get 21 days [1]."}

    class Provider:
        async def generate(self, prompt, variables, model, **kwargs):
            sent.append(prompt.format(**variables))
            return {"model": model, "provider": "mock", "citations": {"x": 1}, **answer}

    monkeypatch.setattr(
        "rai_gateway.services.llm_controller.get_llm_provider", lambda *_: Provider()
    )
    monkeypatch.setattr(settings, "enable_rag", True)
    monkeypatch.setattr(settings, "enable_judge", True)

    def execute(name="how many days of annual leave", **policy):
        if policy:
            db_session.query(PromptVersion).filter(
                PromptVersion.prompt_id == seed_prompt["prompt_id"]
            ).update(policy)
        db_session.commit()
        return test_client.post(
            "/v1/execute",
            json={
                "prompt_id": seed_prompt["prompt_id"],
                "prompt_version": seed_prompt["version"],
                "system_id": "test_system",
                "module": "test_module",
                "variables": {"name": name},
            },
            headers=api_key_header,
        )

    execute.sent, execute.answer = sent, answer
    return execute


def _rag(domain) -> dict:
    return {"rag_policy": {"enabled": True, "domain_ids": [domain.id]}}


# --- retrieval ---------------------------------------------------------------


def test_answer_cites_an_approved_source(run, domain):
    source_id = domain()
    res = run(**_rag(domain))
    assert res.status_code == 200, res.text
    assert "Annual leave is 21 days" in run.sent[0]
    # Text from a document is never read as a template field.
    assert "report {name}" in run.sent[0]
    cited = res.json()["citations_refs"]["sources"]
    assert [c["source_id"] for c in cited] == [source_id]


@pytest.mark.parametrize("output", ["You get 21 days.", "You get 21 days [7]."])
def test_answer_without_a_real_citation_is_blocked(run, domain, output):
    domain()
    run.answer["output"] = output
    res = run(**_rag(domain))
    assert res.status_code == 422
    assert "rag_citations_missing" in res.json()["reason_codes"]


def test_unapproved_revoked_and_archived_sources_are_not_used(
    run, domain, test_client, admin
):
    domain(approve=False)
    assert run(**_rag(domain)).status_code == 422
    source_id = domain()
    assert run(**_rag(domain)).status_code == 200
    revoke = f"{domain.base}/sources/{source_id}/revoke"
    assert test_client.post(revoke, headers=admin).status_code == 200
    assert run(**_rag(domain)).status_code == 422
    # A revoked source does not come back.
    approve = f"{domain.base}/sources/{source_id}/approve"
    assert test_client.post(approve, headers=admin).status_code == 409
    domain()
    assert run(**_rag(domain)).status_code == 200
    test_client.post(f"{domain.base}/archive", headers=admin)
    assert run(**_rag(domain)).status_code == 422
    assert "21 days" not in run.sent[-1]


def test_other_domains_are_out_of_reach(run, domain):
    domain()
    policy = {"rag_policy": {"enabled": True, "domain_ids": ["other"]}}
    assert run(**policy).status_code == 422
    assert run(rag_policy={"enabled": True}).status_code == 422


def test_high_risk_sources_are_masked(run, domain):
    domain("Ask about annual leave at sara@example.com", leakage_risk_level="high")
    run(**_rag(domain))
    assert "annual leave at" in run.sent[0]
    assert "sara@example.com" not in run.sent[0]


def test_arabic_words_match_across_spellings(db_session, domain):
    domain("الإجازة السنوية ٢١ يومًا لكل موظف")
    policy = {"domain_ids": [domain.id]}
    assert rag_retrieval.retrieve(db_session, policy, "اجازه سنويه")
    assert not rag_retrieval.retrieve(db_session, policy, "مرتب")


def test_long_text_is_split_without_loss():
    text = "\n\n".join(["word " * 700, "short", "x" * 3000])
    passages = rag_retrieval.split_passages(text)
    assert all(len(p) <= rag_retrieval.PASSAGE_CHARS for p in passages)
    assert "".join("".join(passages).split()) == "".join(text.split())


def test_rag_admin_api_rules(domain, test_client, admin, monkeypatch):
    url = f"{domain.base}/sources"
    source_id = domain(approve=False)
    approve = f"{url}/{source_id}/approve"
    assert test_client.post(approve).status_code == 401
    shown = test_client.get(f"{url}/{source_id}", headers=admin).json()
    assert shown["content"] == LEAVE
    base = {"source_id": source_id, "source_name": "x", "source_type": "document"}
    for body in (
        base,
        {**base, "source_id": "n1", "source_type": "web", "content": "x"},
        {**base, "source_id": "n2", "content": " "},
    ):
        assert test_client.post(url, json=body, headers=admin).status_code == 400
    missing = f"{url}/nope/approve"
    assert test_client.post(missing, headers=admin).status_code == 404
    monkeypatch.setattr(settings, "require_step_up", True)
    assert test_client.post(approve, headers=admin).status_code == 401


# --- judge -------------------------------------------------------------------


@pytest.fixture()
def judge(monkeypatch):
    reply = {"text": json.dumps({"score": 0.9})}
    calls: list[dict] = []

    def generate(_config, **kwargs):
        calls.append(kwargs)
        if isinstance(reply["text"], Exception):
            raise reply["text"]
        return ai_provider.GenerationResult(text=reply["text"], usage=None)

    monkeypatch.setattr(ai_provider, "try_load_ai_config", lambda: (object(), None))
    monkeypatch.setattr(ai_provider, "generate_json_text", generate)
    reply["calls"] = calls
    return reply


POLICY = {"judge_policy": {"enabled": True, "criteria": ["Polite"], "threshold": 0.8}}


def test_judge_passes_a_good_answer(run, judge):
    res = run(**POLICY)
    assert res.status_code == 200, res.text
    asked = json.loads(judge["calls"][0]["user"])
    assert asked["criteria"] == ["Polite"]
    assert asked["answer"] == run.answer["output"]


@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        ('{"score": 0.5}', "judge_score_below_threshold"),
        ('{"score": 5}', "judge_unavailable"),
        ('{"score": true}', "judge_unavailable"),
        ("looks fine", "judge_unavailable"),
        (ai_provider.AIProviderError("timeout", "x"), "judge_unavailable"),
    ],
)
def test_judge_blocks(run, judge, db_session, reply, reason):
    judge["text"] = reply
    res = run(**POLICY)
    assert res.status_code == 422
    assert res.json()["reason_codes"] == [reason]
    audit = (
        db_session.query(ExecutionAudit)
        .filter(ExecutionAudit.trace_id == res.json()["trace_id"])
        .one()
    )
    assert audit.decision == "block" and audit.reason_codes == [reason]


def test_judge_switched_off_blocks(run, judge, monkeypatch):
    monkeypatch.setattr(settings, "enable_judge", False)
    assert run(**POLICY).json()["reason_codes"] == ["judge_required_disabled"]
    assert not judge["calls"]


def test_judge_needs_criteria_and_a_provider(judge, monkeypatch):
    for policy in ({}, {"criteria": [""]}, {"criteria": "x", "threshold": 0}):
        with pytest.raises(execute_judge.JudgeUnavailableError):
            execute_judge.judge(policy, variables={}, output="x")
    monkeypatch.setattr(ai_provider, "try_load_ai_config", lambda: (None, None))
    with pytest.raises(execute_judge.JudgeUnavailableError):
        execute_judge.judge({"criteria": "x"}, variables={}, output="x")


def test_no_judge_policy_means_no_judge(run, judge):
    assert run().status_code == 200
    assert not judge["calls"]


def test_prompt_version_api_stores_the_policies(
    test_client, admin, seed_prompt, db_session
):
    def create(version, **policies):
        return test_client.post(
            "/admin/api/prompt-versions",
            json={
                "prompt_id": seed_prompt["prompt_id"],
                "version": version,
                "template": "Hi {name}",
                "required_vars_schema": {},
                "model_policy": {},
                "policy_version": "v1",
                "created_by": "t",
                **policies,
            },
            headers=admin,
        )

    rag = {"enabled": True, "domain_ids": ["hr"]}
    judge = {"enabled": True, "criteria": ["Polite"]}
    assert create(90, rag_policy=rag, judge_policy=judge).status_code == 200
    assert create(91).status_code == 200
    for bad in (
        {"rag_policy": {"enabled": True}},
        {"judge_policy": {"enabled": True}},
        {"judge_policy": {**judge, "treshold": 0.9}},
    ):
        assert create(92, **bad).status_code == 422
    db_session.expire_all()
    stored = db_session.get(PromptVersion, (seed_prompt["prompt_id"], 90))
    assert stored.rag_policy["domain_ids"] == ["hr"]
    assert stored.rag_policy["require_citations"] is True
    assert stored.judge_policy["criteria"] == ["Polite"]
