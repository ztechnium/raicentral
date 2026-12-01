"""Content-evaluator endpoints must be http(s); urllib would also open file:// URLs."""

from __future__ import annotations

import urllib.request

import pytest

from rai_gateway.risk_intelligence.providers import (
    ContentEvaluatorError,
    EvaluatorRequest,
    OpenAICompatibleContentEvaluator,
    ProviderConfig,
)


def _request() -> EvaluatorRequest:
    return EvaluatorRequest(content="hi", content_type="text", applicable_rules=[])


@pytest.mark.parametrize(
    "base_url", ["file:///etc", "ftp://example.com/v1", "gopher://x"]
)
def test_non_http_endpoint_is_refused_before_any_request(monkeypatch, base_url):
    def no_network(*_args, **_kwargs):
        raise AssertionError("urlopen must not be called")

    monkeypatch.setattr(urllib.request, "urlopen", no_network)
    config = ProviderConfig(provider="openai_compatible", model="m", base_url=base_url)
    with pytest.raises(ContentEvaluatorError, match="must use http or https"):
        OpenAICompatibleContentEvaluator().evaluate(_request(), config)
