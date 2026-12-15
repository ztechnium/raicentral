"""Run the payment-provider console against a provisioned RAICentral.

    python examples/payments_demo/provision.py
    python examples/payments_demo/payment_provider_console/app.py

One process serves the page and API (8780), the tool endpoint RAICentral calls
after an ALLOW (8765), and the approval webhook receiver (8766). Background
loops confirm pending refunds at the simulated provider and replay approved
actions. State lives in ``examples/payments_demo/state/``; ``--reset`` clears it.
"""

from __future__ import annotations

import argparse
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from payments_demo.core import (  # noqa: E402
    ActionService,
    CaseStore,
    Database,
    FaultPlan,
    FeedSimulator,
    Ledger,
    ProviderSimulator,
    RaiClient,
    RaiConnection,
    Reconciler,
    ReplayWorker,
    ToolRegistry,
    ToolRuntimeServer,
    WebhookReceiver,
    WebhookServer,
    register_payment_tools,
)
from payments_demo.core.history import backfill  # noqa: E402
from payments_demo.core.rai_client import RaiError  # noqa: E402
from payments_demo.core.store import utcnow  # noqa: E402
from payments_demo.payment_provider_console.seed import seed_demo  # noqa: E402
from payments_demo.payment_provider_console.service import ConsoleService  # noqa: E402
from payments_demo.payment_provider_console.web import ConsoleWebServer  # noqa: E402

STATE_DIR = Path(__file__).resolve().parents[1] / "state"
DEFAULT_MANIFEST = (
    Path(__file__).resolve().parents[1] / ".rai-connection-merchant-refund-ops.json"
)


@dataclass
class ConsoleApp:
    service: ConsoleService
    ledger: Ledger
    cases: CaseStore
    faults: FaultPlan
    tools: ToolRuntimeServer
    webhook: WebhookServer
    web: ConsoleWebServer
    worker: ReplayWorker
    simulator: ProviderSimulator
    feeds: FeedSimulator
    reconciler: Reconciler
    tick_seconds: float = 1.0
    _stop: threading.Event = field(default_factory=threading.Event)

    def start(self) -> None:
        self.tools.start_background()
        self.webhook.start_background()
        self.web.start_background()
        for name, step in (
            ("replay", self._replay),
            ("provider", self._provider),
            ("reconcile", self._reconcile),
        ):
            threading.Thread(target=self._loop, args=(name, step), daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        for server in (self.web, self.webhook, self.tools):
            server.shutdown()

    def _loop(self, name: str, step) -> None:  # type: ignore[no-untyped-def]
        while not self._stop.wait(self.tick_seconds):
            try:
                step()
            except RaiError as exc:  # RAICentral briefly unreachable: keep going
                print(f"[{name}] {exc}")
            except Exception as exc:  # noqa: BLE001 — never let a demo loop die
                print(f"[{name}] unexpected error: {exc!r}")

    def _replay(self) -> None:
        stats = self.worker.run_once()
        if stats["replayed"]:
            print(f"[replay] replayed {stats['replayed']} approved action(s)")

    def _provider(self) -> None:
        self.simulator.tick()

    def _reconcile(self) -> None:
        self.feeds.tick()
        self.reconciler.tick()


def build_app(
    connection: RaiConnection,
    *,
    state_dir: Path | None = None,
    host: str = "127.0.0.1",
    tool_port: int = 8765,
    webhook_port: int = 8766,
    web_port: int = 8780,
    confirm_delay_seconds: float = 3.0,
    tick_seconds: float = 1.0,
    seed: bool = True,
    history_days: int = 0,
    reconcile_grace_seconds: float = 10.0,
    faults: FaultPlan | None = None,
) -> ConsoleApp:
    """Wire everything. ``state_dir=None`` keeps all state in memory."""
    if not connection.webhook_secret:
        raise SystemExit(
            "The connection has no webhook_secret. Rerun provision.py, which "
            "registers the approval webhook and saves its signing secret."
        )
    if state_dir is not None:
        state_dir.mkdir(parents=True, exist_ok=True)
    ledger = Ledger(
        Database(state_dir / "provider-ledger.db" if state_dir else ":memory:")
    )
    cases = CaseStore(
        Database(state_dir / "console-cases.db" if state_dir else ":memory:")
    )
    if seed:
        seed_demo(ledger)
    if history_days:
        backfill(ledger, cases.db, as_of=utcnow(), days=history_days)
    faults = faults or FaultPlan()
    registry = ToolRegistry()
    register_payment_tools(
        registry, ledger, confirm_delay_seconds=confirm_delay_seconds
    )
    client = RaiClient(connection)
    service = ConsoleService(ledger, cases, ActionService(cases, client), connection)
    return ConsoleApp(
        service=service,
        ledger=ledger,
        cases=cases,
        faults=faults,
        tools=ToolRuntimeServer(registry, host=host, port=tool_port, faults=faults),
        webhook=WebhookServer(
            WebhookReceiver(cases, connection.webhook_secret),
            host=host,
            port=webhook_port,
        ),
        web=ConsoleWebServer(service, faults, host=host, port=web_port),
        worker=ReplayWorker(cases, client),
        simulator=ProviderSimulator(ledger, faults),
        feeds=FeedSimulator(ledger, faults),
        reconciler=Reconciler(ledger, grace_seconds=reconcile_grace_seconds),
        tick_seconds=tick_seconds,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--connection",
        type=Path,
        default=DEFAULT_MANIFEST,
        help="manifest written by provision.py",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="bind address; use 0.0.0.0 when RAICentral runs in Docker",
    )
    parser.add_argument("--tool-port", type=int, default=8765)
    parser.add_argument("--webhook-port", type=int, default=8766)
    parser.add_argument("--web-port", type=int, default=8780)
    parser.add_argument(
        "--confirm-delay",
        type=float,
        default=3.0,
        help="seconds the simulated provider takes to confirm a refund",
    )
    parser.add_argument(
        "--history",
        type=int,
        default=14,
        metavar="DAYS",
        help="days of labelled synthetic history for the dashboard (0 = none)",
    )
    parser.add_argument("--reset", action="store_true", help="delete saved state first")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(line_buffering=True)  # type: ignore[union-attr]

    connection = RaiConnection.load(args.connection)
    if args.reset:
        for name in ("provider-ledger.db", "console-cases.db"):
            (STATE_DIR / name).unlink(missing_ok=True)
    app = build_app(
        connection,
        state_dir=STATE_DIR,
        host=args.host,
        tool_port=args.tool_port,
        webhook_port=args.webhook_port,
        web_port=args.web_port,
        confirm_delay_seconds=args.confirm_delay,
        history_days=args.history,
    )
    app.start()
    print(f"Console           http://{args.host}:{app.web.port}")
    print(
        f"Tool endpoint     http://{args.host}:{app.tools.port}/invoke   (RAICentral calls this on ALLOW)"
    )
    print(f"Approval webhook  http://{args.host}:{app.webhook.port}/webhooks/rai")
    print(f"RAICentral        {connection.base_url}   console {connection.console_url}")
    print("Ctrl+C to stop.")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        app.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
