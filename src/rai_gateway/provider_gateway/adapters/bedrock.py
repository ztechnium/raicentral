"""AWS Bedrock Runtime adapter (Converse and InvokeModel).

The model is part of the URL (``/model/{modelId}/{operation}``), so that is what policy
decides on; a model named in the body has no effect upstream and is ignored.
"""

from __future__ import annotations

import base64
import re
from collections.abc import Iterator, Mapping
from typing import Any
from urllib.parse import quote, unquote

from rai_gateway.core.config import settings
from rai_gateway.provider_gateway import errors
from rai_gateway.provider_gateway.adapters.base import (
    ProviderProtocolAdapter,
    StreamUsageCollector,
)
from rai_gateway.provider_gateway.adapters.common import (
    load_json,
    normalize_usage,
    strip_route_prefix,
)
from rai_gateway.provider_gateway.domain import (
    ProviderCredential,
    ProxyRequest,
    UsageConfidence,
    UsageInfo,
)
from rai_gateway.provider_gateway.headers import (
    filter_inbound_headers,
    inject_gateway_headers,
)
from rai_gateway.runtime_enforcement.gateway_action import (
    GatewayAction,
    GatewayActionType,
)

ROUTE_PREFIX = "/providers/bedrock"
_ROUTE = re.compile(
    r"^/model/(?P<model>.+)/(?P<operation>converse|converse-stream|invoke|"
    r"invoke-with-response-stream)$"
)
_MODEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.:_/-]*$")
_STREAMING = frozenset({"converse-stream", "invoke-with-response-stream"})


def parse_route(path: str) -> tuple[str, str]:
    """``(model, operation)`` of a Bedrock Runtime path, or a 404."""
    match = _ROUTE.match(strip_route_prefix(path, ROUTE_PREFIX))
    model = unquote(match.group("model")) if match else ""
    if match is None or not _MODEL_ID.match(model) or ".." in model:
        raise errors.ProviderGatewayError(
            404,
            "BEDROCK_OPERATION_UNSUPPORTED",
            "Use /providers/bedrock/model/{modelId}/ followed by converse, "
            "converse-stream, invoke or invoke-with-response-stream",
        )
    return model, match.group("operation")


def _int(source: Any, *keys: str) -> int | None:
    if not isinstance(source, dict):
        return None
    for key in keys:
        value = source.get(key)
        if isinstance(value, int):
            return value
    return None


def _usage(
    inp: int | None,
    out: int | None,
    total: int | None = None,
    cached: int | None = None,
) -> UsageInfo | None:
    if total is None and inp is not None and out is not None:
        total = inp + out
    return normalize_usage(
        provider="bedrock",
        model=None,
        input_tokens=inp,
        output_tokens=out,
        total_tokens=total,
        cached_input_tokens=cached,
        confidence=UsageConfidence.PROVIDER_REPORTED,
        provider_reported=True,
    )


def _usage_from_bedrock(response: Mapping[str, Any] | None) -> UsageInfo | None:
    """Converse and Nova, Anthropic, Llama and Titan bodies."""
    if not response:
        return None
    usage = response.get("usage")
    if isinstance(usage, dict):
        return _usage(
            _int(usage, "inputTokens", "input_tokens", "prompt_tokens"),
            _int(usage, "outputTokens", "output_tokens", "completion_tokens"),
            _int(usage, "totalTokens", "total_tokens"),
            _int(usage, "cacheReadInputTokens", "cache_read_input_tokens"),
        )
    results = response.get("results")
    first = results[0] if isinstance(results, list) and results else None
    return _usage(
        _int(response, "prompt_token_count", "inputTextTokenCount"),
        _int(response, "generation_token_count") or _int(first, "tokenCount"),
    )


def _content_text(content: Any) -> Iterator[str]:
    if isinstance(content, str):
        yield content
    elif isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and isinstance(block.get("text"), str):
                yield block["text"]


def _response_text(body: Mapping[str, Any]) -> str | None:
    parts: list[str] = []
    output = body.get("output")
    if isinstance(output, dict) and isinstance(output.get("message"), dict):
        parts.extend(_content_text(output["message"].get("content")))
    parts.extend(_content_text(body.get("content")))
    if isinstance(body.get("generation"), str):
        parts.append(body["generation"])
    for key, field in (
        ("results", "outputText"),
        ("outputs", "text"),
        ("completions", "text"),
    ):
        for item in body.get(key) or []:
            if isinstance(item, dict) and isinstance(item.get(field), str):
                parts.append(item[field])
    for choice in body.get("choices") or []:
        message = choice.get("message") if isinstance(choice, dict) else None
        if isinstance(message, dict):
            parts.extend(_content_text(message.get("content")))
    return "\n".join(parts) or None


class BedrockStreamCollector(StreamUsageCollector):
    """Reads usage and text from the binary AWS event stream."""

    def __init__(self) -> None:
        from botocore.eventstream import EventStreamBuffer

        self._buffer = EventStreamBuffer()
        self._input: int | None = None
        self._output: int | None = None
        self._total: int | None = None
        self._cached: int | None = None
        self._text: list[str] = []

    def feed(self, chunk: bytes) -> None:
        self._buffer.add_data(chunk)
        for message in self._buffer:
            event = load_json(message.payload)
            if isinstance(event.get("bytes"), str):  # InvokeModel wraps the model's own
                event = load_json(base64.b64decode(event["bytes"]))
            self._observe(event)

    def _observe(self, event: dict[str, Any]) -> None:
        start = event.get("message")
        for source in (start if isinstance(start, dict) else {}, event):
            usage = _usage_from_bedrock(source)
            if usage is not None:
                self._merge(usage)
        metrics = event.get("amazon-bedrock-invocationMetrics")
        if isinstance(metrics, dict):
            self._input = _int(metrics, "inputTokenCount") or self._input
            self._output = _int(metrics, "outputTokenCount") or self._output
            self._total = None
        delta = event.get("delta")
        if isinstance(delta, dict) and isinstance(delta.get("text"), str):
            self._text.append(delta["text"])
        for key in ("generation", "outputText"):
            if isinstance(event.get(key), str):
                self._text.append(event[key])

    def _merge(self, usage: UsageInfo) -> None:
        if usage.input_tokens is not None:
            self._input = usage.input_tokens
        if usage.output_tokens is not None:
            self._output = usage.output_tokens
        if usage.cached_input_tokens is not None:
            self._cached = usage.cached_input_tokens
        self._total = None

    def usage(self) -> UsageInfo | None:
        return _usage(self._input, self._output, self._total, self._cached)

    def text(self) -> str | None:
        return "".join(self._text) or None


class BedrockAdapter(ProviderProtocolAdapter):
    provider_name = "bedrock"
    passthrough_headers = (
        "x-amzn-bedrock-accept",
        "x-amzn-bedrock-guardrailidentifier",
        "x-amzn-bedrock-guardrailversion",
        "x-amzn-bedrock-trace",
        "x-amzn-bedrock-performanceconfig-latency",
    )

    def matches_request(self, request: ProxyRequest) -> bool:
        return request.path.startswith(f"{ROUTE_PREFIX}/")

    def extract_governance_action(self, request: ProxyRequest) -> GatewayAction:
        model, operation = parse_route(request.path)
        region = settings.aws_region
        stream = operation in _STREAMING
        tools = load_json(request.body).get("toolConfig")
        specs = tools.get("tools") if isinstance(tools, dict) else None
        return GatewayAction(
            action_type=GatewayActionType.PROVIDER_CALL.value,
            provider=self.provider_name,
            operation="converse" if operation.startswith("converse") else "invoke",
            model=model,
            declared_tools=[
                str(t["toolSpec"]["name"])
                for t in specs or []
                if isinstance(t, dict)
                and isinstance(t.get("toolSpec"), dict)
                and t["toolSpec"].get("name")
            ],
            parameters={"stream": stream, "region": region},
            input_metadata={
                "resource_mapping": {
                    "provider": self.provider_name,
                    "model": model,
                    "region": region,
                    "inference_profile": model
                    if "inference-profile/" in model
                    else None,
                    "endpoint": strip_route_prefix(request.path, ROUTE_PREFIX),
                },
                "stream": stream,
            },
        )

    def upstream_url(
        self, request: ProxyRequest, credential: ProviderCredential
    ) -> str:
        model, operation = parse_route(request.path)
        return (
            f"{credential.base_url.rstrip('/')}/model/{quote(model, safe='')}"
            f"/{operation}"
        )

    def upstream_headers(
        self, request: ProxyRequest, credential: ProviderCredential
    ) -> dict[str, str]:
        safe = filter_inbound_headers(
            request.headers, extra_allowed=self.passthrough_headers
        )
        if credential.signer is None:
            return inject_gateway_headers(safe, credential.headers)
        # Only what must be signed: proxies on the way may change the rest.
        signed = {
            k: v
            for k, v in safe.items()
            if k == "content-type" or k.startswith("x-amzn-bedrock-")
        }
        return inject_gateway_headers(
            safe,
            credential.signer.sign(
                request.method,
                self.upstream_url(request, credential),
                signed,
                request.body,
            ),
        )

    def is_streaming(self, request: ProxyRequest) -> bool:
        return request.path.rsplit("/", 1)[-1] in _STREAMING

    def new_stream_usage_collector(self) -> StreamUsageCollector:
        return BedrockStreamCollector()

    def extract_prompt_text(self, request: ProxyRequest) -> str | None:
        body = load_json(request.body)
        parts = list(_content_text(body.get("system")))
        for message in body.get("messages") or []:
            if isinstance(message, dict):
                parts.extend(_content_text(message.get("content")))
        for key in ("prompt", "inputText"):
            if isinstance(body.get(key), str):
                parts.append(body[key])
        return "\n".join(parts) or None

    def extract_response_text(
        self, response_body: Mapping[str, Any] | None
    ) -> str | None:
        return _response_text(response_body) if response_body else None

    def extract_usage(
        self, response_body: Mapping[str, Any] | None
    ) -> UsageInfo | None:
        return _usage_from_bedrock(response_body)
