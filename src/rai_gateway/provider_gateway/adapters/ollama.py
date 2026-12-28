"""Ollama local provider adapter: OpenAI-compatible and native (``/api/...``) calls."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from rai_gateway.core.config import settings
from rai_gateway.provider_gateway.adapters.base import ProviderProtocolAdapter
from rai_gateway.provider_gateway.adapters.common import (
    content_text,
    declared_tool_names,
    load_json,
    max_output_tokens,
    strip_route_prefix,
)
from rai_gateway.provider_gateway.adapters.openai import (
    OpenAIStreamUsageCollector,
    _usage_from_openai,
    openai_prompt_text,
    openai_response_text,
)
from rai_gateway.provider_gateway.domain import (
    ProviderCredential,
    ProxyRequest,
    UsageInfo,
)
from rai_gateway.runtime_enforcement.gateway_action import (
    GatewayAction,
    GatewayActionType,
)

ROUTE_PREFIX = "/providers/ollama/v1"
# These send text to the model but do not generate an answer from it.
_NOT_GENERATIVE = frozenset(
    {"embeddings", "v1/embeddings", "api/embed", "api/embeddings"}
)


def _endpoint(request: ProxyRequest) -> str:
    return strip_route_prefix(request.path, ROUTE_PREFIX).strip("/")


def _native_usage(body: Mapping[str, Any]) -> UsageInfo | None:
    prompt = body.get("prompt_eval_count")
    completion = body.get("eval_count")
    if not isinstance(prompt, int) and not isinstance(completion, int):
        return None
    return _usage_from_openai(
        {
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": (prompt or 0) + (completion or 0),
        }
    )


class OllamaStreamCollector(OpenAIStreamUsageCollector):
    """Also reads the native stream: one JSON object per line, without ``data:``."""

    def _payload(self, line: bytes) -> bytes | None:
        return line if line.startswith(b"{") else super()._payload(line)

    def _observe(self, event: dict[str, Any]) -> None:
        super()._observe(event)
        self._add("native", event.get("message"))
        if isinstance(event.get("response"), str):
            self._add("native", event["response"])
        self._usage = _native_usage(event) or self._usage


class OllamaAdapter(ProviderProtocolAdapter):
    provider_name = "ollama"

    def matches_request(self, request: ProxyRequest) -> bool:
        if not request.path.startswith(ROUTE_PREFIX):
            return False
        return settings.provider_gateway_ollama_enabled

    def extract_governance_action(self, request: ProxyRequest) -> GatewayAction:
        body = load_json(request.body)
        model = body.get("model")
        model_s = str(model).strip() if isinstance(model, str) else None
        rel = strip_route_prefix(request.path, ROUTE_PREFIX).lstrip("/")
        operation = rel.split("/")[0] if rel else "unknown"
        stream = self.is_streaming(request)
        return GatewayAction(
            action_type=GatewayActionType.PROVIDER_CALL.value,
            provider=self.provider_name,
            operation=operation,
            model=model_s,
            declared_tools=declared_tool_names(body),
            parameters={"stream": stream, "max_output_tokens": max_output_tokens(body)},
            input_metadata={
                "resource_mapping": {
                    "provider": self.provider_name,
                    "model": model_s,
                    "endpoint": settings.ollama_endpoint,
                    "allowlisted": True,
                },
                "local_provider": True,
                "stream": stream,
            },
        )

    def upstream_url(
        self, request: ProxyRequest, credential: ProviderCredential
    ) -> str:
        suffix = strip_route_prefix(request.path, ROUTE_PREFIX)
        base = credential.base_url.rstrip("/")
        # OLLAMA_ENDPOINT is normally the server root (http://localhost:11434), and
        # Ollama serves the OpenAI-compatible API under /v1.
        if not base.endswith("/v1") and not suffix.startswith(("/v1/", "/api/")):
            base = f"{base}/v1"
        return f"{base}{suffix}"

    def is_streaming(self, request: ProxyRequest) -> bool:
        # Native generation streams unless told not to.
        default = _endpoint(request) in {"api/chat", "api/generate"}
        return bool(load_json(request.body).get("stream", default))

    def new_stream_usage_collector(self):
        return OllamaStreamCollector()

    def extract_prompt_text(self, request: ProxyRequest) -> str | None:
        if _endpoint(request) in _NOT_GENERATIVE:
            return None
        body = load_json(request.body)
        lines = [f"[system] {text}" for text in content_text(body.get("system"))]
        lines.extend(filter(None, [openai_prompt_text(body)]))
        return "\n".join(lines) or None

    def extract_response_text(
        self, response_body: Mapping[str, Any] | None
    ) -> str | None:
        if not response_body:
            return None
        parts = [openai_response_text(response_body)]
        parts.extend(content_text(response_body.get("message")))
        if isinstance(response_body.get("response"), str):
            parts.append(response_body["response"])
        return "\n".join(filter(None, parts)) or None

    def extract_usage(
        self, response_body: Mapping[str, object] | None
    ) -> UsageInfo | None:
        if not response_body:
            return None
        usage = response_body.get("usage")
        if isinstance(usage, dict):
            return _usage_from_openai(usage)
        return _native_usage(response_body)
