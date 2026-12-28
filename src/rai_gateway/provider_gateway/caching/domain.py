"""Domain types for gateway exact/semantic response caching (RAI-WP21)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any
from uuid import UUID

from rai_gateway.runtime_enforcement.gateway_action import GatewayDecision


class CacheMode(StrEnum):
    EXACT = "exact"
    SEMANTIC = "semantic"


@dataclass(frozen=True)
class CacheHit:
    mode: CacheMode
    status_code: int
    headers: dict[str, str]
    body: bytes
    policy_fingerprint: str
    cache_epoch: int
    similarity: float | None = None
    usage: dict[str, Any] | None = None

    def response_headers(self) -> dict[str, str]:
        out = dict(self.headers)
        out["x-rai-cache"] = self.mode.value
        if self.similarity is not None:
            out["x-rai-cache-similarity"] = f"{self.similarity:.4f}"
        return out


@dataclass
class CacheEntryPayload:
    status_code: int
    headers: dict[str, str]
    body_b64: str
    policy_fingerprint: str
    cache_epoch: int
    provider: str
    model: str
    operation: str
    params_digest: str
    body_sha256: str
    embedding: list[float] | None = None
    prompt_fingerprint: str | None = None
    usage: dict[str, Any] | None = None
    stored_at_unix: float = 0.0
    ttl_seconds: float = 0.0
    expires_at_unix: float = 0.0

    def to_wire(self) -> dict[str, Any]:
        return {
            "status_code": self.status_code,
            "headers": self.headers,
            "body_b64": self.body_b64,
            "policy_fingerprint": self.policy_fingerprint,
            "cache_epoch": self.cache_epoch,
            "provider": self.provider,
            "model": self.model,
            "operation": self.operation,
            "params_digest": self.params_digest,
            "body_sha256": self.body_sha256,
            "embedding": self.embedding,
            "prompt_fingerprint": self.prompt_fingerprint,
            "usage": self.usage,
            "stored_at_unix": self.stored_at_unix,
            "ttl_seconds": self.ttl_seconds,
            "expires_at_unix": self.expires_at_unix,
        }

    @classmethod
    def from_wire(cls, wire: dict[str, Any]) -> CacheEntryPayload:
        return cls(
            status_code=int(wire["status_code"]),
            headers=dict(wire.get("headers") or {}),
            body_b64=str(wire["body_b64"]),
            policy_fingerprint=str(wire["policy_fingerprint"]),
            cache_epoch=int(wire.get("cache_epoch") or 0),
            provider=str(wire.get("provider") or ""),
            model=str(wire.get("model") or ""),
            operation=str(wire.get("operation") or ""),
            params_digest=str(wire.get("params_digest") or ""),
            body_sha256=str(wire.get("body_sha256") or ""),
            embedding=list(wire["embedding"])
            if isinstance(wire.get("embedding"), list)
            else None,
            prompt_fingerprint=wire.get("prompt_fingerprint"),
            usage=dict(wire["usage"]) if isinstance(wire.get("usage"), dict) else None,
            stored_at_unix=float(wire.get("stored_at_unix") or 0),
            ttl_seconds=float(wire.get("ttl_seconds") or 0),
            expires_at_unix=float(wire.get("expires_at_unix") or 0),
        )


@dataclass
class CachePolicyView:
    tenant_id: UUID
    exact_enabled: bool = True
    semantic_enabled: bool = False
    ttl_seconds: int = 300
    semantic_threshold: float = 0.92
    max_entries: int = 1000
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "tenant_id": str(self.tenant_id),
            "exact_enabled": self.exact_enabled,
            "semantic_enabled": self.semantic_enabled,
            "ttl_seconds": self.ttl_seconds,
            "semantic_threshold": self.semantic_threshold,
            "max_entries": self.max_entries,
            "metadata": self.metadata,
        }


@dataclass
class CacheStats:
    hits_exact: int = 0
    hits_semantic: int = 0
    misses: int = 0
    stores: int = 0
    invalidations: int = 0
    revalidation_rejects: int = 0
    cross_tenant_blocked: int = 0
    backend: str = "memory"
    cache_epoch: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "hits_exact": self.hits_exact,
            "hits_semantic": self.hits_semantic,
            "misses": self.misses,
            "stores": self.stores,
            "invalidations": self.invalidations,
            "revalidation_rejects": self.revalidation_rejects,
            "cross_tenant_blocked": self.cross_tenant_blocked,
            "backend": self.backend,
            "cache_epoch": self.cache_epoch,
        }


def policy_fingerprint(decision: GatewayDecision) -> str:
    """Fingerprint of the governing decision that must match for a cache hit."""
    material = {
        "decision": decision.decision,
        "policy_version": decision.policy_version or "",
        "authority_snapshot_id": decision.authority_snapshot_id or "",
        "mode": decision.mode,
        "reason_codes": sorted(decision.reason_codes or []),
    }
    raw = json.dumps(material, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def params_digest(payload: dict[str, Any] | None) -> str:
    """Stable digest of generation params that affect output (not the prompt)."""
    if not payload:
        return hashlib.sha256(b"{}").hexdigest()
    interesting = {
        k: payload.get(k)
        for k in (
            "temperature",
            "top_p",
            "top_k",
            "max_tokens",
            "max_completion_tokens",
            "max_output_tokens",
            "n",
            "seed",
            "stop",
            "response_format",
            "tools",
            "tool_choice",
            "functions",
            "function_call",
        )
        if k in payload
    }
    raw = json.dumps(interesting, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
