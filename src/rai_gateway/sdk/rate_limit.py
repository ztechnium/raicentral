"""In-process rate limiting for public SDK surfaces.

Fail-closed for enforcement paths: when limited, return RATE_LIMITED (deny),
never fail-open to ALLOW.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass

_MAX_KEYS = 10_000  # above this, keys with no recent hit are dropped


@dataclass
class RateLimitResult:
    allowed: bool
    limit: int
    remaining: int
    reset_at: float


class SlidingWindowRateLimiter:
    """Simple process-local sliding window limiter."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def exceeded(self, key: str, *, limit: int, window_seconds: float) -> bool:
        """Whether the limit is used up, without counting a hit."""
        cutoff = time.time() - window_seconds
        with self._lock:
            return sum(1 for hit in self._hits.get(key, ()) if hit >= cutoff) >= limit

    def check(
        self,
        key: str,
        *,
        limit: int,
        window_seconds: float,
    ) -> RateLimitResult:
        now = time.time()
        cutoff = now - window_seconds
        with self._lock:
            if len(self._hits) > _MAX_KEYS:
                self._hits = defaultdict(
                    deque,
                    {k: v for k, v in self._hits.items() if v and v[-1] >= cutoff},
                )
            bucket = self._hits[key]
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                reset_at = (
                    bucket[0] + window_seconds if bucket else now + window_seconds
                )
                return RateLimitResult(
                    allowed=False,
                    limit=limit,
                    remaining=0,
                    reset_at=reset_at,
                )
            bucket.append(now)
            return RateLimitResult(
                allowed=True,
                limit=limit,
                remaining=max(0, limit - len(bucket)),
                reset_at=now + window_seconds,
            )


# Module singleton suitable for single-process / sticky sessions.
# Multi-replica deployments should front with ingress/API-gateway limits.
sdk_rate_limiter = SlidingWindowRateLimiter()

# The per-identity and failed-login limits are settings: sdk_rate_limit_per_minute and
# sdk_auth_failure_limit_per_minute.
DEFAULT_EXPORT_LIMIT = 10  # per minute
DEFAULT_EVAL_TRIGGER_LIMIT = 20  # per minute
