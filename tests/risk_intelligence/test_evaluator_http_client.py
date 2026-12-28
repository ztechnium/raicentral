"""The content evaluators share one HTTP client and keep their error contract."""

from __future__ import annotations

import json

import httpx
import pytest

from rai_gateway.risk_intelligence import providers
from rai_gateway.risk_intelligence.providers import (
    ContentEvaluatorError,
    EvaluatorRequest,
    GeminiContentEvaluator,
    OpenAICompatibleContentEvaluator,
    ProviderConfig,
)

RULE_ID = "11111111-1111-1111-1111-111111111111"
VERDICT = json.dumps(
    {"evaluations": [{"rule_id": RULE_ID, "violated": True, "confidence": 0.95}]}
)


def _evaluate(monkeypatch, respond, evaluator=None, **config):
    client = httpx.Client(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(providers, "_http_client", lambda: client)
    return (evaluator or OpenAICompatibleContentEvaluator()).evaluate(
        EvaluatorRequest(
            content="hi",
            content_type="INPUT",
            applicable_rules=[
                {"id": RULE_ID, "title": "t", "content": "c", "effect": "DENY"}
            ],
        ),
        ProviderConfig(
            **{
                "provider": "openai_compatible",
                "model": "m",
                "api_key": "secret-key",
                "base_url": "https://evaluator.test/v1",
                **config,
            }
        ),
    )


def _ok(_request):
    return httpx.Response(200, json={"choices": [{"message": {"content": VERDICT}}]})


def test_client_is_shared_between_evaluations():
    assert providers._http_client() is providers._http_client()


@pytest.mark.parametrize(
    "closed", [httpx.RemoteProtocolError("disconnected"), httpx.ReadError("reset")]
)
def test_connection_closed_while_idle_is_retried_once(monkeypatch, closed):
    calls = []

    def respond(request):
        calls.append(request)
        if len(calls) == 1:
            raise closed
        return _ok(request)

    result = _evaluate(monkeypatch, respond)
    assert len(calls) == 2
    assert result.evaluations[0].violated is True


@pytest.mark.parametrize(
    ("failure", "failure_type", "message"),
    [
        (httpx.ReadTimeout("slow"), "EVALUATOR_TIMEOUT", "timed out"),
        (httpx.ConnectError("refused"), "EVALUATOR_UNAVAILABLE", "unavailable"),
        (httpx.RemoteProtocolError("gone"), "EVALUATOR_UNAVAILABLE", "unavailable"),
    ],
)
def test_transport_failures_are_typed(monkeypatch, failure, failure_type, message):
    def respond(_request):
        raise failure

    with pytest.raises(ContentEvaluatorError, match=message) as caught:
        _evaluate(monkeypatch, respond)
    assert caught.value.failure_type == failure_type


def test_http_error_carries_status_and_detail(monkeypatch):
    with pytest.raises(ContentEvaluatorError, match="HTTP 429: quota") as caught:
        _evaluate(monkeypatch, lambda _r: httpx.Response(429, text="quota"))
    assert caught.value.failure_type == "EVALUATOR_UNAVAILABLE"


def test_gemini_key_is_sent_in_a_header_and_never_in_the_url(monkeypatch):
    seen = {}

    def respond(request):
        seen["url"], seen["key"] = str(request.url), request.headers["x-goog-api-key"]
        return httpx.Response(
            200, json={"candidates": [{"content": {"parts": [{"text": VERDICT}]}}]}
        )

    _evaluate(monkeypatch, respond, GeminiContentEvaluator(), provider="gemini")
    assert seen["key"] == "secret-key"
    assert "secret-key" not in seen["url"]
