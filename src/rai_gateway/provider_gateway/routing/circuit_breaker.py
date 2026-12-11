"""Process-local circuit breakers for provider/model upstreams (RAI-WP19)."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

from rai_gateway.provider_gateway.routing.domain import CircuitState


@dataclass
class _Breaker:
    failures: int = 0
    state: CircuitState = CircuitState.CLOSED
    opened_at: float | None = None
    half_open_probe_inflight: bool = False


class CircuitBreakerRegistry:
    """In-process circuit breaker keyed by ``provider::model``."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._breakers: dict[str, _Breaker] = {}

    def reset(self) -> None:
        with self._lock:
            self._breakers.clear()

    def state(
        self,
        key: str,
        *,
        failure_threshold: int = 3,
        recovery_seconds: float = 30.0,
        now: float | None = None,
    ) -> CircuitState:
        del failure_threshold  # used only when recording failures
        mono = time.monotonic() if now is None else now
        with self._lock:
            br = self._breakers.get(key)
            if br is None:
                return CircuitState.CLOSED
            if br.state == CircuitState.OPEN:
                if br.opened_at is not None and mono - br.opened_at >= recovery_seconds:
                    br.state = CircuitState.HALF_OPEN
                    br.half_open_probe_inflight = False
                return br.state
            return br.state

    def allow_request(
        self,
        key: str,
        *,
        failure_threshold: int = 3,
        recovery_seconds: float = 30.0,
        now: float | None = None,
    ) -> bool:
        """Return True when a request may proceed (CLOSED or one HALF_OPEN probe)."""
        del failure_threshold
        mono = time.monotonic() if now is None else now
        with self._lock:
            br = self._breakers.setdefault(key, _Breaker())
            if br.state == CircuitState.OPEN:
                if br.opened_at is not None and mono - br.opened_at >= recovery_seconds:
                    br.state = CircuitState.HALF_OPEN
                    br.half_open_probe_inflight = False
                else:
                    return False
            if br.state == CircuitState.HALF_OPEN:
                if br.half_open_probe_inflight:
                    return False
                br.half_open_probe_inflight = True
                return True
            return True

    def record_success(self, key: str) -> None:
        with self._lock:
            br = self._breakers.setdefault(key, _Breaker())
            br.failures = 0
            br.state = CircuitState.CLOSED
            br.opened_at = None
            br.half_open_probe_inflight = False

    def record_failure(
        self,
        key: str,
        *,
        failure_threshold: int = 3,
        now: float | None = None,
    ) -> CircuitState:
        mono = time.monotonic() if now is None else now
        threshold = max(1, int(failure_threshold))
        with self._lock:
            br = self._breakers.setdefault(key, _Breaker())
            br.half_open_probe_inflight = False
            if br.state == CircuitState.HALF_OPEN:
                br.state = CircuitState.OPEN
                br.opened_at = mono
                br.failures = threshold
                return br.state
            br.failures += 1
            if br.failures >= threshold:
                br.state = CircuitState.OPEN
                br.opened_at = mono
            return br.state

    def snapshot(self) -> dict[str, dict[str, object]]:
        with self._lock:
            return {
                key: {
                    "state": br.state.value,
                    "failures": br.failures,
                    "opened_at": br.opened_at,
                }
                for key, br in self._breakers.items()
            }


circuit_breakers = CircuitBreakerRegistry()
