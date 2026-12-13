"""Authorize-before-execute guard — prevents framework bypass of ACS decisions."""

from __future__ import annotations

from dataclasses import dataclass, field

from rai_gateway.core.errors import ErrorCode, RaiException
from rai_gateway.framework_integrations.domain import FrameworkIntegrationReasonCode


class BypassAttemptError(RaiException):
    """Raised when a side effect is attempted without a prior ACS ALLOW stamp."""

    def __init__(self, message: str, *, details: dict | None = None) -> None:
        super().__init__(
            error_code=ErrorCode.NOT_ALLOWED,
            message=message,
            details={
                "reason_code": FrameworkIntegrationReasonCode.BYPASS_ATTEMPT.value,
                **(details or {}),
            },
        )


@dataclass
class BypassGuard:
    """Tracks correlation ids that received an authoritative ALLOW.

    Side effects must call ``assert_executable`` with the same correlation id.
    DENY / REQUIRE_APPROVAL never stamp; skipping authorize never stamps.
    """

    _allowed: set[str] = field(default_factory=set)
    _denied: set[str] = field(default_factory=set)

    def stamp_allow(self, correlation_id: str) -> None:
        cid = _require_cid(correlation_id)
        self._denied.discard(cid)
        self._allowed.add(cid)

    def stamp_deny(self, correlation_id: str) -> None:
        cid = _require_cid(correlation_id)
        self._allowed.discard(cid)
        self._denied.add(cid)

    def clear(self, correlation_id: str) -> None:
        cid = _require_cid(correlation_id)
        self._allowed.discard(cid)
        self._denied.discard(cid)

    def is_allowed(self, correlation_id: str) -> bool:
        return _require_cid(correlation_id) in self._allowed

    def assert_executable(
        self, correlation_id: str, *, action: str = "side_effect"
    ) -> None:
        cid = _require_cid(correlation_id)
        if cid in self._allowed:
            return
        if cid in self._denied:
            raise BypassAttemptError(
                "Side effect blocked: ACS denied this correlation; bypass refused",
                details={"correlation_id": cid, "action": action, "state": "denied"},
            )
        raise BypassAttemptError(
            "Side effect blocked: authorize via framework integration before execute",
            details={"correlation_id": cid, "action": action, "state": "unauthorized"},
        )


def _require_cid(correlation_id: str) -> str:
    cid = str(correlation_id or "").strip()
    if not cid:
        raise BypassAttemptError(
            "Side effect blocked: missing correlation_id",
            details={"state": "missing_correlation"},
        )
    return cid
