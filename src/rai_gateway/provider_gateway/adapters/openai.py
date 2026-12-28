"""OpenAI-compatible provider protocol adapter (network gateway step 3)."""

from __future__ import annotations

import json
import re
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
    max_output_tokens,
    normalize_usage,
    strip_route_prefix,
    turns_text,
)
from rai_gateway.provider_gateway.domain import (
    ProviderCredential,
    ProxyRequest,
    UsageConfidence,
    UsageInfo,
)
from rai_gateway.runtime_enforcement.gateway_action import (
    GatewayAction,
    GatewayActionType,
)

ROUTE_PREFIX = "/providers/openai/v1"

_OPERATION_BY_SUFFIX: dict[str, str] = {
    "chat/completions": "chat.completions",
    "responses": "responses",
    "embeddings": "embeddings",
    "models": "models.list",
}


# These send text to the provider but do not generate an answer from it.
_NOT_GENERATIVE = frozenset({"embeddings", "moderations"})


def openai_prompt_text(body: Mapping[str, Any]) -> str | None:
    """Prompt of a Chat Completions, Responses, Completions or Images request."""
    lines = [f"[system] {text}" for text in content_text(body.get("instructions"))]
    lines.extend(turns_text(body.get("messages")))
    for key in ("input", "prompt"):
        value = body.get(key)
        if isinstance(value, dict):  # a stored prompt: only its variables are sent
            variables = value.get("variables")
            value = list(variables.values()) if isinstance(variables, dict) else None
        lines.extend(turns_text([value] if isinstance(value, str) else value))
    return "\n".join(lines) or None


def openai_response_text(response: Mapping[str, Any] | None) -> str | None:
    if not response:
        return None
    parts: list[str] = []
    for choice in response.get("choices") or []:
        if isinstance(choice, dict):
            message = choice.get("message")
            parts.extend(content_text(message if message else choice.get("text")))
    output = response.get("output")
    for item in output if isinstance(output, list) else []:
        if isinstance(item, dict) and item.get("type") == "message":
            parts.extend(content_text(item.get("content")))
    return "\n".join(parts) or None


def _operation_for_path(path: str) -> str:
    suffix = strip_route_prefix(path, ROUTE_PREFIX).lstrip("/")
    if suffix in _OPERATION_BY_SUFFIX:
        return _OPERATION_BY_SUFFIX[suffix]
    if suffix.startswith("models/"):
        return "models.get"
    return suffix.split("/")[0] if suffix else "unknown"


def _model_from_request(path: str, body: dict[str, Any]) -> str | None:
    model = body.get("model")
    if isinstance(model, str) and model.strip():
        return model.strip()
    match = re.match(
        r"models/([^/]+)$", strip_route_prefix(path, ROUTE_PREFIX).lstrip("/")
    )
    if match:
        return match.group(1)
    return None


def _usage_from_openai(
    usage: Mapping[str, Any] | None, *, model: str | None = None
) -> UsageInfo | None:
    if not usage:
        return None
    prompt = usage.get("prompt_tokens")
    if prompt is None:
        prompt = usage.get("input_tokens")
    completion = usage.get("completion_tokens")
    if completion is None:
        completion = usage.get("output_tokens")
    total = usage.get("total_tokens")
    cached = None
    prompt_details = usage.get("prompt_tokens_details")
    if isinstance(prompt_details, dict):
        cached = prompt_details.get("cached_tokens")
    input_details = usage.get("input_tokens_details")
    if cached is None and isinstance(input_details, dict):
        cached = input_details.get("cached_tokens")
    reasoning = None
    completion_details = usage.get("completion_tokens_details")
    if isinstance(completion_details, dict):
        reasoning = completion_details.get("reasoning_tokens")
    output_details = usage.get("output_tokens_details")
    if reasoning is None and isinstance(output_details, dict):
        reasoning = output_details.get("reasoning_tokens")
    return normalize_usage(
        provider="openai",
        model=model,
        input_tokens=prompt if isinstance(prompt, int) else None,
        output_tokens=completion if isinstance(completion, int) else None,
        total_tokens=total if isinstance(total, int) else None,
        cached_input_tokens=cached if isinstance(cached, int) else None,
        reasoning_tokens=reasoning if isinstance(reasoning, int) else None,
        confidence=UsageConfidence.PROVIDER_REPORTED,
        provider_reported=True,
    )


class OpenAIStreamUsageCollector(StreamUsageCollector):
    def __init__(self) -> None:
        self._usage: UsageInfo | None = None
        self._model: str | None = None
        self._buffer = b""

    def feed(self, chunk: bytes) -> None:
        self._buffer += chunk
        while b"\n" in self._buffer:
            line, self._buffer = self._buffer.split(b"\n", 1)
            line = line.strip()
            if not line.startswith(b"data:"):
                continue
            payload = line[5:].strip()
            if payload == b"[DONE]":
                continue
            try:
                event = json.loads(payload)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            self._observe(event)
            nested = event.get("response")  # Responses API: response.completed
            source = nested if isinstance(nested, dict) else event
            if source.get("model"):
                self._model = str(source["model"])
            usage = source.get("usage")
            if isinstance(usage, dict):
                parsed = _usage_from_openai(usage, model=self._model)
                if parsed is not None:
                    self._usage = parsed

    def _observe(self, event: dict[str, Any]) -> None:
        """Hook for collectors that also read the text."""

    def usage(self) -> UsageInfo | None:
        return self._usage


class OpenAIStreamCollector(OpenAIStreamUsageCollector):
    """Usage and response text of a Chat Completions, Completions or Responses stream."""

    def __init__(self) -> None:
        super().__init__()
        # Choices and output items are interleaved in the stream.
        self._text: dict[Any, list[str]] = {}

    def _observe(self, event: dict[str, Any]) -> None:
        for choice in event.get("choices") or []:
            if isinstance(choice, dict):
                delta = choice.get("delta")
                for text in content_text(delta if delta else choice.get("text")):
                    self._text.setdefault(choice.get("index"), []).append(text)
        if event.get("type") in {
            "response.output_text.delta",
            "response.refusal.delta",
        }:
            key = (event.get("output_index"), event.get("content_index"))
            for text in content_text(event.get("delta")):
                self._text.setdefault(key, []).append(text)

    def text(self) -> str | None:
        return "\n".join("".join(parts) for parts in self._text.values()) or None


class OpenAIAdapter(ProviderProtocolAdapter):
    provider_name = "openai"
    passthrough_headers = (
        "openai-beta",
        "openai-organization",
        "openai-project",
        "x-stainless-arch",
        "x-stainless-lang",
        "x-stainless-os",
        "x-stainless-package-version",
        "x-stainless-runtime",
        "x-stainless-runtime-version",
    )

    def matches_request(self, request: ProxyRequest) -> bool:
        return request.path.startswith(ROUTE_PREFIX)

    def extract_governance_action(self, request: ProxyRequest) -> GatewayAction:
        body = load_json(request.body)
        operation = _operation_for_path(request.path)
        model = _model_from_request(request.path, body)
        response_format = body.get("response_format")
        metadata = body.get("metadata")
        stream = self.is_streaming(request)
        return GatewayAction(
            action_type=GatewayActionType.PROVIDER_CALL.value,
            provider=self.provider_name,
            operation=operation,
            model=model,
            declared_tools=declared_tool_names(body),
            parameters={
                "stream": stream,
                "max_output_tokens": max_output_tokens(body),
            },
            input_metadata={
                "resource_mapping": {
                    "provider": self.provider_name,
                    "model": model,
                    "operation": operation,
                    "endpoint": strip_route_prefix(request.path, ROUTE_PREFIX),
                },
                "response_format": response_format,
                "request_metadata_keys": sorted(metadata.keys())
                if isinstance(metadata, dict)
                else [],
                "tool_count": len(declared_tool_names(body)),
                "stream": stream,
            },
        )

    def upstream_url(
        self, request: ProxyRequest, credential: ProviderCredential
    ) -> str:
        suffix = strip_route_prefix(request.path, ROUTE_PREFIX)
        base = credential.base_url.rstrip("/")
        if suffix == "/":
            return base
        return f"{base}{suffix}"

    def is_streaming(self, request: ProxyRequest) -> bool:
        body = load_json(request.body)
        return bool(body.get("stream"))

    def new_stream_usage_collector(self) -> StreamUsageCollector:
        return OpenAIStreamCollector()

    def extract_prompt_text(self, request: ProxyRequest) -> str | None:
        endpoint = strip_route_prefix(request.path, ROUTE_PREFIX).strip("/")
        if endpoint in _NOT_GENERATIVE:
            return None
        return openai_prompt_text(load_json(request.body))

    def extract_response_text(
        self, response_body: Mapping[str, Any] | None
    ) -> str | None:
        return openai_response_text(response_body)

    def extract_usage(
        self, response_body: Mapping[str, Any] | None
    ) -> UsageInfo | None:
        if not response_body:
            return None
        model = response_body.get("model")
        model_s = str(model) if model else None
        usage = response_body.get("usage")
        if isinstance(usage, dict):
            return _usage_from_openai(usage, model=model_s)
        nested = response_body.get("response")
        if isinstance(nested, dict):
            nested_usage = nested.get("usage")
            if isinstance(nested_usage, dict):
                return _usage_from_openai(nested_usage, model=model_s)
        return None
