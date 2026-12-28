"""Anthropic Messages API adapter."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from rai_gateway.provider_gateway.adapters.base import (
    ProviderProtocolAdapter,
    StreamUsageCollector,
)
from rai_gateway.provider_gateway.adapters.common import (
    content_text,
    declared_tool_names,
    load_json,
    strip_route_prefix,
    turns_text,
    usage_from_mapping,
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

ROUTE_PREFIX = "/providers/anthropic/v1"


def _anthropic_usage_from_event(event: dict[str, Any]) -> UsageInfo | None:
    usage = event.get("usage")
    if isinstance(usage, dict):
        return usage_from_mapping(
            usage,
            provider="anthropic",
            model=str(event["model"]) if event.get("model") else None,
            input_key="input_tokens",
            output_key="output_tokens",
            cached_key="cache_read_input_tokens",
        )
    message = event.get("message")
    if isinstance(message, dict):
        return _anthropic_usage_from_event(message)
    return None


def anthropic_prompt_text(body: Mapping[str, Any]) -> str | None:
    """Prompt of a Messages request, or of every request in a Message Batch."""
    lines = [f"[system] {text}" for text in content_text(body.get("system"))]
    lines.extend(turns_text(body.get("messages")))
    lines.extend(content_text(body.get("prompt")))  # legacy /v1/complete
    requests = body.get("requests")
    for item in requests if isinstance(requests, list) else []:
        params = item.get("params") if isinstance(item, dict) else None
        if isinstance(params, dict):
            lines.extend(filter(None, [anthropic_prompt_text(params)]))
    return "\n".join(lines) or None


def anthropic_response_text(response: Mapping[str, Any] | None) -> str | None:
    if not response:
        return None
    parts = [*content_text(response.get("content"))]
    parts.extend(content_text(response.get("completion")))
    return "\n".join(parts) or None


class AnthropicStreamCollector(StreamUsageCollector):
    """Usage and response text of a Messages stream."""

    def __init__(self) -> None:
        self._usage: UsageInfo | None = None
        self._text: dict[Any, list[str]] = {}
        self._buffer = b""

    def feed(self, chunk: bytes) -> None:
        self._buffer += chunk
        while b"\n" in self._buffer:
            line, self._buffer = self._buffer.split(b"\n", 1)
            line = line.strip()
            if not line.startswith(b"data:"):
                continue
            try:
                event = json.loads(line[5:])
            except ValueError:
                continue
            if isinstance(event, dict):
                self._observe(event)

    def _observe(self, event: dict[str, Any]) -> None:
        delta = event.get("delta")
        if isinstance(delta, dict) and isinstance(delta.get("text"), str):
            self._text.setdefault(event.get("index"), []).append(delta["text"])
        parsed = _anthropic_usage_from_event(event)
        if parsed is None:
            return
        if self._usage is None:
            self._usage = parsed
            return
        # message_start reports the input, message_delta the final output count.
        for name in ("model", "input_tokens", "output_tokens", "cached_input_tokens"):
            value = getattr(parsed, name)
            if value is not None:
                setattr(self._usage, name, value)

    def usage(self) -> UsageInfo | None:
        return self._usage

    def text(self) -> str | None:
        return "\n".join("".join(parts) for parts in self._text.values()) or None


class AnthropicAdapter(ProviderProtocolAdapter):
    provider_name = "anthropic"
    passthrough_headers = (
        "anthropic-beta",
        "anthropic-dangerous-direct-browser-access",
    )

    def matches_request(self, request: ProxyRequest) -> bool:
        return request.path.startswith(ROUTE_PREFIX)

    def extract_governance_action(self, request: ProxyRequest) -> GatewayAction:
        body = load_json(request.body)
        model = body.get("model")
        model_s = str(model).strip() if isinstance(model, str) else None
        max_tokens = body.get("max_tokens")
        stream = self.is_streaming(request)
        system_present = bool(body.get("system"))
        return GatewayAction(
            action_type=GatewayActionType.PROVIDER_CALL.value,
            provider=self.provider_name,
            operation="messages",
            model=model_s,
            declared_tools=declared_tool_names(body),
            parameters={
                "stream": stream,
                "max_tokens": max_tokens if isinstance(max_tokens, int) else None,
                "system_present": system_present,
            },
            input_metadata={
                "resource_mapping": {
                    "provider": self.provider_name,
                    "model": model_s,
                    "endpoint": strip_route_prefix(request.path, ROUTE_PREFIX),
                },
                "stream": stream,
                "tool_count": len(declared_tool_names(body)),
            },
        )

    def upstream_url(
        self, request: ProxyRequest, credential: ProviderCredential
    ) -> str:
        suffix = strip_route_prefix(request.path, ROUTE_PREFIX)
        base = credential.base_url.rstrip("/")
        # The route prefix already consumed "/v1", and the default base URL
        # (https://api.anthropic.com) has none. Anthropic serves /v1/messages, so
        # re-add the version unless the configured base URL already ends with it.
        if not base.endswith("/v1"):
            base = f"{base}/v1"
        return f"{base}{suffix}"

    def is_streaming(self, request: ProxyRequest) -> bool:
        return bool(load_json(request.body).get("stream"))

    def new_stream_usage_collector(self) -> StreamUsageCollector:
        return AnthropicStreamCollector()

    def extract_prompt_text(self, request: ProxyRequest) -> str | None:
        endpoint = strip_route_prefix(request.path, ROUTE_PREFIX).strip("/")
        if endpoint == "messages/count_tokens":
            return None  # generates nothing; the message itself is checked when sent
        return anthropic_prompt_text(load_json(request.body))

    def extract_response_text(
        self, response_body: Mapping[str, Any] | None
    ) -> str | None:
        return anthropic_response_text(response_body)

    def extract_usage(
        self, response_body: Mapping[str, Any] | None
    ) -> UsageInfo | None:
        if not response_body:
            return None
        usage = response_body.get("usage")
        model = response_body.get("model")
        if isinstance(usage, dict):
            parsed = usage_from_mapping(
                usage,
                provider="anthropic",
                model=str(model) if model else None,
                input_key="input_tokens",
                output_key="output_tokens",
                cached_key="cache_read_input_tokens",
            )
            if parsed is not None:
                return parsed
        return None
