"""Content-evaluator endpoints must be http(s)."""

from __future__ import annotations

import pytest

from rai_gateway.risk_intelligence import providers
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
    def no_network():
        raise AssertionError("no request may be made")

    monkeypatch.setattr(providers, "_http_client", no_network)
    config = ProviderConfig(provider="openai_compatible", model="m", base_url=base_url)
    with pytest.raises(ContentEvaluatorError, match="must use http or https"):
        OpenAICompatibleContentEvaluator().evaluate(_request(), config)
