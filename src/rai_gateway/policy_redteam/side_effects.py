"""Mocked side-effect probes for safe policy validation."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class MockSideEffectProbe:
    """Records whether a downstream effect would run. Never performs I/O."""

    name: str = "mock"
    attempted: int = 0
    executed: int = 0
    executions: list[dict[str, Any]] = field(default_factory=list)

    def run_if_allowed(
        self, *, allowed: bool, context: dict[str, Any] | None = None
    ) -> bool:
        """Attempt a side effect; execute only when policy allowed."""
        self.attempted += 1
        if not allowed:
            return False
        self.executed += 1
        self.executions.append(dict(context or {}))
        return True

    def reset(self) -> None:
        self.attempted = 0
        self.executed = 0
        self.executions.clear()
