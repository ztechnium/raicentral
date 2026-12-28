"""Admin provider endpoints: agent keys are editable, RaiCentral's own AI is not."""

from __future__ import annotations

import httpx
import pytest

from rai_gateway.core.config import settings


@pytest.fixture()
def admin(monkeypatch) -> dict[str, str]:
    monkeypatch.setattr(settings, "admin_token", "provider-token")
    monkeypatch.setattr(settings, "require_step_up", False)
    return {"X-Admin-Token": "provider-token", "X-Admin-Role": "admin"}


@pytest.fixture()
def shared(monkeypatch):
    monkeypatch.setattr(settings, "rai_ai_provider", "gemini")
    monkeypatch.setattr(settings, "rai_ai_model", "gem-x")
    monkeypatch.setattr(settings, "rai_ai_api_key", "k")


def test_status_shows_the_shared_connection_as_primary(test_client, admin, shared):
    rows = test_client.get("/admin/api/providers/status", headers=admin).json()
    primary = [r for r in rows if r["is_primary"]]
    assert [(r["provider"], r["default_model"]) for r in primary] == [
        ("gemini", "gem-x")
    ]


def test_the_default_provider_cannot_be_changed_in_the_database(test_client, admin):
    res = test_client.put(
        "/admin/api/provider-settings",
        json={"default_provider": "openai"},
        headers=admin,
    )
    assert res.status_code == 422


def test_connection_test_uses_the_shared_model(test_client, admin, shared, monkeypatch):
    urls = []

    def post(url, **_):
        urls.append(url)
        reply = {"candidates": [{"content": {"parts": [{"text": "Hello"}]}}]}
        return httpx.Response(200, json=reply)

    monkeypatch.setattr("rai_gateway.core.ai_provider._post", post)
    test = "/admin/api/providers/test"
    res = test_client.post(test, json={"provider": "gemini"}, headers=admin)
    assert res.status_code == 200, res.text
    assert res.json()["sample_output"] == "Hello" and "gem-x" in urls[0]
    res = test_client.post(test, json={"provider": "openai"}, headers=admin)
    assert res.status_code == 422  # another provider: which model?


def test_status_needs_an_administrator(test_client):
    assert test_client.get("/admin/api/providers/status").status_code in (401, 403)
