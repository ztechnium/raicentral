"""Client for RAICentral's runtime execute gateway (stdlib only).

``execute`` sends one governed action. RAICentral decides, and on ALLOW it calls
the registered tool endpoint itself, so this client never touches the tool
directly. Every call carries the case id as its idempotency key and correlation
id, which keeps the hold, the replay after approval and any retry on one
approval request and one receipt chain.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .config import RaiConnection


class RaiError(Exception):
    """RAICentral answered with something this client cannot act on."""

    def __init__(self, message: str, *, status: int | None = None, body: Any = None):
        super().__init__(message)
        self.status = status
        self.body = body


class RaiAuthError(RaiError):
    """The runtime credential was rejected (401)."""


class RaiUnavailable(RaiError):
    """No usable answer (network error, timeout, 5xx). The request may or may not
    have arrived; resending with the same idempotency key is safe."""


class Kind:
    EXECUTED = "EXECUTED"  # allowed, tool ran, downstream succeeded
    HELD = "HELD"  # REQUIRE_APPROVAL
    DENIED = "DENIED"
    EXECUTION_FAILED = "EXECUTION_FAILED"  # allowed, but downstream failed or unknown
    ERROR = "ERROR"


@dataclass(frozen=True)
class ExecuteOutcome:
    effect: str | None
    allowed: bool
    reason_code: str | None
    human_explanation: str | None
    approval_request_id: str | None
    execution_attempted: bool
    execution_status: str | None
    receipt_id: str | None
    correlation_id: str | None
    downstream_reference: str | None
    raw: dict[str, Any] = field(repr=False, default_factory=dict)

    @property
    def kind(self) -> str:
        if self.effect == "REQUIRE_APPROVAL":
            return Kind.HELD
        if self.effect == "DENY":
            return Kind.DENIED
        if self.effect in {"ALLOW", "MONITOR"}:
            if self.execution_status == "SUCCEEDED":
                return Kind.EXECUTED
            if self.execution_attempted:
                return Kind.EXECUTION_FAILED
        return Kind.ERROR

    @classmethod
    def from_body(cls, body: dict[str, Any]) -> ExecuteOutcome:
        approval = body.get("approval") or {}
        return cls(
            effect=body.get("effect"),
            allowed=bool(body.get("allowed")),
            reason_code=body.get("reason_code"),
            human_explanation=body.get("human_explanation"),
            approval_request_id=body.get("approval_request_id")
            or approval.get("request_id"),
            execution_attempted=bool(body.get("execution_attempted")),
            execution_status=body.get("execution_status"),
            receipt_id=body.get("receipt_id"),
            correlation_id=body.get("correlation_id"),
            downstream_reference=body.get("downstream_reference"),
            raw=body,
        )


class RaiClient:
    def __init__(self, connection: RaiConnection, *, timeout: float = 60.0) -> None:
        # Longer than RAICentral's own 30 s downstream timeout, so a slow tool is
        # reported by RAICentral rather than cut off here.
        self.connection = connection
        self.timeout = timeout

    def execute(
        self,
        tool_key: str,
        parameters: dict[str, Any],
        *,
        request_id: str,
        approval_request_id: str | None = None,
    ) -> ExecuteOutcome:
        conn = self.connection
        payload: dict[str, Any] = {
            "integration_type": "mcp",
            "integration_id": conn.integration_id,
            "tool_id": conn.tool_id(tool_key),
            "parameters": parameters,
            "environment": conn.environment,
            "idempotency_key": request_id,
            "correlation_id": request_id,
        }
        if approval_request_id:
            payload["approval_request_id"] = approval_request_id
        status, body = self._call(
            "POST", f"{conn.api}/runtime/actions/execute", payload
        )
        # 403 carries a normal enforcement result (DENY, REQUIRE_APPROVAL...).
        enforcement = _enforcement_body(body)
        if enforcement is not None and status in {200, 403}:
            return ExecuteOutcome.from_body(enforcement)
        raise RaiError(
            f"Unexpected response {status} from execute", status=status, body=body
        )

    def approval_status(self, approval_request_id: str) -> dict[str, Any]:
        """Runtime-scoped poll. ``can_retry`` is true once approved."""
        status, body = self._call(
            "GET",
            f"{self.connection.api}/runtime/approvals/{approval_request_id}/status",
        )
        if status != 200 or not isinstance(body, dict):
            raise RaiError(
                f"Unexpected response {status} from approval status",
                status=status,
                body=body,
            )
        return body

    # -------------------------------------------------------------- internal
    def _call(
        self, method: str, url: str, payload: dict[str, Any] | None = None
    ) -> tuple[int, Any]:
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        headers = {
            "Accept": "application/json",
            "X-RAI-Agent-Key": self.connection.agent_key,
        }
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = Request(url, data=data, headers=headers, method=method)
        try:
            # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected -- example client for the RAICentral URL it was configured with
            with urlopen(request, timeout=self.timeout) as response:
                return response.status, _decode(response.read())
        except HTTPError as exc:
            body = _decode(exc.read())
            if exc.code == 401:
                raise RaiAuthError(
                    "Runtime credential rejected", status=401, body=body
                ) from exc
            if exc.code >= 500:
                raise RaiUnavailable(
                    f"RAICentral error {exc.code}", status=exc.code, body=body
                ) from exc
            return exc.code, body
        except (URLError, TimeoutError, OSError) as exc:
            raise RaiUnavailable(f"Cannot reach RAICentral: {exc}") from exc


def _decode(raw: bytes) -> Any:
    text = raw.decode("utf-8", errors="replace")
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def _enforcement_body(body: Any) -> dict[str, Any] | None:
    """Find the enforcement result, whether top-level or wrapped in ``detail``."""
    if isinstance(body, dict):
        if "effect" in body:
            return body
        detail = body.get("detail")
        if isinstance(detail, dict) and "effect" in detail:
            return detail
    return None
