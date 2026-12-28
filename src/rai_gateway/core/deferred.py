"""Bounded in-process executor for writes that a caller does not have to wait for.

Used for *derived* records only (evidence trajectories, risk signals, search
documents). The authoritative rows (receipt, cost settlement, budget reservation) are
committed before a job is submitted.

* Jobs with the same key run in submission order, one at a time.
* The backlog is bounded: when it is full the job runs in the caller, so a slow
  database slows callers down instead of losing records or growing memory.
* ``drain`` finishes the backlog at shutdown.
"""

from __future__ import annotations

import contextvars
import logging
import threading
from collections.abc import Callable, Hashable
from concurrent.futures import Future, ThreadPoolExecutor, wait

from rai_gateway.core.config import settings

logger = logging.getLogger(__name__)


class DeferredWriter:
    def __init__(self, *, workers: int = 2, max_pending: int = 256) -> None:
        # One thread per lane keeps the order of the jobs that share a key.
        self._lanes = [
            ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"deferred-{i}")
            for i in range(max(1, workers))
        ]
        self._max_pending = max_pending
        self._lock = threading.Lock()
        self._pending: dict[Hashable, set[Future[None]]] = {}
        self._count = 0

    @property
    def pending(self) -> int:
        with self._lock:
            return self._count

    def submit(self, key: Hashable, job: Callable[[], None]) -> None:
        """Run ``job`` soon, or now when the backlog is full. Never raises."""
        context = contextvars.copy_context()  # tenant binding of the caller
        with self._lock:
            earlier = set(self._pending.get(key, ()))
            if self._count < self._max_pending:
                try:
                    lane = self._lanes[hash(key) % len(self._lanes)]
                    future = lane.submit(context.run, _run, job)
                except RuntimeError:  # interpreter shutdown
                    pass
                else:
                    self._count += 1
                    self._pending.setdefault(key, set()).add(future)
                    earlier = None
        if earlier is None:
            future.add_done_callback(lambda done: self._done(key, done))
            return
        wait(earlier)
        _run(job)

    def drain(self, timeout: float | None = None) -> bool:
        """Wait for the backlog; ``False`` when something is still pending."""
        with self._lock:
            futures = {f for group in self._pending.values() for f in group}
        return not wait(futures, timeout=timeout).not_done

    def _done(self, key: Hashable, future: Future[None]) -> None:
        with self._lock:
            self._count -= 1
            group = self._pending.get(key)
            if group is not None:
                group.discard(future)
                if not group:
                    del self._pending[key]


def _run(job: Callable[[], None]) -> None:
    try:
        job()
    except Exception:  # noqa: BLE001 - a derived record must not break its caller
        logger.exception("Deferred write failed")


gateway_writer = DeferredWriter()


def evidence_writer() -> DeferredWriter | None:
    """The shared writer, or ``None`` when evidence is written before the response."""
    return gateway_writer if settings.provider_gateway_defer_evidence else None
