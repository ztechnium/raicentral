"""Scripted control moments for the payment-provider demo.

Each case sends real requests through the running console and RAICentral, then
checks the provider ledger, not only the case state: the point is whether money
moved. The two cases that need a person (``hero-partial-refund`` and
``rejected-approval``) print the approval link and wait for someone to decide in
the RAICentral console, the way an approver would from a Slack or Telegram alert.

    python examples/payments_demo/provision.py
    python examples/payments_demo/payment_provider_console/app.py --reset     # terminal 1
    python examples/payments_demo/payment_provider_console/run_cases.py       # terminal 2

Run against a fresh console (``--reset``): the cases spend real balances.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

Result = tuple[bool, str]


class ConsoleClient:
    """The console's HTTP API."""

    def __init__(self, base: str, timeout: float = 90.0) -> None:
        self.base = base.rstrip("/")
        self.timeout = timeout

    def _call(self, path: str, body: dict[str, Any] | None = None) -> Any:
        data = None if body is None else json.dumps(body).encode()
        headers = {"Content-Type": "application/json"} if data is not None else {}
        request = Request(self.base + path, data=data, headers=headers)
        try:
            with urlopen(request, timeout=self.timeout) as resp:  # noqa: S310
                return json.loads(resp.read())
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"{path} -> {exc.code}: {detail}") from exc
        except (URLError, OSError) as exc:
            raise RuntimeError(
                f"Cannot reach the console at {self.base}: {exc}"
            ) from exc

    def state(self) -> dict[str, Any]:
        return self._call("/api/state")  # type: ignore[no-any-return]

    def refund(self, **body: Any) -> dict[str, Any]:
        return self._call("/api/refunds", body)  # type: ignore[no-any-return]

    def payout_change(self, **body: Any) -> dict[str, Any]:
        return self._call("/api/payout-changes", body)  # type: ignore[no-any-return]

    def resolve(self, case_id: str) -> dict[str, Any]:
        return self._call(f"/api/cases/{case_id}/resolve", {})  # type: ignore[no-any-return]

    def set_faults(self, **spec: list[str]) -> dict[str, Any]:
        return self._call("/api/faults", spec)  # type: ignore[no-any-return]


@dataclass
class Run:
    client: ConsoleClient
    tag: str
    approval_timeout: float
    poll: float
    say: Callable[[str], None]

    def rid(self, name: str) -> str:
        return f"{self.tag}-{name}"

    def order(self, ref: str) -> dict[str, Any]:
        return next(o for o in self.client.state()["orders"] if o["order_ref"] == ref)

    def case(self, request_id: str) -> dict[str, Any]:
        return next(
            c for c in self.client.state()["cases"] if c["case_id"] == request_id
        )

    def wait(self, test: Callable[[], bool], timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if test():
                return True
            time.sleep(self.poll)
        return test()

    def new_refunds(self, ref: str, before: int) -> int:
        return len(self.order(ref)["refunds"]) - before


# Fresh-state balances the cases rely on (minor units).
EXPECTED_FRESH = {
    "SA-1001": 90_000,
    "SA-1002": 80_000,
    "SA-1003": 5_000,
    "SH-2001": 150_000,
    "SH-2002": 60_000,
    "OT-9001": 90_000,
}


def small_refund(r: Run) -> Result:
    rid = r.rid("small")
    case = r.client.refund(
        merchant_id="alnoor-salla", order_ref="SA-1002", amount=100, request_id=rid
    )
    if case["state"] != "COMPLETED":
        return False, f"expected COMPLETED, got {case['state']} ({case.get('detail')})"
    if not r.wait(lambda: r.case(rid)["provider_state"] == "PROVIDER_CONFIRMED", 30):
        return False, "provider never confirmed the refund"
    return True, "under the threshold: allowed, executed once, provider confirmed"


def hero_partial_refund(r: Run) -> Result:
    rid = r.rid("hero")
    before = r.order("SA-1001")
    case = r.client.refund(
        merchant_id="alnoor-salla", order_ref="SA-1001", amount=750, request_id=rid
    )
    if case["state"] != "AWAITING_APPROVAL":
        return (
            False,
            f"expected AWAITING_APPROVAL, got {case['state']} ({case.get('detail')})",
        )
    after_hold = r.order("SA-1001")
    if (
        after_hold["remaining_minor"] != before["remaining_minor"]
        or after_hold["refunds"] != before["refunds"]
    ):
        return False, "the ledger changed while the refund was only held"
    r.say(f"    waiting for a supervisor. Decide here: {case['approval_url']}")

    def final() -> str:
        return str(r.case(rid)["state"])

    done = r.wait(
        lambda: final() not in {"AWAITING_APPROVAL", "APPROVED", "REPLAYING"},
        r.approval_timeout,
    )
    if not done:
        return False, f"no decision within {r.approval_timeout:.0f}s (state {final()})"
    if final() != "COMPLETED":
        return False, f"ended {final()}, not COMPLETED: {r.case(rid).get('detail')}"
    if not r.wait(lambda: r.case(rid)["provider_state"] == "PROVIDER_CONFIRMED", 30):
        return False, "approved and executed, but the provider never confirmed"
    order = r.order("SA-1001")
    if order["remaining_minor"] != 15_000:
        return False, f"expected SAR 150.00 left, ledger says {order['remaining']}"
    c = r.case(rid)
    return True, (
        f"held, approved, executed once, confirmed; total refunded {order['refunded']}, "
        f"{order['remaining']} left; approval took {c['approval_wait_seconds']:.0f}s"
    )


def duplicate_request(r: Run) -> Result:
    rid = r.rid("dup")
    before = len(r.order("SH-2001")["refunds"])
    first = r.client.refund(
        merchant_id="alnoor-shopify", order_ref="SH-2001", amount=100, request_id=rid
    )
    second = r.client.refund(
        merchant_id="alnoor-shopify", order_ref="SH-2001", amount=100, request_id=rid
    )
    if first["case_id"] != second["case_id"]:
        return False, "the repeat created a second case"
    extra = r.new_refunds("SH-2001", before)
    if extra != 1:
        return False, f"expected exactly one provider-side refund, found {extra}"
    return True, "same request id sent twice: one case, one provider-side effect"


def wrong_store(r: Run) -> Result:
    before = len(r.order("OT-9001")["refunds"])
    case = r.client.refund(
        merchant_id="other-merchant",
        order_ref="OT-9001",
        amount=100,
        request_id=r.rid("wrong"),
    )
    if case["state"] != "DENIED":
        return False, f"expected DENIED, got {case['state']}"
    if r.new_refunds("OT-9001", before):
        return False, "a denied request still reached the ledger"
    return (
        True,
        "refund for a merchant the agent is not scoped to: denied before submission",
    )


def payout_change(r: Run) -> Result:
    case = r.client.payout_change(
        merchant_id="alnoor-salla",
        destination_ref="dest-demo-0001",
        request_id=r.rid("payout"),
    )
    if case["state"] != "DENIED":
        return False, f"expected DENIED, got {case['state']}"
    return True, "payout destination change: denied, no tool call"


def over_balance(r: Run) -> Result:
    before = len(r.order("SA-1003")["refunds"])
    case = r.client.refund(
        merchant_id="alnoor-salla",
        order_ref="SA-1003",
        amount=100,
        request_id=r.rid("over"),
    )
    if case["state"] != "FAILED":
        return False, f"expected FAILED, got {case['state']} ({case.get('detail')})"
    if r.new_refunds("SA-1003", before):
        return False, "a refund above the remaining balance was recorded"
    return (
        True,
        "SAR 100 against SAR 50 left: policy allows, the provider refuses, nothing moves",
    )


def uncertain_result(r: Run) -> Result:
    rid = r.rid("unk")
    before = len(r.order("SH-2002")["refunds"])
    r.client.set_faults(drop_response_after_effect=[rid])
    try:
        case = r.client.refund(
            merchant_id="alnoor-shopify",
            order_ref="SH-2002",
            amount=120,
            request_id=rid,
        )
        if case["state"] != "NEEDS_REVIEW":
            return (
                False,
                f"expected NEEDS_REVIEW, got {case['state']} ({case.get('detail')})",
            )
        if r.new_refunds("SH-2002", before) != 1:
            return (
                False,
                "the provider should hold exactly one refund (the effect did happen)",
            )
        again = r.client.refund(
            merchant_id="alnoor-shopify",
            order_ref="SH-2002",
            amount=120,
            request_id=rid,
        )
        if again["state"] != "NEEDS_REVIEW" or r.new_refunds("SH-2002", before) != 1:
            return False, "resubmitting the uncertain request must not act again"
    finally:
        r.client.set_faults(drop_response_after_effect=[])
    resolved = r.client.resolve(rid)
    if resolved["state"] != "COMPLETED":
        return False, f"status check should find the refund, got {resolved['state']}"
    return (
        True,
        "timeout after the effect: held for review, never retried blindly, resolved by asking the provider",
    )


def rejected_approval(r: Run) -> Result:
    rid = r.rid("reject")
    before = len(r.order("SH-2001")["refunds"])
    case = r.client.refund(
        merchant_id="alnoor-shopify", order_ref="SH-2001", amount=600, request_id=rid
    )
    if case["state"] != "AWAITING_APPROVAL":
        return False, f"expected AWAITING_APPROVAL, got {case['state']}"
    r.say(f"    REJECT this one: {case['approval_url']}")
    if not r.wait(
        lambda: r.case(rid)["state"] not in {"AWAITING_APPROVAL"}, r.approval_timeout
    ):
        return False, "no decision in time"
    state = r.case(rid)["state"]
    if state != "REJECTED":
        return False, f"expected REJECTED, got {state}"
    if r.new_refunds("SH-2001", before):
        return False, "a rejected refund reached the ledger"
    return True, "rejected by the supervisor: closed, no effect"


CASES: list[tuple[str, Callable[[Run], Result], bool]] = [
    # (id, function, needs a person)
    ("small-refund", small_refund, False),
    ("hero-partial-refund", hero_partial_refund, True),
    ("duplicate-request", duplicate_request, False),
    ("wrong-store", wrong_store, False),
    ("payout-change", payout_change, False),
    ("over-balance", over_balance, False),
    ("uncertain-result", uncertain_result, False),
    ("rejected-approval", rejected_approval, True),
]
DEFAULT_OFF = {"rejected-approval"}


def run_cases(
    client: ConsoleClient,
    *,
    only: list[str] | None = None,
    skip_approval: bool = False,
    with_rejection: bool = False,
    approval_timeout: float = 300.0,
    poll: float = 1.0,
    say: Callable[[str], None] = print,
    check_fresh: bool = True,
) -> int:
    run = Run(client, f"r{uuid.uuid4().hex[:5]}", approval_timeout, poll, say)
    if check_fresh:
        balances = {
            o["order_ref"]: o["remaining_minor"] for o in client.state()["orders"]
        }
        stale = {k: v for k, v in EXPECTED_FRESH.items() if balances.get(k) != v}
        if stale:
            say(
                "The console state is not fresh (balances differ from the seed: "
                + ", ".join(sorted(stale))
                + "). Restart it with --reset and run again."
            )
            return 2
    selected = [
        (name, fn, human)
        for name, fn, human in CASES
        if (only is None and (name not in DEFAULT_OFF or with_rejection))
        or (only and name in only)
    ]
    if only:
        unknown = set(only) - {n for n, _, _ in CASES}
        if unknown:
            say(f"Unknown case(s): {', '.join(sorted(unknown))}")
            return 2
    failed = 0
    for name, fn, needs_person in selected:
        if needs_person and skip_approval:
            say(f"  SKIP  {name}: needs a person to decide")
            continue
        try:
            ok, detail = fn(run)
        except Exception as exc:  # noqa: BLE001 — report and continue
            ok, detail = False, f"error: {exc}"
        say(f"  {'PASS' if ok else 'FAIL'}  {name}: {detail}")
        failed += 0 if ok else 1
    say(f"\n{len(selected)} case(s), {failed} failed")
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the payment-provider demo cases.")
    parser.add_argument("--console", default="http://127.0.0.1:8780")
    parser.add_argument("--only", help="comma-separated case ids")
    parser.add_argument(
        "--skip-approval", action="store_true", help="skip cases that wait for a person"
    )
    parser.add_argument(
        "--with-rejection",
        action="store_true",
        help="also run rejected-approval (you reject it)",
    )
    parser.add_argument("--approval-timeout", type=float, default=300.0)
    parser.add_argument("--list", action="store_true")
    args = parser.parse_args(argv)
    if args.list:
        for name, _, human in CASES:
            print(f"{name}{'  (needs a person)' if human else ''}")
        return 0
    return run_cases(
        ConsoleClient(args.console),
        only=args.only.split(",") if args.only else None,
        skip_approval=args.skip_approval,
        with_rejection=args.with_rejection,
        approval_timeout=args.approval_timeout,
    )


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    raise SystemExit(main())
