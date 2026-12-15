"""Receive RAICentral approval webhooks.

Register ``http(s)://<this host>:<port>/webhooks/rai`` as a webhook endpoint
subscribed to ``approval.*``. Deliveries are signed: HMAC-SHA256 over
``{timestamp}.{body}`` with the endpoint secret, sent as ``X-RAI-Signature: v1=<hex>``
beside ``X-RAI-Timestamp``. The same scheme RAICentral uses to sign.

Approval events never carry action parameters, so this receiver only moves cases
between states. Replaying the action is ``ReplayWorker``'s job.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import threading
import time
from collections.abc import Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .cases import CaseState, CaseStore, InvalidTransition
from .store import iso

MAX_SKEW_SECONDS = 300
MAX_BODY_BYTES = 1_000_000

_TERMINAL_EVENTS = {
    "approval.rejected": CaseState.REJECTED,
    "approval.cancelled": CaseState.CANCELLED,
    "approval.expired": CaseState.EXPIRED,
}


def sign(secret: str, *, timestamp: str, body: bytes) -> str:
    message = timestamp.encode("utf-8") + b"." + body
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def verify(
    secret: str,
    *,
    timestamp: str | None,
    signature: str | None,
    body: bytes,
    max_skew_seconds: int = MAX_SKEW_SECONDS,
    now: float | None = None,
) -> bool:
    if not timestamp or not signature:
        return False
    try:
        ts = int(timestamp)
    except ValueError:
        return False
    if abs((time.time() if now is None else now) - ts) > max_skew_seconds:
        return False
    expected = sign(secret, timestamp=timestamp, body=body)
    return hmac.compare_digest(expected, signature.removeprefix("v1="))


def _header(headers: Mapping[str, str], *names: str) -> str | None:
    lowered = {k.lower(): v for k, v in headers.items()}
    for name in names:
        if name.lower() in lowered:
            return lowered[name.lower()]
    return None


class WebhookReceiver:
    def __init__(self, cases: CaseStore, secret: str) -> None:
        if not secret:
            raise ValueError("webhook secret is required")
        self.cases = cases
        self._secret = secret

    def handle(
        self, headers: Mapping[str, str], body: bytes
    ) -> tuple[int, dict[str, Any]]:
        """Process one delivery. Returns ``(http_status, json_body)``.

        2xx tells RAICentral to stop retrying, so a well-formed event that does not
        match any case (or a redelivery) is acknowledged rather than rejected.
        """
        if not verify(
            self._secret,
            timestamp=_header(headers, "X-RAI-Timestamp", "X-RAI-Webhook-Timestamp"),
            signature=_header(headers, "X-RAI-Signature", "X-RAI-Webhook-Signature"),
            body=body,
        ):
            return 401, {"error": "invalid_signature"}
        try:
            event = json.loads(body)
            event_id = str(event["id"])
            event_type = str(event["type"])
            data = event.get("data") or {}
        except (ValueError, KeyError, TypeError):
            return 400, {"error": "invalid_event"}

        if not self.cases.record_webhook_event(
            event_id, event_type, event.get("created_at")
        ):
            return 200, {"status": "duplicate"}
        if not event_type.startswith("approval."):
            return 200, {"status": "ignored"}

        approval_id = data.get("approval_request_id")
        case = self.cases.find_by_approval(str(approval_id)) if approval_id else None
        if case is None:
            return 202, {"status": "unknown_approval"}

        case_id = case["case_id"]
        self.cases.add_event(case_id, event_type, event_id=event_id)
        remote_at = event.get("created_at") or iso(self.cases.clock())
        try:
            if event_type == "approval.approved":
                self.cases.transition(
                    case_id, CaseState.APPROVED, approved_at=remote_at
                )
            elif event_type in _TERMINAL_EVENTS:
                self.cases.transition(case_id, _TERMINAL_EVENTS[event_type])
        except InvalidTransition:
            # Late or out-of-order event for a case that already moved on.
            self.cases.add_event(case_id, "event_ignored_in_state", state=case["state"])
            return 200, {"status": "ignored_in_state", "state": case["state"]}
        return 200, {"status": "ok", "case_id": case_id}


class WebhookServer:
    def __init__(
        self,
        receiver: WebhookReceiver,
        *,
        host: str = "127.0.0.1",
        port: int = 8766,
        path: str = "/webhooks/rai",
    ) -> None:
        self.receiver = receiver
        self.path = path
        self._httpd = ThreadingHTTPServer((host, port), self._handler_class())
        self._thread: threading.Thread | None = None

    @property
    def port(self) -> int:
        return int(self._httpd.server_address[1])

    def serve_forever(self) -> None:
        self._httpd.serve_forever()

    def start_background(self) -> None:
        self._thread = threading.Thread(target=self.serve_forever, daemon=True)
        self._thread.start()

    def shutdown(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()

    def _handler_class(self) -> type[BaseHTTPRequestHandler]:
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                if self.path.rstrip("/") == "/health":
                    self._send(200, {"ok": True})
                else:
                    self._send(404, {"error": "not_found"})

            def do_POST(self) -> None:  # noqa: N802
                if self.path.split("?")[0].rstrip("/") != server.path:
                    self._send(404, {"error": "not_found"})
                    return
                length = int(self.headers.get("Content-Length") or "0")
                if length > MAX_BODY_BYTES:
                    self._send(413, {"error": "too_large"})
                    return
                body = self.rfile.read(length) if length else b""
                status, payload = server.receiver.handle(
                    dict(self.headers.items()), body
                )
                self._send(status, payload)

            def _send(self, status: int, payload: dict[str, Any]) -> None:
                encoded = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def log_message(self, fmt: str, *args: Any) -> None:
                print(f"[webhook] {self.address_string()} {fmt % args}")

        return Handler
