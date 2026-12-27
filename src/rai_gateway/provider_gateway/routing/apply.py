"""Apply a selected route candidate onto a ProxyRequest (RAI-WP19)."""

from __future__ import annotations

import json
import re
from typing import Any

from rai_gateway.provider_gateway.domain import ProxyRequest
from rai_gateway.provider_gateway.routing.domain import RouteCandidate

# /providers/{name}/...  — name may include hyphens (azure-openai).
_PROVIDER_PATH = re.compile(r"^(/providers/)([^/]+)(/.*)?$", re.I)

_BEDROCK_MODEL_PATH = re.compile(r"^(/providers/bedrock/model/).+(/[^/]+)$")

# Map catalog/provider_name values onto URL path segments used by adapters.
_PROVIDER_PATH_SEGMENT = {
    "openai": "openai",
    "anthropic": "anthropic",
    "azure_openai": "azure-openai",
    "google_ai": "google-ai",
    "vertex": "vertex-ai",
    "bedrock": "bedrock",
    "ollama": "ollama",
}


def provider_path_segment(provider: str) -> str:
    key = provider.strip().lower().replace("-", "_")
    return _PROVIDER_PATH_SEGMENT.get(key, provider.strip().lower())


def apply_candidate(request: ProxyRequest, candidate: RouteCandidate) -> ProxyRequest:
    """Return a shallow-copied request with model (and provider path) rewritten."""
    path = _rewrite_provider_path(request.path, candidate.provider)
    bedrock = _BEDROCK_MODEL_PATH.match(path)
    if bedrock:  # the model is in the path; Bedrock refuses unknown body fields
        path = f"{bedrock.group(1)}{candidate.model_name}{bedrock.group(2)}"
        body = request.body
    else:
        body = _rewrite_model_body(request.body, candidate.model_name)
    headers = dict(request.headers)
    headers["x-rai-route-provider"] = candidate.provider
    headers["x-rai-route-model"] = candidate.model_name
    return ProxyRequest(
        method=request.method,
        path=path,
        headers=headers,
        body=body,
        query=request.query,
        client_host=request.client_host,
    )


def _rewrite_provider_path(path: str, provider: str) -> str:
    match = _PROVIDER_PATH.match(path)
    if not match:
        return path
    segment = provider_path_segment(provider)
    suffix = match.group(3) or ""
    # Preserve /v1 when present for openai-like mounts; bedrock has no v1 in prefix.
    return f"{match.group(1)}{segment}{suffix}"


def _rewrite_model_body(body: bytes, model_name: str) -> bytes:
    if not body:
        return body
    try:
        parsed: Any = json.loads(body)
    except (ValueError, TypeError):
        return body
    if not isinstance(parsed, dict):
        return body
    changed = False
    if "model" in parsed:
        parsed["model"] = model_name
        changed = True
    # Anthropic Messages uses model at top-level too; Gemini sometimes uses model
    # in the path — body rewrite still helps OpenAI-compatible mounts.
    if not changed:
        parsed["model"] = model_name
        changed = True
    if not changed:
        return body
    return json.dumps(parsed, separators=(",", ":")).encode("utf-8")
