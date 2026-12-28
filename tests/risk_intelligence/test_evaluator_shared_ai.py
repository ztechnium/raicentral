"""Content rules use the RAI_AI_* model. Only the offline mock is saved per system."""

from __future__ import annotations

import json

import httpx
import pytest

from rai_gateway.core.config import settings
from rai_gateway.risk_intelligence.providers import (
    ContentEvaluatorError,
    EvaluatorRequest,
    ProviderConfig,
    get_provider,
)
from rai_gateway.risk_intelligence.service import RiskIntelligenceService

RULE_ID = "11111111-1111-1111-1111-111111111111"
RULE = {"id": RULE_ID, "title": "t", "content": "c", "effect": "DENY"}
REQUEST = EvaluatorRequest(
    content="my IBAN", content_type="INPUT", applicable_rules=[RULE]
)
VERDICT = json.dumps(
    {"evaluations": [{"rule_id": RULE_ID, "violated": True, "confidence": 0.95}]}
)


def _set(monkeypatch, **values):
    for name, value in values.items():
        monkeypatch.setattr(settings, f"rai_ai_{name}", value)


@pytest.mark.parametrize(
    "provider,url,header,reply",
    [
        (
            "openai",
            "https://api.openai.com/v1/chat/completions",
            "Authorization",
            {"choices": [{"message": {"content": VERDICT}, "finish_reason": "stop"}]},
        ),
        (
            "anthropic",
            "https://api.anthropic.com/v1/messages",
            "x-api-key",
            {"content": [{"type": "text", "text": VERDICT}]},
        ),
        (
            "gemini",
            "https://generativelanguage.googleapis.com/v1beta/models/m:generateContent",
            "x-goog-api-key",
            {"candidates": [{"content": {"parts": [{"text": VERDICT}]}}]},
        ),
    ],
)
def test_every_provider_goes_through_rai_ai(monkeypatch, provider, url, header, reply):
    _set(monkeypatch, provider=provider, model="m", api_key="k")
    seen = {}

    def post(target, *, headers, content, timeout, **_):
        seen.update(url=target, headers=headers, timeout=timeout, body=content.decode())
        return httpx.Response(200, json=reply)

    monkeypatch.setattr("rai_gateway.core.ai_provider._post", post)
    config = ProviderConfig(provider=provider, model="m", timeout_seconds=7)
    out = get_provider(provider).evaluate(REQUEST, config)
    assert out.evaluations[0].violated is True
    assert seen["url"] == url and header in seen["headers"]
    assert seen["timeout"] == 7 and "my IBAN" in seen["body"]


def test_no_connection_fails_before_any_request(monkeypatch):
    monkeypatch.setattr(
        "rai_gateway.core.ai_provider._post", lambda *a, **k: pytest.fail("no request")
    )
    monkeypatch.setattr(settings, "llm_provider_api_key", "sk-agents")
    with pytest.raises(ContentEvaluatorError, match="RAI_AI_"):
        get_provider("openai").evaluate(REQUEST, ProviderConfig("openai", "m"))


def test_a_real_provider_cannot_be_saved(db_session, runtime_stack):
    service = RiskIntelligenceService(db_session)
    system_id = runtime_stack["system"].id
    with pytest.raises(ValueError, match="RAI_AI_"):
        service.upsert_evaluator_config(
            ai_system_id=system_id, provider="openai", model="m"
        )
    assert service.get_evaluator_config(system_id)["status"] == "NOT_ACTIVE"


def test_a_key_sent_to_the_api_is_refused():
    from pydantic import ValidationError

    from rai_gateway.risk_intelligence.api import EvaluatorConfigUpsert

    with pytest.raises(ValidationError):
        EvaluatorConfigUpsert(provider="mock", model="m", api_key="sk-x")
