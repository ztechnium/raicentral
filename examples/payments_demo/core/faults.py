"""Scripted failure injection for the demo tool runtime and provider simulator."""

from __future__ import annotations

import threading
from typing import Any

FEED_FAULTS = ("feed_missing", "feed_amount_mismatch", "platform_delayed")


class FaultPlan:
    """Which request IDs misbehave. Thread-safe; set from tests or ``/admin/faults``.

    ``drop_response_after_effect``
        The tool applies the effect, then answers 504. RAI records the call as
        failed although money moved. This is the "uncertain result" case.
    ``decline_at_provider``
        The simulated provider declines the refund after accepting it.
    ``feed_missing`` / ``feed_amount_mismatch`` / ``platform_delayed``
        The provider's settlement feed omits the refund, reports another
        amount, or the storefront never learns of it. Reconciliation finds each.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._drop: set[str] = set()
        self._decline: set[str] = set()
        self._feed: dict[str, set[str]] = {k: set() for k in FEED_FAULTS}

    def drop_response_for(self, request_id: str) -> bool:
        with self._lock:
            return request_id in self._drop

    def provider_declines(self, request_id: str) -> bool:
        with self._lock:
            return request_id in self._decline

    def feed_fault(self, kind: str, request_id: str) -> bool:
        with self._lock:
            return request_id in self._feed.get(kind, ())

    def update(self, spec: dict[str, Any]) -> None:
        with self._lock:
            if "drop_response_after_effect" in spec:
                self._drop = {str(v) for v in spec["drop_response_after_effect"]}
            if "decline_at_provider" in spec:
                self._decline = {str(v) for v in spec["decline_at_provider"]}
            for kind in FEED_FAULTS:
                if kind in spec:
                    self._feed[kind] = {str(v) for v in spec[kind]}

    def snapshot(self) -> dict[str, list[str]]:
        with self._lock:
            return {
                "drop_response_after_effect": sorted(self._drop),
                "decline_at_provider": sorted(self._decline),
                **{k: sorted(v) for k, v in self._feed.items()},
            }
