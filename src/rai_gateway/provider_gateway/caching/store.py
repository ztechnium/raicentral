"""Tenant-scoped response cache store (memory + optional Redis)."""

from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any
from uuid import UUID

from rai_gateway.core.config import settings
from rai_gateway.provider_gateway.caching.domain import CacheEntryPayload, CacheStats
from rai_gateway.tenancy.keys import tenant_cache_key

logger = logging.getLogger(__name__)

_REDIS_PREFIX = "rai:gw-resp"
_EPOCH_KEY = f"{_REDIS_PREFIX}:epoch"


class ResponseCacheStore:
    """Process-local cache with optional Redis for horizontal scale."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._exact: dict[str, CacheEntryPayload] = {}
        self._semantic_index: dict[str, list[str]] = {}
        self._stats = CacheStats()
        self._epoch = 0
        self._redis = None
        self._redis_checked = False

    def reset_for_tests(self) -> None:
        with self._lock:
            self._exact.clear()
            self._semantic_index.clear()
            self._stats = CacheStats()
            self._epoch = 0
            self._redis = None
            self._redis_checked = False

    def stats(self) -> CacheStats:
        with self._lock:
            s = CacheStats(**self._stats.to_dict())
            s.cache_epoch = self.current_epoch()
            return s

    def current_epoch(self) -> int:
        client = self._maybe_redis()
        if client is not None:
            try:
                raw = client.get(_EPOCH_KEY)
                if raw is not None:
                    return int(raw)
            except Exception as exc:
                logger.warning("Response cache redis epoch read failed: %s", exc)
                self._stats.backend = "memory"
        with self._lock:
            return self._epoch

    def bump_epoch(self) -> int:
        with self._lock:
            self._epoch += 1
            epoch = self._epoch
            self._exact.clear()
            self._semantic_index.clear()
            self._stats.invalidations += 1
        client = self._maybe_redis()
        if client is not None:
            try:
                client.set(_EPOCH_KEY, str(epoch))
                # Best-effort: drop keys for this deployment namespace.
                for key in client.scan_iter(match=f"{_REDIS_PREFIX}:entry:*"):
                    client.delete(key)
            except Exception as exc:
                logger.warning("Response cache redis invalidate failed: %s", exc)
        return epoch

    def exact_storage_key(
        self,
        tenant_id: UUID | str,
        *,
        provider: str,
        model: str,
        operation: str,
        params_digest: str,
        body_sha256: str,
    ) -> str:
        return tenant_cache_key(
            tenant_id,
            "gw-resp",
            "exact",
            provider.lower(),
            model.lower(),
            operation,
            params_digest,
            body_sha256,
        )

    def semantic_namespace(
        self,
        tenant_id: UUID | str,
        *,
        provider: str,
        model: str,
        operation: str,
        params_digest: str,
    ) -> str:
        return tenant_cache_key(
            tenant_id,
            "gw-resp",
            "semantic",
            provider.lower(),
            model.lower(),
            operation,
            params_digest,
        )

    def get_exact(self, storage_key: str) -> CacheEntryPayload | None:
        entry = self._get(storage_key)
        if entry is None:
            return None
        if self._expired(entry):
            self.delete(storage_key)
            return None
        return entry

    def put_exact(
        self,
        storage_key: str,
        entry: CacheEntryPayload,
        *,
        semantic_ns: str | None = None,
        max_entries: int = 1000,
    ) -> None:
        with self._lock:
            self._exact[storage_key] = entry
            self._stats.stores += 1
            if semantic_ns and entry.embedding is not None:
                bucket = self._semantic_index.setdefault(semantic_ns, [])
                if storage_key not in bucket:
                    bucket.append(storage_key)
                while len(bucket) > max_entries:
                    old = bucket.pop(0)
                    self._exact.pop(old, None)
            elif len(self._exact) > max_entries * 4:
                # coarse eviction for exact-only growth
                for stale in list(self._exact.keys())[: max(1, len(self._exact) // 10)]:
                    self._exact.pop(stale, None)
        client = self._maybe_redis()
        if client is None:
            return
        try:
            ttl = max(1, int(entry.ttl_seconds or 1))
            client.setex(
                f"{_REDIS_PREFIX}:entry:{storage_key}",
                ttl,
                json.dumps(entry.to_wire(), separators=(",", ":")),
            )
            if semantic_ns and entry.embedding is not None:
                client.sadd(f"{_REDIS_PREFIX}:sem:{semantic_ns}", storage_key)
                client.expire(f"{_REDIS_PREFIX}:sem:{semantic_ns}", ttl)
        except Exception as exc:
            logger.warning("Response cache redis put failed: %s", exc)

    def list_semantic_keys(self, semantic_ns: str) -> list[str]:
        client = self._maybe_redis()
        if client is not None:
            try:
                members = client.smembers(f"{_REDIS_PREFIX}:sem:{semantic_ns}")
                if members:
                    return [
                        m.decode() if isinstance(m, bytes) else str(m) for m in members
                    ]
            except Exception as exc:
                logger.warning("Response cache redis semantic list failed: %s", exc)
        with self._lock:
            return list(self._semantic_index.get(semantic_ns, []))

    def delete(self, storage_key: str) -> None:
        with self._lock:
            self._exact.pop(storage_key, None)
            for ns, keys in list(self._semantic_index.items()):
                if storage_key in keys:
                    self._semantic_index[ns] = [k for k in keys if k != storage_key]
        client = self._maybe_redis()
        if client is not None:
            try:
                client.delete(f"{_REDIS_PREFIX}:entry:{storage_key}")
            except Exception as exc:
                logger.warning("Response cache redis delete failed: %s", exc)

    def invalidate_tenant(self, tenant_id: UUID | str) -> int:
        """Drop all exact/semantic entries whose keys embed this tenant id."""
        prefix = f"tenant:{tenant_id}:"
        with self._lock:
            drop = [k for k in self._exact if k.startswith(prefix)]
            for k in drop:
                self._exact.pop(k, None)
            for ns in [n for n in self._semantic_index if n.startswith(prefix)]:
                self._semantic_index.pop(ns, None)
            self._stats.invalidations += 1
            removed = len(drop)
        client = self._maybe_redis()
        if client is not None:
            try:
                for key in client.scan_iter(match=f"{_REDIS_PREFIX}:entry:{prefix}*"):
                    client.delete(key)
                for key in client.scan_iter(match=f"{_REDIS_PREFIX}:sem:{prefix}*"):
                    client.delete(key)
            except Exception as exc:
                logger.warning("Response cache redis tenant invalidate failed: %s", exc)
        return removed

    def record_hit_exact(self) -> None:
        with self._lock:
            self._stats.hits_exact += 1

    def record_hit_semantic(self) -> None:
        with self._lock:
            self._stats.hits_semantic += 1

    def record_miss(self) -> None:
        with self._lock:
            self._stats.misses += 1

    def record_revalidation_reject(self) -> None:
        with self._lock:
            self._stats.revalidation_rejects += 1

    def record_cross_tenant_blocked(self) -> None:
        with self._lock:
            self._stats.cross_tenant_blocked += 1

    def _get(self, storage_key: str) -> CacheEntryPayload | None:
        with self._lock:
            local = self._exact.get(storage_key)
        if local is not None:
            return local
        client = self._maybe_redis()
        if client is None:
            return None
        try:
            raw = client.get(f"{_REDIS_PREFIX}:entry:{storage_key}")
            if not raw:
                return None
            wire = json.loads(raw)
            entry = CacheEntryPayload.from_wire(wire)
            with self._lock:
                self._exact[storage_key] = entry
            return entry
        except Exception as exc:
            logger.warning("Response cache redis get failed: %s", exc)
            return None

    @staticmethod
    def _expired(entry: CacheEntryPayload) -> bool:
        now = time.time()
        if entry.expires_at_unix and now >= entry.expires_at_unix:
            return True
        if entry.ttl_seconds and entry.stored_at_unix:
            # wall-clock for redis-restored entries
            if now - entry.stored_at_unix > entry.ttl_seconds:
                return True
        return False

    def _maybe_redis(self) -> Any:
        if self._redis_checked:
            return self._redis
        self._redis_checked = True
        if not settings.enable_cache:
            return None
        try:
            import redis

            client = redis.Redis.from_url(
                settings.redis_url,
                decode_responses=False,
                socket_connect_timeout=0.5,
                socket_timeout=0.5,
            )
            client.ping()
            self._redis = client
            self._stats.backend = "redis"
        except Exception as exc:
            logger.debug("Response cache redis unavailable: %s", exc)
            self._redis = None
            self._stats.backend = "memory"
        return self._redis


response_cache_store = ResponseCacheStore()
