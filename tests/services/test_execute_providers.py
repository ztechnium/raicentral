"""Bedrock and Vertex in ``/v1/execute``: no SDK needed, native requests."""

from __future__ import annotations

import json

import httpx
import pytest

from rai_gateway.core.config import settings
from rai_gateway.provider_gateway.credentials import aws, gcp_token
from rai_gateway.services import llm_providers
from rai_gateway.services.llm_providers import get_llm_provider


@pytest.fixture()
def upstream(monkeypatch):
    seen: list[httpx.Request] = []
    replies: list[dict] = []
    real = httpx.AsyncClient

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=replies.pop(0))

    monkeypatch.setattr(
        llm_providers.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(handler), **kw),
    )
    return seen, replies


async def test_bedrock_calls_converse_signed(upstream, monkeypatch) -> None:
    seen, replies = upstream
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIDTEST")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "s")
    monkeypatch.setattr(settings, "aws_region", "eu-west-1")
    aws.aws_credential_provider.reset()
    replies.append(
        {
            "output": {"message": {"content": [{"text": "Hi "}, {"text": "Sam"}]}},
            "usage": {"inputTokens": 3, "outputTokens": 2},
        }
    )
    result = await get_llm_provider("bedrock").generate(
        "Greet {name}", {"name": "Sam"}, "meta.llama3-70b-instruct-v1:0"
    )
    aws.aws_credential_provider.reset()
    assert result["output"] == "Hi Sam"
    assert result["usage"] == {"prompt_tokens": 3, "completion_tokens": 2}
    assert seen[0].url.raw_path == b"/model/meta.llama3-70b-instruct-v1%3A0/converse"
    assert seen[0].headers["authorization"].startswith("AWS4-HMAC-SHA256 ")
    body = json.loads(seen[0].content)
    assert body["messages"][0]["content"] == [{"text": "Greet Sam"}]


async def test_vertex_calls_generate_content(upstream, monkeypatch) -> None:
    seen, replies = upstream
    monkeypatch.setattr(settings, "gcp_project_id", "proj")
    monkeypatch.setattr(settings, "gcp_location", "global")
    monkeypatch.setattr(gcp_token.gcp_token_provider, "get_token", lambda: "tok")
    replies.append(
        {
            "candidates": [{"content": {"parts": [{"text": "Hello"}]}}],
            "usageMetadata": {"promptTokenCount": 3, "candidatesTokenCount": 1},
        }
    )
    replies.append({"candidates": []})
    provider = get_llm_provider("vertex")
    result = await provider.generate("Hi", {}, "gemini-2.0-flash-001")
    assert result["output"] == "Hello"
    assert str(seen[0].url) == (
        "https://aiplatform.googleapis.com/v1/projects/proj/locations/global/"
        "publishers/google/models/gemini-2.0-flash-001:generateContent"
    )
    assert seen[0].headers["authorization"] == "Bearer tok"
    with pytest.raises(RuntimeError):
        await provider.generate("Hi", {}, "gemini-2.0-flash-001")


async def test_vertex_needs_a_project(monkeypatch) -> None:
    monkeypatch.setattr(settings, "gcp_project_id", None)
    with pytest.raises(RuntimeError, match="GCP_PROJECT_ID"):
        await get_llm_provider("vertex").generate("Hi", {}, "gemini-2.0-flash-001")
