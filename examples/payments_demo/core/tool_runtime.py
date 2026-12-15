"""The MCP-style tool endpoint RAICentral calls after an ALLOW decision.

Register this server's URL as the MCP server endpoint in RAICentral. It receives
``{tool_key, parameters, target, environment, ...}`` and nothing else: RAICentral
does not forward its idempotency key or approval id, so handlers must deduplicate
on a ``request_id`` carried inside ``parameters``.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .faults import FaultPlan

Handler = Callable[[dict[str, Any]], dict[str, Any]]


class ToolError(Exception):
    """A failure the tool wants to report. ``status`` is the HTTP code to return."""

    def __init__(self, code: str, message: str, *, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Handler] = {}
        self._read_only: set[str] = set()

    def register(
        self, tool_key: str, handler: Handler, *, read_only: bool = False
    ) -> None:
        if tool_key in self._tools:
            raise ValueError(f"Tool {tool_key!r} is already registered")
        self._tools[tool_key] = handler
        if read_only:
            self._read_only.add(tool_key)

    def is_read_only(self, tool_key: str) -> bool:
        return tool_key in self._read_only

    def keys(self) -> list[str]:
        return sorted(self._tools)

    def call(self, tool_key: str, parameters: dict[str, Any]) -> dict[str, Any]:
        handler = self._tools.get(tool_key)
        if handler is None:
            raise ToolError("UNKNOWN_TOOL", f"Unknown tool {tool_key!r}", status=404)
        return handler(parameters)


class ToolRuntimeServer:
    """HTTP wrapper. Bind to 127.0.0.1 unless RAICentral runs in a container; then
    bind 0.0.0.0 on purpose and register ``host.docker.internal`` as the endpoint."""

    def __init__(
        self,
        registry: ToolRegistry,
        *,
        host: str = "127.0.0.1",
        port: int = 8765,
        faults: FaultPlan | None = None,
        name: str = "payments-demo-tools",
    ) -> None:
        self.registry = registry
        self.faults = faults or FaultPlan()
        self.name = name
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
                path = self.path.split("?")[0].rstrip("/")
                if path == "/health":
                    self._send(
                        200,
                        {
                            "ok": True,
                            "service": server.name,
                            "tools": server.registry.keys(),
                        },
                    )
                elif path == "/admin/faults":
                    self._send(200, server.faults.snapshot())
                else:
                    self._send(404, {"error": "not_found"})

            def do_POST(self) -> None:  # noqa: N802
                path = self.path.split("?")[0].rstrip("/")
                body = self._read_json()
                if body is None:
                    self._send(400, {"ok": False, "error": "invalid_json"})
                elif path == "/invoke":
                    self._invoke(body)
                elif path == "/admin/faults":
                    server.faults.update(body)
                    self._send(200, server.faults.snapshot())
                else:
                    self._send(404, {"error": "not_found"})

            def _invoke(self, body: dict[str, Any]) -> None:
                tool_key = body.get("tool_key")
                parameters = body.get("parameters") or {}
                if not tool_key or not isinstance(parameters, dict):
                    self._send(
                        400, {"ok": False, "error": "tool_key and parameters required"}
                    )
                    return
                try:
                    result = server.registry.call(str(tool_key), parameters)
                except ToolError as exc:
                    self._send(
                        exc.status,
                        {"ok": False, "code": exc.code, "error": exc.message},
                    )
                    return
                request_id = str(parameters.get("request_id", ""))
                # Only effects can time out "after the fact"; a status check must
                # stay reliable because it is how an uncertain result is resolved.
                if (
                    request_id
                    and not server.registry.is_read_only(str(tool_key))
                    and server.faults.drop_response_for(request_id)
                ):
                    # The effect is committed; answer as a gateway timeout.
                    self._send(
                        504, {"ok": False, "error": "simulated upstream timeout"}
                    )
                    return
                self._send(200, {"ok": True, "tool_key": tool_key, "result": result})

            def _read_json(self) -> dict[str, Any] | None:
                length = int(self.headers.get("Content-Length") or "0")
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    data = json.loads(raw.decode("utf-8") or "{}")
                except json.JSONDecodeError:
                    return None
                return data if isinstance(data, dict) else None

            def _send(self, status: int, payload: dict[str, Any]) -> None:
                encoded = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def log_message(self, fmt: str, *args: Any) -> None:
                print(f"[tools] {self.address_string()} {fmt % args}")

        return Handler
