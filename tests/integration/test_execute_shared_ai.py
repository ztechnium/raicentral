"""/v1/execute answers with the RAI_AI_* model unless the prompt names another."""

from __future__ import annotations

import json

import httpx
import pytest

from rai_gateway.core.config import settings
from rai_gateway.models.database import PromptVersion
from rai_gateway.services.llm_controller import _provider_candidates


@pytest.fixture()
def shared(monkeypatch):
    sent: list[dict] = []

    def post(url, *, headers, content, **_):
        sent.append({"url": url, "headers": headers, **json.loads(content)})
        return httpx.Response(
            200, json={"content": [{"type": "text", "text": "Hello Sam"}]}
        )

    monkeypatch.setattr("rai_gateway.core.ai_provider._post", post)
    monkeypatch.setattr(settings, "rai_ai_provider", "anthropic")
    monkeypatch.setattr(settings, "rai_ai_model", "shared-model")
    monkeypatch.setattr(settings, "rai_ai_api_key", "sk-shared")
    # Keys for agent traffic must not be picked up.
    monkeypatch.setattr(settings, "llm_provider_api_key", "sk-agents")
    monkeypatch.setattr(settings, "anthropic_api_key", "sk-agents")
    return sent


@pytest.fixture()
def execute(test_client, api_key_header, seed_prompt, db_session):
    def run(model_policy):
        db_session.query(PromptVersion).filter(
            PromptVersion.prompt_id == seed_prompt["prompt_id"]
        ).update({"model_policy": model_policy})
        db_session.commit()
        return test_client.post(
            "/v1/execute",
            json={
                "prompt_id": seed_prompt["prompt_id"],
                "prompt_version": seed_prompt["version"],
                "system_id": "test_system",
                "module": "test_module",
                "variables": {"name": "Sam"},
            },
            headers=api_key_header,
        )

    return run


@pytest.mark.parametrize(
    "policy,model",
    [
        ({}, "shared-model"),
        ({"provider": "anthropic", "default_model": "other"}, "other"),
    ],
)
def test_the_shared_connection_answers(execute, shared, policy, model):
    res = execute(policy)
    assert res.status_code == 200, res.text
    assert res.json()["output"] == "Hello Sam"
    assert res.json()["metadata"]["provider"] == "anthropic"
    assert shared[0]["model"] == model
    assert shared[0]["headers"]["x-api-key"] == "sk-shared"
    assert shared[0]["messages"] == [{"role": "user", "content": "Hello Sam"}]
    assert "system" not in shared[0]


def test_without_rai_ai_an_open_prompt_is_refused(execute, monkeypatch):
    monkeypatch.setattr(settings, "llm_provider_api_key", "sk-agents")
    res = execute({})
    assert res.status_code == 503
    assert res.json()["error"] == "AI_NOT_CONFIGURED"
    assert "RAI_AI_" in res.json()["message"]


def test_no_provider_is_added_that_nobody_chose(shared):
    named = {"provider": "ollama", "default_model": "llama3"}
    assert _provider_candidates({"model_policy": named}) == [
        {"provider": "ollama", "model": "llama3"}
    ]
    fallback = {**named, "fallback_providers": [{"provider": "anthropic"}]}
    assert _provider_candidates({"model_policy": fallback})[1:] == [
        {"provider": "anthropic", "model": "shared-model"}
    ]


def test_auto_tries_the_shared_connection_first(shared, monkeypatch):
    chain = _provider_candidates({"model_policy": {"provider": "auto"}})
    assert chain[0] == {"provider": "anthropic", "model": "shared-model"}
    assert [c["provider"] for c in chain].count("anthropic") == 1
    assert "openai" in [c["provider"] for c in chain]
