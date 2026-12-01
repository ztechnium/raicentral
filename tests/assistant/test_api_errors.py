"""Assistant endpoints return fixed error text; details stay in the server log."""

from __future__ import annotations

import logging

from fastapi import FastAPI
from fastapi.testclient import TestClient

from rai_gateway.assistant import api, engine
from rai_gateway.core import ai_provider
from rai_gateway.core.authorization import require_tenant


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[require_tenant] = object
    return TestClient(app)


def test_config_problem_is_logged_not_returned(monkeypatch, caplog):
    detail = "RAI_AI_API_KEY is required for openai"
    monkeypatch.setattr(ai_provider, "try_load_ai_config", lambda: (None, detail))
    with caplog.at_level(logging.WARNING, logger=api.__name__):
        response = _client().post(
            "/v1/productization/assistant/chat",
            json={"messages": [{"role": "user", "content": "hi"}]},
        )
    assert response.status_code == 409
    body = response.json()["error"]
    assert body == {"code": "ASSISTANT_UNAVAILABLE", "message": api.AI_NOT_CONFIGURED}
    assert detail not in response.text
    assert detail in caplog.text


def test_invalid_action_text_reaches_neither_client_nor_log(monkeypatch, caplog):
    # ToolArgError messages can echo caller-supplied values (for example an effect).
    detail = "effect 'sk-live-SECRET' is invalid"

    async def reject(calls, *, call_api):
        raise engine.ToolArgError(detail)

    monkeypatch.setattr(engine, "execute_calls", reject)
    with caplog.at_level(logging.INFO, logger=api.__name__):
        response = _client().post(
            "/v1/productization/assistant/execute",
            json={"calls": [{"tool": "x", "args": {}}]},
        )
    assert response.status_code == 422
    body = response.json()["error"]
    assert body == {"code": "INVALID_ACTION", "message": api.INVALID_ACTION_MESSAGE}
    assert detail not in response.text
    assert "sk-live-SECRET" not in caplog.text
    assert "assistant_invalid_action" in caplog.text
