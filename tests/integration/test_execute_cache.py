"""``/v1/execute`` response cache."""

from __future__ import annotations

import pytest

from rai_gateway.models.database import ExecutionAudit, PromptVersion
from rai_gateway.services import execute_cache


class _Redis(dict):
    def setex(self, key, ttl, value):
        self[key] = value
        self.ttl = ttl


@pytest.fixture()
def store(monkeypatch):
    fake = _Redis()
    monkeypatch.setattr(execute_cache, "_client", lambda: fake)
    return fake


@pytest.fixture()
def run(test_client, api_key_header, seed_prompt, db_session, monkeypatch):
    calls: list[dict] = []
    answer = {"output": "answer"}

    class Provider:
        async def generate(self, prompt, variables, model, **kwargs):
            calls.append(variables)
            return {"output": answer["output"], "model": model, "provider": "mock"}

    monkeypatch.setattr(
        "rai_gateway.services.llm_controller.get_llm_provider", lambda *_: Provider()
    )

    def configure(**policy):
        db_session.query(PromptVersion).filter(
            PromptVersion.prompt_id == seed_prompt["prompt_id"]
        ).update(policy)
        db_session.commit()

    def execute(**variables):
        return test_client.post(
            "/v1/execute",
            json={
                "prompt_id": seed_prompt["prompt_id"],
                "prompt_version": seed_prompt["version"],
                "system_id": "test_system",
                "module": "test_module",
                "variables": variables,
            },
            headers=api_key_header,
        )

    execute.calls, execute.answer, execute.configure = calls, answer, configure
    configure(cache_policy={"enabled": True, "ttl_seconds": 60})
    return execute


def test_same_input_is_answered_from_the_cache(run, store, db_session):
    first, second = run(name="John"), run(name="John")
    assert (first.status_code, second.status_code) == (200, 200)
    assert second.json()["output"] == "answer"
    assert first.json()["metadata"]["cache_hit"] is False
    assert second.json()["metadata"]["cache_hit"] is True
    assert len(run.calls) == 1
    assert store.ttl == 60
    audit = db_session.get(ExecutionAudit, second.json()["execution_id"])
    assert audit.cache_hit is True


def test_any_difference_is_a_miss(run, store):
    run(name="approve 100")
    assert run(name="reject 100").json()["metadata"]["cache_hit"] is False
    run.configure(template="Goodbye {name}")
    assert run(name="approve 100").json()["metadata"]["cache_hit"] is False
    assert len(run.calls) == 3


def test_off_unless_the_prompt_turns_it_on(run, store):
    run.configure(cache_policy=None)
    run(name="John")
    run(name="John")
    assert len(run.calls) == 2 and not store


def test_personal_data_is_not_stored(run, store):
    run(name="john@example.com")
    assert not store


def test_cached_answer_is_checked_again(run, store, monkeypatch):
    run(name="John")
    from rai_gateway.services.rai_guard import RaiGuardService

    real = RaiGuardService.postcheck

    async def blocked(self, **kwargs):
        result = await real(self, **kwargs)
        result.decision = "block"
        result.reason_codes = ["policy_changed"]
        return result

    monkeypatch.setattr(RaiGuardService, "postcheck", blocked)
    assert run(name="John").status_code != 200
    assert len(run.calls) == 1


def test_broken_redis_does_not_break_the_call(run, monkeypatch):
    def down():
        raise ConnectionError

    monkeypatch.setattr(execute_cache, "_client", down)
    assert run(name="John").status_code == 200
