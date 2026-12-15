"""Payments demo core: ledger, tool runtime, webhook receiver, replay.

RAICentral is replaced by a small fake that follows the real execute contract:
403 + enforcement body for DENY and REQUIRE_APPROVAL, approval consumed once and
bound to the original parameters, idempotency key reused across hold and replay,
and the tool called with ``{tool_key, parameters}`` only.
"""

from __future__ import annotations

import json
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "examples"))

from payments_demo.core import (  # noqa: E402
    ActionService,
    CaseState,
    CaseStore,
    ConfigError,
    FaultPlan,
    Ledger,
    LedgerError,
    ProviderSimulator,
    RaiClient,
    RaiConnection,
    ReplayWorker,
    ToolRegistry,
    ToolRuntimeServer,
    WebhookReceiver,
    register_payment_tools,
)
from payments_demo.core.money import MoneyError, format_money, to_minor  # noqa: E402
from payments_demo.core.rai_client import RaiUnavailable  # noqa: E402
from payments_demo.core.webhook_receiver import sign  # noqa: E402

AGENT_KEY = "test-agent-key"
SECRET = "whsec_test"
TOOL_IDS = {"request_refund": str(uuid.uuid4()), "get_refund_status": str(uuid.uuid4())}


# --------------------------------------------------------------------- fakes
class FakeRai:
    """Just enough of /v1/runtime/actions/execute and the approval status poll."""

    def __init__(
        self,
        tool_url: str,
        threshold: float = 500,
        *,
        policy: Any = None,
        tool_ids: dict[str, str] | None = None,
    ) -> None:
        self.tool_url = tool_url
        self.threshold = threshold
        # Optional ``policy(tool_key, params) -> effect`` replaces the built-in
        # threshold rule, so a test can drive the fake with the real catalog.
        self.policy = policy
        self.tool_by_id = {v: k for k, v in (tool_ids or {}).items()}
        self.approvals: dict[str, dict[str, Any]] = {}
        self.idempotent: dict[str, dict[str, Any]] = {}
        self.tool_calls: list[dict[str, Any]] = []
        rai = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a: Any) -> None:
                pass

            def _send(self, status: int, body: dict[str, Any]) -> None:
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self) -> None:  # noqa: N802
                if self.headers.get("X-RAI-Agent-Key") != AGENT_KEY:
                    return self._send(401, {"error": "UNAUTHENTICATED"})
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                status, payload = rai.execute(body)
                self._send(status, payload)

            def do_GET(self) -> None:  # noqa: N802
                approval_id = self.path.rsplit("/", 2)[-2]
                row = rai.approvals.get(approval_id)
                if not row:
                    return self._send(404, {"error": "NOT_FOUND"})
                status = row["status"]
                self._send(
                    200,
                    {
                        "request_id": approval_id,
                        "status": status,
                        "can_retry": status == "APPROVED",
                        "terminal": status in {"REJECTED", "EXPIRED", "CONSUMED"},
                    },
                )

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def decide(self, approval_id: str, status: str) -> None:
        self.approvals[approval_id]["status"] = status

    @staticmethod
    def _result(effect: str, allowed: bool, **extra: Any) -> dict[str, Any]:
        base = {
            "allowed": allowed,
            "effect": effect,
            "reason_code": None,
            "human_explanation": effect,
            "approval_request_id": None,
            "approval": None,
            "execution_attempted": False,
            "execution_status": "NOT_ATTEMPTED",
            "receipt_id": str(uuid.uuid4()),
        }
        base.update(extra)
        return base

    def execute(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        params = body["parameters"]
        key = body["idempotency_key"]
        if key in self.idempotent:  # only ALLOW results are remembered
            return 200, self.idempotent[key]
        tool_key = self.tool_by_id.get(body.get("tool_id"), "request_refund")
        approval_id = body.get("approval_request_id")
        if self.policy is not None:
            effect = self.policy(tool_key, params)
            if effect == "DENY":
                return 403, self._result("DENY", False, reason_code="POLICY_DENY")
            needs_approval = effect == "REQUIRE_APPROVAL"
        else:
            if params.get("merchant_id") == "merchant-other":
                return 403, self._result(
                    "DENY", False, reason_code="MERCHANT_SCOPE_MISMATCH"
                )
            needs_approval = float(params.get("amount", 0)) >= self.threshold
        if needs_approval and not approval_id:
            existing = next(
                (a for a, r in self.approvals.items() if r["key"] == key), None
            )
            approval_id = existing or str(uuid.uuid4())
            self.approvals.setdefault(
                approval_id, {"status": "PENDING", "key": key, "params": params}
            )
            return 403, self._result(
                "REQUIRE_APPROVAL",
                False,
                approval_request_id=approval_id,
                approval={
                    "request_id": approval_id,
                    "resume_mode": "RETRY_EXACT_ACTION",
                },
            )
        if approval_id:
            row = self.approvals.get(approval_id)
            if not row or row["status"] != "APPROVED" or row["params"] != params:
                return 403, self._result("DENY", False, reason_code="APPROVAL_INVALID")
            row["status"] = "CONSUMED"

        self.tool_calls.append(body)
        req = Request(
            self.tool_url + "/invoke",
            data=json.dumps(
                {
                    "tool_key": tool_key,
                    "parameters": params,
                    "environment": "DEV",
                }
            ).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        failure = "Downstream invocation failed"
        try:
            with urlopen(req, timeout=5) as resp:  # noqa: S310
                ok = 200 <= resp.status < 300
        except HTTPError as exc:
            ok, failure = False, f"Downstream returned HTTP {exc.code}"
        except Exception:  # noqa: BLE001 — timeout, refused: downstream failed
            ok = False
        result = self._result(
            "ALLOW",
            True,
            approval_request_id=approval_id,
            execution_attempted=True,
            execution_status="SUCCEEDED" if ok else "FAILED",
            human_explanation="Action executed successfully" if ok else failure,
        )
        self.idempotent[key] = result
        return 200, result


class World:
    """Ledger + tool runtime + fake RAICentral + case store, wired together."""

    def __init__(self) -> None:
        self.faults = FaultPlan()
        self.ledger = Ledger()
        self.sim = ProviderSimulator(self.ledger, self.faults)
        registry = ToolRegistry()
        register_payment_tools(registry, self.ledger, confirm_delay_seconds=0)
        self.tools = ToolRuntimeServer(registry, port=0, faults=self.faults)
        self.tools.start_background()
        self.rai = FakeRai(f"http://127.0.0.1:{self.tools.port}")
        self.conn = RaiConnection(
            base_url=self.rai.url,
            agent_key=AGENT_KEY,
            integration_id=str(uuid.uuid4()),
            tools=TOOL_IDS,
            webhook_secret=SECRET,
        )
        self.cases = CaseStore()
        self.client = RaiClient(self.conn, timeout=10)
        self.actions = ActionService(self.cases, self.client)
        self.worker = ReplayWorker(self.cases, self.client)
        self.receiver = WebhookReceiver(self.cases, SECRET)
        # SAR 1,200 captured, SAR 300 already refunded: SAR 900 left.
        self.ledger.seed_order("ord-1001", "merchant-a", "salla", 120000, "SAR")
        self.ledger.seed_confirmed_refund("ord-1001", 30000)

    def refund(
        self, request_id: str, amount: float = 750, **over: Any
    ) -> dict[str, Any]:
        params = {
            "merchant_id": "merchant-a",
            "order_ref": "ord-1001",
            "amount": amount,
            "currency": "SAR",
            **over,
        }
        return self.actions.submit("request_refund", params, request_id=request_id)

    def deliver(
        self,
        event_type: str,
        approval_id: str,
        *,
        event_id: str | None = None,
        ts: str | None = None,
        secret: str = SECRET,
    ) -> tuple[int, dict[str, Any]]:
        body = json.dumps(
            {
                "id": event_id or str(uuid.uuid4()),
                "type": event_type,
                "created_at": "2026-12-15T10:00:00+00:00",
                "data": {"approval_request_id": approval_id, "status": "APPROVED"},
            },
            separators=(",", ":"),
            sort_keys=True,
        ).encode()
        ts = ts or str(int(time.time()))
        # The real server records the decision, then sends the webhook.
        remote = {
            "approval.approved": "APPROVED",
            "approval.rejected": "REJECTED",
            "approval.expired": "EXPIRED",
        }.get(event_type)
        if remote and approval_id in self.rai.approvals and secret == SECRET:
            if self.rai.approvals[approval_id]["status"] == "PENDING":
                self.rai.decide(approval_id, remote)
        headers = {
            "X-RAI-Timestamp": ts,
            "X-RAI-Signature": "v1=" + sign(secret, timestamp=ts, body=body),
        }
        return self.receiver.handle(headers, body)

    def close(self) -> None:
        self.tools.shutdown()
        self.rai.httpd.shutdown()
        self.rai.httpd.server_close()


@pytest.fixture
def world():
    w = World()
    yield w
    w.close()


def refunds(w: World) -> list[dict[str, Any]]:
    return w.ledger.db.all("SELECT * FROM refunds WHERE request_id NOT LIKE 'seed-%'")


# --------------------------------------------------------------------- money
def test_money_uses_exact_minor_units() -> None:
    assert to_minor(750, "SAR") == 75000
    assert to_minor("0.10", "SAR") == 10
    assert to_minor(0.1, "sar") == 10
    assert to_minor("1.234", "KWD") == 1234
    assert format_money(75000, "SAR") == "SAR 750.00"


@pytest.mark.parametrize("bad", [0, -5, True, None, "abc", 1.005, float("nan")])
def test_money_rejects_invalid_amounts(bad: Any) -> None:
    with pytest.raises(MoneyError):
        to_minor(bad, "SAR")


# -------------------------------------------------------------------- ledger
def test_refund_updates_balance_and_is_idempotent(world: World) -> None:
    first = world.ledger.submit_refund(
        request_id="r1",
        merchant_id="merchant-a",
        order_ref="ord-1001",
        amount_minor=75000,
        currency="SAR",
    )
    again = world.ledger.submit_refund(
        request_id="r1",
        merchant_id="merchant-a",
        order_ref="ord-1001",
        amount_minor=75000,
        currency="SAR",
    )
    assert not first.duplicate and again.duplicate
    assert again.refund["refund_id"] == first.refund["refund_id"]
    summary = world.ledger.order_summary("ord-1001")
    assert summary["refunded_confirmed_minor"] == 30000
    assert summary["refund_pending_minor"] == 75000
    assert summary["remaining_refundable_minor"] == 15000
    assert len(refunds(world)) == 1


def test_reusing_a_request_id_for_a_different_refund_is_refused(world: World) -> None:
    world.ledger.submit_refund(
        request_id="r1",
        merchant_id="merchant-a",
        order_ref="ord-1001",
        amount_minor=10000,
        currency="SAR",
    )
    with pytest.raises(LedgerError) as exc:
        world.ledger.submit_refund(
            request_id="r1",
            merchant_id="merchant-a",
            order_ref="ord-1001",
            amount_minor=20000,
            currency="SAR",
        )
    assert exc.value.code == "IDEMPOTENCY_CONFLICT"


@pytest.mark.parametrize(
    ("over", "code"),
    [
        ({"merchant_id": "merchant-b"}, "MERCHANT_SCOPE_MISMATCH"),
        ({"currency": "USD"}, "CURRENCY_MISMATCH"),
        ({"order_ref": "ord-nope"}, "ORDER_NOT_FOUND"),
        ({"amount_minor": 90001}, "AMOUNT_EXCEEDS_BALANCE"),
    ],
)
def test_ledger_enforces_business_rules(
    world: World, over: dict[str, Any], code: str
) -> None:
    args = {
        "request_id": "r1",
        "merchant_id": "merchant-a",
        "order_ref": "ord-1001",
        "amount_minor": 10000,
        "currency": "SAR",
        **over,
    }
    with pytest.raises(LedgerError) as exc:
        world.ledger.submit_refund(**args)
    assert exc.value.code == code
    assert refunds(world) == []


def test_parallel_refunds_cannot_overspend_the_balance(world: World) -> None:
    results: list[str] = []

    def go(i: int) -> None:
        try:
            world.ledger.submit_refund(
                request_id=f"p{i}",
                merchant_id="merchant-a",
                order_ref="ord-1001",
                amount_minor=60000,
                currency="SAR",
            )
            results.append("ok")
        except LedgerError as exc:
            results.append(exc.code)

    threads = [threading.Thread(target=go, args=(i,)) for i in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert results.count("ok") == 1  # 900 left: one 600 fits, a second would not
    assert results.count("AMOUNT_EXCEEDS_BALANCE") == 5


def test_provider_confirms_or_declines_and_a_decline_frees_the_balance(
    world: World,
) -> None:
    for rid in ("ok1", "bad1"):
        world.ledger.submit_refund(
            request_id=rid,
            merchant_id="merchant-a",
            order_ref="ord-1001",
            amount_minor=10000,
            currency="SAR",
            confirm_delay_seconds=0,
        )
    world.faults.update({"decline_at_provider": ["bad1"]})
    assert world.sim.tick() == {"confirmed": 1, "failed": 1}
    assert world.ledger.refund_by_request("ok1")["state"] == "PROVIDER_CONFIRMED"
    failed = world.ledger.refund_by_request("bad1")
    assert (
        failed["state"] == "PROVIDER_FAILED"
        and failed["failure_reason"] == "PROVIDER_DECLINED"
    )
    assert world.ledger.order_summary("ord-1001")["remaining_refundable_minor"] == 80000


def test_intake_is_logged_once_and_independently(world: World) -> None:
    assert world.ledger.record_intake("r9", "merchant-a", "ord-1001", 5000, "SAR")
    assert not world.ledger.record_intake("r9", "merchant-a", "ord-1001", 5000, "SAR")
    assert len(world.ledger.db.all("SELECT * FROM intake")) == 1


# ------------------------------------------------------------- tool runtime
def _invoke(
    w: World, tool_key: str, parameters: dict[str, Any]
) -> tuple[int, dict[str, Any]]:
    from urllib.error import HTTPError

    req = Request(
        f"http://127.0.0.1:{w.tools.port}/invoke",
        data=json.dumps({"tool_key": tool_key, "parameters": parameters}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(req, timeout=5) as resp:  # noqa: S310
            return resp.status, json.loads(resp.read())
    except HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def test_tool_runtime_reports_business_errors_with_codes(world: World) -> None:
    status, body = _invoke(
        world,
        "request_refund",
        {
            "request_id": "t1",
            "merchant_id": "merchant-a",
            "order_ref": "ord-1001",
            "amount": 5000,
            "currency": "SAR",
        },
    )
    assert status == 409 and body["code"] == "AMOUNT_EXCEEDS_BALANCE"
    assert _invoke(world, "nope", {})[0] == 404
    assert _invoke(world, "request_refund", {"request_id": "t2"})[0] == 422


def test_dropped_response_still_leaves_exactly_one_effect(world: World) -> None:
    world.faults.update({"drop_response_after_effect": ["t3"]})
    params = {
        "request_id": "t3",
        "merchant_id": "merchant-a",
        "order_ref": "ord-1001",
        "amount": 100,
        "currency": "SAR",
    }
    assert _invoke(world, "request_refund", params)[0] == 504
    status, body = _invoke(world, "get_refund_status", {"request_id": "t3"})
    assert status == 200 and body["result"]["found"] is True
    # The caller retries after checking status; the duplicate is absorbed.
    world.faults.update({"drop_response_after_effect": []})
    status, body = _invoke(world, "request_refund", params)
    assert status == 200 and body["result"]["duplicate"] is True
    assert len(refunds(world)) == 1


def test_status_for_an_unseen_request_is_an_authoritative_no(world: World) -> None:
    _, body = _invoke(world, "get_refund_status", {"request_id": "never"})
    assert body["result"] == {"request_id": "never", "found": False}


# ---------------------------------------------------------- webhook receiver
def test_webhook_rejects_bad_signature_and_stale_timestamp(world: World) -> None:
    assert world.deliver("approval.approved", "x", secret="wrong")[0] == 401
    assert (
        world.deliver("approval.approved", "x", ts=str(int(time.time()) - 3600))[0]
        == 401
    )
    assert world.receiver.handle({}, b"{}")[0] == 401


def test_webhook_acks_unknown_approvals_and_redeliveries(world: World) -> None:
    assert world.deliver("approval.approved", "no-such")[0] == 202
    status, body = world.deliver("approval.requested", "no-such", event_id="same")
    again_status, again = world.deliver(
        "approval.requested", "no-such", event_id="same"
    )
    assert again == {"status": "duplicate"} and again_status == 200


def test_malformed_event_is_a_400(world: World) -> None:
    body = b'{"nope": true}'
    ts = str(int(time.time()))
    headers = {
        "X-RAI-Timestamp": ts,
        "X-RAI-Signature": "v1=" + sign(SECRET, timestamp=ts, body=body),
    }
    assert world.receiver.handle(headers, body)[0] == 400


# ----------------------------------------------------------------- full flow
def test_below_threshold_executes_immediately(world: World) -> None:
    case = world.refund("small-1", amount=100)
    assert case["state"] == CaseState.COMPLETED
    assert len(refunds(world)) == 1


def test_hold_approve_replay_confirm(world: World) -> None:
    case = world.refund("hero-1", amount=750)
    assert case["state"] == CaseState.AWAITING_APPROVAL
    assert case["approval_request_id"] and case["held_at"]
    assert refunds(world) == []  # the downstream ledger is unchanged while held

    assert world.deliver("approval.approved", case["approval_request_id"])[0] == 200
    assert world.cases.get("hero-1")["state"] == CaseState.APPROVED
    assert refunds(world) == []  # approval alone moves no money

    assert world.worker.run_once() == {"replayed": 1, "polled": 0, "errors": 0}
    done = world.cases.get("hero-1")
    assert done["state"] == CaseState.COMPLETED and done["attempts"] == 1
    assert len(refunds(world)) == 1

    world.sim.tick()
    summary = world.ledger.order_summary("ord-1001")
    assert summary["refunded_confirmed_minor"] == 30000 + 75000  # SAR 1,050
    assert summary["remaining_refundable_minor"] == 15000  # SAR 150
    assert CaseStore.approval_wait_seconds(done) is not None
    assert CaseStore.end_to_end_seconds(done) is not None


def test_replay_resends_the_identical_action(world: World) -> None:
    case = world.refund("hero-2", amount=750)
    world.deliver("approval.approved", case["approval_request_id"])
    world.worker.run_once()
    first, replay = world.rai.tool_calls[0], world.rai.tool_calls[-1]
    assert replay["parameters"] == case["parameters"]
    assert replay["approval_request_id"] == case["approval_request_id"]
    assert replay["idempotency_key"] == first["idempotency_key"] == "hero-2"


def test_a_redelivered_approval_does_not_replay_twice(world: World) -> None:
    case = world.refund("hero-3", amount=750)
    world.deliver("approval.approved", case["approval_request_id"], event_id="e1")
    world.deliver("approval.approved", case["approval_request_id"], event_id="e1")
    world.deliver("approval.approved", case["approval_request_id"], event_id="e2")
    world.worker.run_once()
    world.worker.run_once()
    assert len(refunds(world)) == 1
    assert len(world.rai.tool_calls) == 1


def test_rejected_approval_closes_the_case_with_no_effect(world: World) -> None:
    case = world.refund("rej-1", amount=750)
    world.deliver("approval.rejected", case["approval_request_id"])
    assert world.cases.get("rej-1")["state"] == CaseState.REJECTED
    assert world.worker.run_once()["replayed"] == 0
    assert refunds(world) == []


def test_late_event_for_a_finished_case_is_ignored(world: World) -> None:
    case = world.refund("late-1", amount=750)
    world.deliver("approval.approved", case["approval_request_id"])
    world.worker.run_once()
    status, body = world.deliver("approval.expired", case["approval_request_id"])
    assert status == 200 and body["status"] == "ignored_in_state"
    assert world.cases.get("late-1")["state"] == CaseState.COMPLETED


def test_duplicate_request_has_one_effect_and_one_approval(world: World) -> None:
    a = world.refund("dup-1", amount=750)
    b = world.refund("dup-1", amount=750)
    assert a["approval_request_id"] == b["approval_request_id"]
    assert len(world.rai.approvals) == 1
    with pytest.raises(ValueError, match="different action"):
        world.refund("dup-1", amount=800)


def test_denied_request_never_reaches_the_tool(world: World) -> None:
    case = world.refund("deny-1", amount=100, merchant_id="merchant-other")
    assert case["state"] == CaseState.DENIED
    assert case["reason_code"] == "MERCHANT_SCOPE_MISMATCH"
    assert world.rai.tool_calls == [] and refunds(world) == []


def test_uncertain_result_goes_to_review_and_is_never_blindly_retried(
    world: World,
) -> None:
    world.faults.update({"drop_response_after_effect": ["unk-1"]})
    case = world.refund("unk-1", amount=100)
    assert case["state"] == CaseState.NEEDS_REVIEW
    assert "Check the provider" in case["detail"]
    assert len(refunds(world)) == 1  # the effect did happen
    again = world.refund("unk-1", amount=100)  # a user clicking again
    assert again["state"] == CaseState.NEEDS_REVIEW
    assert len(refunds(world)) == 1 and len(world.rai.tool_calls) == 1
    _, body = _invoke(world, "get_refund_status", {"request_id": "unk-1"})
    assert body["result"]["found"] is True


def test_missed_webhook_is_recovered_by_polling(world: World) -> None:
    case = world.refund("poll-1", amount=750)
    world.rai.decide(case["approval_request_id"], "APPROVED")
    assert world.worker.poll_pending(older_than_seconds=0) == 1
    assert world.cases.get("poll-1")["state"] == CaseState.APPROVED
    world.worker.run_once(poll_after_seconds=None)
    assert world.cases.get("poll-1")["state"] == CaseState.COMPLETED


def test_polling_closes_cases_rejected_remotely(world: World) -> None:
    case = world.refund("poll-2", amount=750)
    world.rai.decide(case["approval_request_id"], "REJECTED")
    world.worker.poll_pending(older_than_seconds=0)
    assert world.cases.get("poll-2")["state"] == CaseState.REJECTED


def test_tampered_replay_is_refused_by_the_governance_layer(world: World) -> None:
    case = world.refund("tamper-1", amount=750)
    world.deliver("approval.approved", case["approval_request_id"])
    # Someone edits the stored action between approval and replay.
    world.cases.db.execute(
        "UPDATE cases SET parameters = ? WHERE case_id = ?",
        (json.dumps({**case["parameters"], "amount": 900}), "tamper-1"),
    )
    world.worker.run_once()
    assert world.cases.get("tamper-1")["state"] == CaseState.DENIED
    assert refunds(world) == []


def test_unreachable_rai_keeps_the_case_resendable(world: World) -> None:
    dead = RaiClient(
        RaiConnection(
            base_url="http://127.0.0.1:9",
            agent_key=AGENT_KEY,
            integration_id="i",
            tools=TOOL_IDS,
        ),
        timeout=2,
    )
    service = ActionService(world.cases, dead)
    with pytest.raises(RaiUnavailable):
        service.submit(
            "request_refund",
            {
                "merchant_id": "merchant-a",
                "order_ref": "ord-1001",
                "amount": 100,
                "currency": "SAR",
            },
            request_id="net-1",
        )
    assert world.cases.get("net-1")["state"] == CaseState.NEW
    again = world.refund("net-1", amount=100)  # same id, healthy client
    assert again["state"] == CaseState.COMPLETED and len(refunds(world)) == 1


def test_unreachable_rai_during_replay_retries_then_hands_to_a_person(
    world: World,
) -> None:
    case = world.refund("net-2", amount=750)
    world.deliver("approval.approved", case["approval_request_id"])
    world.worker.client = RaiClient(
        RaiConnection(
            base_url="http://127.0.0.1:9",
            agent_key=AGENT_KEY,
            integration_id="i",
            tools=TOOL_IDS,
        ),
        timeout=1,
    )
    world.worker.max_attempts = 2
    for _ in range(2):
        world.worker.run_once(poll_after_seconds=None)
    assert world.cases.get("net-2")["state"] == CaseState.NEEDS_REVIEW


def test_bad_credential_is_not_retried_in_a_loop(world: World) -> None:
    case = world.refund("auth-1", amount=750)
    world.deliver("approval.approved", case["approval_request_id"])
    world.worker.client = RaiClient(
        RaiConnection(
            base_url=world.rai.url,
            agent_key="wrong",
            integration_id="i",
            tools=TOOL_IDS,
        ),
        timeout=2,
    )
    assert world.worker.run_once(poll_after_seconds=None)["errors"] == 1
    assert world.cases.get("auth-1")["state"] == CaseState.NEEDS_REVIEW


# -------------------------------------------------------------------- config
def test_connection_is_input_not_code(tmp_path: Path) -> None:
    env = {
        "RAI_BASE_URL": "https://rai.example.com",
        "RAI_AGENT_KEY": "secret-key",
        "RAI_INTEGRATION_ID": "int-1",
        "RAI_TOOLS": json.dumps({"request_refund": "tool-1"}),
        "RAI_CONSOLE_URL": "https://console.example.com/",
    }
    conn = RaiConnection.from_env(env)
    assert conn.api == "https://rai.example.com/v1"
    assert conn.tool_id("request_refund") == "tool-1"
    assert (
        conn.approval_url("abc")
        == "https://console.example.com/governance/approvals/abc"
    )
    assert "secret-key" not in repr(conn)

    manifest = tmp_path / "conn.json"
    manifest.write_text(
        json.dumps(
            {
                "base_url": "http://localhost:8001",
                "agent_key": "k",
                "integration_id": "i",
                "tools": {"a": "b"},
            }
        )
    )
    assert RaiConnection.load(manifest).tool_id("a") == "b"


@pytest.mark.parametrize(
    "env",
    [
        {"RAI_AGENT_KEY": "", "RAI_INTEGRATION_ID": "i"},
        {"RAI_AGENT_KEY": "k", "RAI_INTEGRATION_ID": ""},
        {"RAI_AGENT_KEY": "k", "RAI_INTEGRATION_ID": "i", "RAI_BASE_URL": "ftp://x"},
        {"RAI_AGENT_KEY": "k", "RAI_INTEGRATION_ID": "i", "RAI_TOOLS": "not-json"},
    ],
)
def test_incomplete_connection_fails_clearly(env: dict[str, str]) -> None:
    with pytest.raises(ConfigError):
        RaiConnection.from_env(env)


def test_unregistered_tool_is_a_config_error(world: World) -> None:
    with pytest.raises(ConfigError):
        world.conn.tool_id("not_registered")


# ------------------------------------------------- definite vs uncertain failure
@pytest.mark.parametrize(
    ("explanation", "refused"),
    [
        ("Downstream returned HTTP 409", True),
        ("Downstream returned HTTP 422", True),
        ("Downstream returned HTTP 403", True),
        ("Downstream returned HTTP 408", False),  # a timeout says nothing
        ("Downstream returned HTTP 500", False),
        ("Downstream returned HTTP 504", False),
        ("Downstream invocation failed: timed out", False),
        (None, False),
        ("", False),
    ],
)
def test_only_a_4xx_means_the_tool_refused_before_acting(
    explanation: str | None, refused: bool
) -> None:
    from payments_demo.core.actions import tool_refused

    assert tool_refused(explanation) is refused


def test_a_request_the_tool_refuses_is_failed_not_sent_to_review(world: World) -> None:
    assert world.refund("fill-1", amount=400)["state"] == CaseState.COMPLETED
    assert world.refund("fill-2", amount=400)["state"] == CaseState.COMPLETED
    case = world.refund("fill-3", amount=400)  # 1,200 > the 900 left
    assert case["state"] == CaseState.FAILED
    assert "no change made" in case["detail"]
    assert len(refunds(world)) == 2
