"""Exact and semantic response caching for the provider gateway (RAI-WP21)."""

from __future__ import annotations

import base64
import json
import logging
import time
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from rai_gateway.core.config import settings
from rai_gateway.models.gateway_cache import GatewayCachePolicy
from rai_gateway.provider_gateway.caching.domain import (
    CacheEntryPayload,
    CacheHit,
    CacheMode,
    CachePolicyView,
    CacheStats,
    params_digest,
    policy_fingerprint,
)
from rai_gateway.provider_gateway.caching.embeddings import (
    cosine_similarity,
    embed_text,
    prompt_fingerprint,
)
from rai_gateway.provider_gateway.caching.store import (
    ResponseCacheStore,
    response_cache_store,
)
from rai_gateway.provider_gateway.domain import ProxyRequest
from rai_gateway.runtime_enforcement.gateway_action import (
    GatewayAction,
    GatewayDecision,
)
from rai_gateway.tenancy.context import get_bound_tenant_id
from rai_gateway.tenancy.service import ensure_default_tenant

logger = logging.getLogger(__name__)

CACHEABLE_OPERATIONS = frozenset(
    {
        "chat.completions",
        "completions",
        "responses",
        "messages",
        "generateContent",
        "generate_content",
    }
)


class CacheError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class GatewayCacheService:
    def __init__(
        self,
        db: Session | None = None,
        *,
        store: ResponseCacheStore | None = None,
    ) -> None:
        self._db = db
        self._store = store or response_cache_store

    def resolve_tenant_id(self, explicit: UUID | str | None = None) -> UUID:
        if explicit is not None:
            return UUID(str(explicit))
        bound = get_bound_tenant_id()
        if bound is not None:
            return bound
        if self._db is None:
            raise CacheError(
                "TENANT_REQUIRED",
                "Tenant context is required for gateway response caching",
            )
        return ensure_default_tenant(self._db).id

    def get_policy(self, tenant_id: UUID | None = None) -> CachePolicyView:
        tid = self.resolve_tenant_id(tenant_id)
        defaults = CachePolicyView(
            tenant_id=tid,
            exact_enabled=bool(
                getattr(settings, "provider_gateway_response_cache_enabled", True)
            ),
            semantic_enabled=bool(
                getattr(settings, "provider_gateway_semantic_cache_enabled", False)
            ),
            ttl_seconds=int(
                getattr(settings, "provider_gateway_response_cache_ttl_seconds", 300)
            ),
            semantic_threshold=float(
                getattr(settings, "provider_gateway_semantic_cache_threshold", 0.92)
            ),
            max_entries=int(
                getattr(
                    settings,
                    "provider_gateway_semantic_cache_max_entries_per_tenant",
                    1000,
                )
            ),
        )
        if self._db is None:
            return defaults
        row = (
            self._db.query(GatewayCachePolicy)
            .filter(GatewayCachePolicy.tenant_id == tid)
            .one_or_none()
        )
        if row is None:
            return defaults
        return CachePolicyView(
            tenant_id=tid,
            exact_enabled=bool(row.exact_enabled),
            semantic_enabled=bool(row.semantic_enabled),
            ttl_seconds=int(row.ttl_seconds),
            semantic_threshold=float(row.semantic_threshold),
            max_entries=int(row.max_entries),
            metadata=dict(row.metadata_ or {}),
        )

    def upsert_policy(
        self,
        *,
        tenant_id: UUID | None = None,
        exact_enabled: bool | None = None,
        semantic_enabled: bool | None = None,
        ttl_seconds: int | None = None,
        semantic_threshold: float | None = None,
        max_entries: int | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> CachePolicyView:
        if self._db is None:
            raise CacheError(
                "DB_REQUIRED", "Database session required to persist policy"
            )
        tid = self.resolve_tenant_id(tenant_id)
        current = self.get_policy(tid)
        row = (
            self._db.query(GatewayCachePolicy)
            .filter(GatewayCachePolicy.tenant_id == tid)
            .one_or_none()
        )
        if row is None:
            row = GatewayCachePolicy(tenant_id=tid, metadata_={})
            self._db.add(row)
        row.exact_enabled = (
            current.exact_enabled if exact_enabled is None else bool(exact_enabled)
        )
        row.semantic_enabled = (
            current.semantic_enabled
            if semantic_enabled is None
            else bool(semantic_enabled)
        )
        row.ttl_seconds = (
            current.ttl_seconds if ttl_seconds is None else int(ttl_seconds)
        )
        row.semantic_threshold = (
            current.semantic_threshold
            if semantic_threshold is None
            else float(semantic_threshold)
        )
        row.max_entries = (
            current.max_entries if max_entries is None else int(max_entries)
        )
        if metadata is not None:
            row.metadata_ = dict(metadata)
        elif row.metadata_ is None:
            row.metadata_ = {}
        self._db.commit()
        self._db.refresh(row)
        return self.get_policy(tid)

    def enabled(self, tenant_id: UUID | None = None) -> bool:
        if not settings.enable_cache:
            return False
        policy = self.get_policy(tenant_id)
        return bool(policy.exact_enabled or policy.semantic_enabled)

    def is_cacheable(
        self,
        *,
        streaming: bool,
        operation: str | None,
        status_code: int | None = None,
    ) -> bool:
        if streaming:
            return False
        op = operation or ""
        if op in {"embeddings", "models.list", "files", "moderations"}:
            return False
        if op and op not in CACHEABLE_OPERATIONS:
            if not any(
                token in op for token in ("chat", "completion", "message", "generate")
            ):
                return False
        if status_code is not None and status_code >= 400:
            return False
        return True

    def lookup(
        self,
        *,
        request: ProxyRequest,
        action: GatewayAction,
        decision: GatewayDecision,
        prompt_text: str | None,
        tenant_id: UUID | None = None,
        streaming: bool = False,
    ) -> CacheHit | None:
        if streaming or not settings.enable_cache:
            return None
        if not self.is_cacheable(streaming=streaming, operation=action.operation):
            return None

        tid = self.resolve_tenant_id(tenant_id)
        policy = self.get_policy(tid)
        if not policy.exact_enabled and not policy.semantic_enabled:
            return None
        payload = _json_body(request.body)
        p_digest = params_digest(payload)
        body_hash = request.body_sha256()
        fingerprint = policy_fingerprint(decision)
        epoch = self._store.current_epoch()
        provider = (action.provider or "").lower()
        model = (action.model or "").lower()
        operation = action.operation or ""

        if policy.exact_enabled:
            key = self._store.exact_storage_key(
                tid,
                provider=provider,
                model=model,
                operation=operation,
                params_digest=p_digest,
                body_sha256=body_hash,
            )
            # Fail closed: refuse any key that does not embed this tenant id.
            if str(tid) not in key:
                self._store.record_cross_tenant_blocked()
                return None
            entry = self._store.get_exact(key)
            hit = self._revalidate(entry, fingerprint=fingerprint, epoch=epoch)
            if hit is not None:
                self._store.record_hit_exact()
                return CacheHit(
                    mode=CacheMode.EXACT,
                    status_code=hit.status_code,
                    headers=dict(hit.headers),
                    body=base64.b64decode(hit.body_b64),
                    policy_fingerprint=hit.policy_fingerprint,
                    cache_epoch=hit.cache_epoch,
                    usage=hit.usage,
                )

        if policy.semantic_enabled and prompt_text:
            ns = self._store.semantic_namespace(
                tid,
                provider=provider,
                model=model,
                operation=operation,
                params_digest=p_digest,
            )
            if str(tid) not in ns:
                self._store.record_cross_tenant_blocked()
                return None
            query_vec = embed_text(prompt_text)
            best: tuple[float, CacheEntryPayload] | None = None
            for storage_key in self._store.list_semantic_keys(ns):
                if str(tid) not in storage_key:
                    self._store.record_cross_tenant_blocked()
                    continue
                entry = self._store.get_exact(storage_key)
                if entry is None or not entry.embedding:
                    continue
                validated = self._revalidate(
                    entry, fingerprint=fingerprint, epoch=epoch
                )
                if validated is None:
                    continue
                sim = cosine_similarity(query_vec, validated.embedding or [])
                if sim < policy.semantic_threshold:
                    continue
                if best is None or sim > best[0]:
                    best = (sim, validated)
            if best is not None:
                sim, hit = best
                self._store.record_hit_semantic()
                return CacheHit(
                    mode=CacheMode.SEMANTIC,
                    status_code=hit.status_code,
                    headers=dict(hit.headers),
                    body=base64.b64decode(hit.body_b64),
                    policy_fingerprint=hit.policy_fingerprint,
                    cache_epoch=hit.cache_epoch,
                    similarity=sim,
                    usage=hit.usage,
                )

        self._store.record_miss()
        return None

    def store(
        self,
        *,
        request: ProxyRequest,
        action: GatewayAction,
        decision: GatewayDecision,
        prompt_text: str | None,
        status_code: int,
        headers: dict[str, str],
        body: bytes,
        usage: dict[str, Any] | None = None,
        tenant_id: UUID | None = None,
        streaming: bool = False,
    ) -> None:
        if streaming or not settings.enable_cache:
            return
        if not self.is_cacheable(
            streaming=streaming, operation=action.operation, status_code=status_code
        ):
            return
        if not body:
            return

        tid = self.resolve_tenant_id(tenant_id)
        policy = self.get_policy(tid)
        if not policy.exact_enabled and not policy.semantic_enabled:
            return

        payload = _json_body(request.body)
        p_digest = params_digest(payload)
        body_hash = request.body_sha256()
        fingerprint = policy_fingerprint(decision)
        epoch = self._store.current_epoch()
        provider = (action.provider or "").lower()
        model = (action.model or "").lower()
        operation = action.operation or ""
        now = time.time()
        ttl = float(max(1, policy.ttl_seconds))

        embedding = (
            embed_text(prompt_text) if policy.semantic_enabled and prompt_text else None
        )
        entry = CacheEntryPayload(
            status_code=status_code,
            headers={
                k: v
                for k, v in headers.items()
                if k.lower()
                not in {"transfer-encoding", "content-length", "connection"}
            },
            body_b64=base64.b64encode(body).decode("ascii"),
            policy_fingerprint=fingerprint,
            cache_epoch=epoch,
            provider=provider,
            model=model,
            operation=operation,
            params_digest=p_digest,
            body_sha256=body_hash,
            embedding=embedding,
            prompt_fingerprint=prompt_fingerprint(prompt_text or ""),
            usage=usage,
            stored_at_unix=now,
            ttl_seconds=ttl,
            expires_at_unix=now + ttl,
        )
        key = self._store.exact_storage_key(
            tid,
            provider=provider,
            model=model,
            operation=operation,
            params_digest=p_digest,
            body_sha256=body_hash,
        )
        if str(tid) not in key:
            self._store.record_cross_tenant_blocked()
            return
        semantic_ns = None
        if embedding is not None:
            semantic_ns = self._store.semantic_namespace(
                tid,
                provider=provider,
                model=model,
                operation=operation,
                params_digest=p_digest,
            )
        self._store.put_exact(
            key,
            entry,
            semantic_ns=semantic_ns,
            max_entries=policy.max_entries,
        )

    def invalidate(
        self, *, tenant_id: UUID | None = None, global_epoch: bool = False
    ) -> dict[str, Any]:
        if global_epoch:
            epoch = self._store.bump_epoch()
            return {"scope": "global", "cache_epoch": epoch, "removed": None}
        tid = self.resolve_tenant_id(tenant_id)
        removed = self._store.invalidate_tenant(tid)
        return {
            "scope": "tenant",
            "tenant_id": str(tid),
            "removed": removed,
            "cache_epoch": self._store.current_epoch(),
        }

    def bump_epoch(self) -> int:
        return self._store.bump_epoch()

    def stats(self) -> CacheStats:
        return self._store.stats()

    def _revalidate(
        self,
        entry: CacheEntryPayload | None,
        *,
        fingerprint: str,
        epoch: int,
    ) -> CacheEntryPayload | None:
        if entry is None:
            return None
        if entry.cache_epoch != epoch:
            self._store.record_revalidation_reject()
            return None
        if entry.policy_fingerprint != fingerprint:
            self._store.record_revalidation_reject()
            return None
        return entry


def _json_body(body: bytes) -> dict[str, Any] | None:
    if not body:
        return None
    try:
        data = json.loads(body)
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def extract_cache_prompt_text(
    request: ProxyRequest, adapter_prompt: str | None = None
) -> str | None:
    """Prefer adapter text; fall back to OpenAI-style messages / input fields."""
    if adapter_prompt and adapter_prompt.strip():
        return adapter_prompt.strip()
    payload = _json_body(request.body)
    if not payload:
        return None
    parts: list[str] = []
    messages = payload.get("messages")
    if isinstance(messages, list):
        for msg in messages:
            if not isinstance(msg, dict):
                continue
            content = msg.get("content")
            if isinstance(content, str):
                parts.append(content)
            elif isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and isinstance(block.get("text"), str):
                        parts.append(block["text"])
    for key in ("input", "prompt", "contents"):
        val = payload.get(key)
        if isinstance(val, str):
            parts.append(val)
    text = "\n".join(p for p in parts if p).strip()
    return text or None
