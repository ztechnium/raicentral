"""HTTP API and page for the payment-provider console.

Bound to 127.0.0.1 by default. POST bodies must be ``application/json``, which a
browser cannot send cross-site without a CORS preflight (none is granted), so a
random web page cannot trigger refunds against a local demo.
"""

from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from payments_demo.core import Assumptions, FaultPlan, Targets
from payments_demo.core.rai_client import RaiError

from .service import ConsoleService, RequestError

INDEX = Path(__file__).with_name("index.html")
DASHBOARD = Path(__file__).with_name("dashboard.html")
TRAJECTORY = Path(__file__).with_name("trajectory.html")
_TRAJECTORY_ROUTE = re.compile(r"^/api/trajectory/([A-Za-z0-9._:-]{1,64})$")
_CASE_ROUTE = re.compile(r"^/api/cases/([A-Za-z0-9._:-]{1,64})/resolve$")
MAX_BODY = 64_000


class ConsoleWebServer:
    def __init__(
        self,
        service: ConsoleService,
        faults: FaultPlan,
        *,
        host: str = "127.0.0.1",
        port: int = 8780,
    ) -> None:
        self.service = service
        self.faults = faults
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
        web = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                path = self.path.split("?")[0]
                if path in ("/", "/index.html"):
                    self._send_html(INDEX.read_bytes())
                elif path in ("/dashboard", "/dashboard.html"):
                    self._send_html(DASHBOARD.read_bytes())
                elif path in ("/trajectory", "/trajectory.html"):
                    self._send_html(TRAJECTORY.read_bytes())
                elif path == "/api/control-moments":
                    self._send(200, web.service.control_moments())
                elif match := _TRAJECTORY_ROUTE.match(path):
                    try:
                        self._send(200, web.service.trajectory(match.group(1)))
                    except RequestError as exc:
                        self._send(exc.status, {"error": str(exc)})
                elif path == "/api/kpis":
                    self._send(200, web.service.kpis(**_kpi_args(self.path)))
                elif path == "/api/state":
                    self._send(200, web.service.snapshot())
                elif path == "/api/faults":
                    self._send(200, web.faults.snapshot())
                elif path == "/health":
                    self._send(200, {"ok": True})
                else:
                    self._send(404, {"error": "not_found"})

            def do_POST(self) -> None:  # noqa: N802
                if "application/json" not in (self.headers.get("Content-Type") or ""):
                    self._send(415, {"error": "Content-Type must be application/json"})
                    return
                body = self._read_json()
                if body is None:
                    self._send(400, {"error": "invalid_json"})
                    return
                path = self.path.split("?")[0]
                try:
                    svc = web.service
                    if path == "/api/refunds":
                        case = svc.request_refund(**_pick(body, REFUND_FIELDS))
                        self._send(200, svc.case_view(case))
                    elif path == "/api/payout-changes":
                        case = svc.request_payout_change(**_pick(body, PAYOUT_FIELDS))
                        self._send(200, svc.case_view(case))
                    elif path == "/api/faults":
                        web.faults.update(body)
                        self._send(200, web.faults.snapshot())
                    elif match := _CASE_ROUTE.match(path):
                        self._send(
                            200, svc.case_view(svc.resolve_review(match.group(1)))
                        )
                    else:
                        self._send(404, {"error": "not_found"})
                except RequestError as exc:
                    self._send(exc.status, {"error": str(exc)})
                except ValueError as exc:  # e.g. request id reused for another action
                    self._send(409, {"error": str(exc)})
                except RaiError as exc:
                    self._send(502, {"error": f"RAICentral: {exc}"})

            def _read_json(self) -> dict[str, Any] | None:
                length = int(self.headers.get("Content-Length") or "0")
                if length > MAX_BODY:
                    return None
                try:
                    data = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
                except (json.JSONDecodeError, UnicodeDecodeError):
                    return None
                return data if isinstance(data, dict) else None

            def _send(self, status: int, payload: Any) -> None:
                encoded = json.dumps(payload, default=str).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(encoded)

            def _send_html(self, raw: bytes) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'",
                )
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, fmt: str, *args: Any) -> None:
                print(f"[console] {self.address_string()} {fmt % args}")

        return Handler


REFUND_FIELDS = ("merchant_id", "order_ref", "amount", "currency", "request_id")
PAYOUT_FIELDS = ("merchant_id", "destination_ref", "request_id")


def _pick(body: dict[str, Any], allowed: tuple[str, ...]) -> dict[str, Any]:
    """Only known fields reach the service; anything extra is dropped."""
    return {k: body[k] for k in allowed if k in body}


def _num(
    query: dict[str, list[str]], name: str, default: float, lo: float, hi: float
) -> float:
    try:
        value = float(query[name][0]) if name in query else default
    except ValueError:
        return default
    return min(max(value, lo), hi)


def _kpi_args(raw_path: str) -> dict[str, Any]:
    """Dashboard filters from the query string, clamped to sane ranges."""
    q = parse_qs(urlsplit(raw_path).query)
    t, a = Targets(), Assumptions()
    return {
        "window_days": int(_num(q, "window", 30, 1, 365)),
        "include_synthetic": q.get("synthetic", ["1"])[0] not in ("0", "false"),
        "targets": Targets(
            refund_confirm_minutes=_num(
                q, "refund_target", t.refund_confirm_minutes, 1, 10_080
            ),
            approval_minutes=_num(q, "approval_target", t.approval_minutes, 1, 1_440),
            approval_threshold_sar=t.approval_threshold_sar,
        ),
        "assumptions": Assumptions(
            manual_check_minutes=_num(
                q, "manual_minutes", a.manual_check_minutes, 0, 240
            ),
            loaded_cost_per_hour_sar=_num(
                q, "hourly_cost", a.loaded_cost_per_hour_sar, 0, 10_000
            ),
        ),
    }
