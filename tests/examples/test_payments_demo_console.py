"""Payment-provider console: service, HTTP API, and the scripted case driver.

The real console app runs in-process. RAICentral is the fake from the core tests,
driven by the real catalog rules. A "supervisor" thread decides approvals and
delivers signed webhooks over HTTP, exactly as RAICentral would.
"""

from __future__ import annotations

import json
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "examples"))

from payments_demo.core import CaseState, FaultPlan, RaiConnection  # noqa: E402
from payments_demo.core.webhook_receiver import sign  # noqa: E402
from payments_demo.payment_provider_console import run_cases as driver  # noqa: E402
from payments_demo.payment_provider_console.app import (  # noqa: E402
    ConsoleApp,
    build_app,
)
from payments_demo.payment_provider_console.seed import ORDERS  # noqa: E402
from payments_demo.payment_provider_console.service import RequestError  # noqa: E402
from test_payments_demo_core import AGENT_KEY, FakeRai  # noqa: E402
from test_payments_demo_provision import decide  # noqa: E402

SECRET = "whsec_console_test"
TOOL_IDS = {
    "request_refund": str(uuid.uuid4()),
    "get_refund_status": str(uuid.uuid4()),
    "change_payout_destination": str(uuid.uuid4()),
}


class Harness:
    def __init__(self, state_dir: Path | None = None) -> None:
        self.rai = FakeRai("", policy=decide, tool_ids=TOOL_IDS)
        self.connection = RaiConnection(
            base_url=self.rai.url,
            agent_key=AGENT_KEY,
            integration_id=str(uuid.uuid4()),
            tools=TOOL_IDS,
            webhook_secret=SECRET,
            console_url="https://console.example.com",
        )
        self.app: ConsoleApp = build_app(
            self.connection,
            state_dir=state_dir,
            tool_port=0,
            webhook_port=0,
            web_port=0,
            confirm_delay_seconds=0.2,
            tick_seconds=0.05,
            faults=FaultPlan(),
        )
        self.rai.tool_url = f"http://127.0.0.1:{self.app.tools.port}"
        self.app.start()
        self.base = f"http://127.0.0.1:{self.app.web.port}"
        self._stop = threading.Event()
        self.decisions: dict[str, str] = {}

    # ---- a supervisor deciding in the RAICentral console ------------------
    def supervise(
        self, reject_amounts: tuple[float, ...] = (600.0,)
    ) -> threading.Thread:
        """Approve held refunds, except those for the given amounts (SAR)."""

        def loop() -> None:
            while not self._stop.is_set():
                for approval_id, row in list(self.rai.approvals.items()):
                    if row["status"] != "PENDING":
                        continue
                    reject = float(row["params"]["amount"]) in reject_amounts
                    self.decide(approval_id, reject)
                time.sleep(0.05)

        thread = threading.Thread(target=loop, daemon=True)
        thread.start()
        return thread

    def decide(self, approval_id: str, reject: bool = False) -> None:
        event_type = "approval.rejected" if reject else "approval.approved"
        self.rai.decide(approval_id, "REJECTED" if reject else "APPROVED")
        body = json.dumps(
            {
                "id": str(uuid.uuid4()),
                "type": event_type,
                "created_at": "2026-12-15T10:00:00+00:00",
                "data": {"approval_request_id": approval_id},
            },
            separators=(",", ":"),
            sort_keys=True,
        ).encode()
        ts = str(int(time.time()))
        req = Request(
            f"http://127.0.0.1:{self.app.webhook.port}/webhooks/rai",
            data=body,
            headers={
                "Content-Type": "application/json",
                "X-RAI-Timestamp": ts,
                "X-RAI-Signature": "v1=" + sign(SECRET, timestamp=ts, body=body),
            },
            method="POST",
        )
        with urlopen(req, timeout=5):  # noqa: S310
            pass
        self.decisions[approval_id] = event_type

    def close(self) -> None:
        self._stop.set()
        self.app.stop()
        self.rai.httpd.shutdown()
        self.rai.httpd.server_close()

    def post(
        self, path: str, body: Any, content_type: str = "application/json"
    ) -> tuple[int, Any]:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        req = Request(
            self.base + path,
            data=data,
            headers={"Content-Type": content_type},
            method="POST",
        )
        try:
            with urlopen(req, timeout=10) as resp:  # noqa: S310
                return resp.status, json.loads(resp.read())
        except HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}")


@pytest.fixture
def h():
    harness = Harness()
    yield harness
    harness.close()


# --------------------------------------------------------------- the driver
def test_every_scripted_case_passes_end_to_end(h: Harness) -> None:
    h.supervise()  # approves the SAR 750 hero refund, rejects the SAR 600 one
    lines: list[str] = []
    rc = driver.run_cases(
        driver.ConsoleClient(h.base),
        with_rejection=True,
        approval_timeout=30,
        poll=0.05,
        say=lines.append,
    )
    report = "\n".join(lines)
    assert rc == 0, report
    for name, _, _ in driver.CASES:
        assert f"PASS  {name}" in report, report
    assert "FAIL" not in report


def test_the_hero_case_ends_at_sar_1050_with_sar_150_left(h: Harness) -> None:
    h.supervise()
    lines: list[str] = []
    rc = driver.run_cases(
        driver.ConsoleClient(h.base),
        only=["hero-partial-refund"],
        approval_timeout=30,
        poll=0.05,
        say=lines.append,
    )
    assert rc == 0, "\n".join(lines)
    order = next(
        o for o in h.app.service.snapshot()["orders"] if o["order_ref"] == "SA-1001"
    )
    assert order["refunded"] == "SAR 1,050.00"
    assert order["remaining"] == "SAR 150.00"
    assert any(
        "Decide here: https://console.example.com/governance/approvals/" in x
        for x in lines
    )


def test_a_second_run_refuses_to_spend_balances_that_are_already_spent(
    h: Harness,
) -> None:
    h.supervise()
    client = driver.ConsoleClient(h.base)
    assert (
        driver.run_cases(client, approval_timeout=30, poll=0.05, say=lambda _: None)
        == 0
    )
    lines: list[str] = []
    assert driver.run_cases(client, say=lines.append) == 2
    assert "--reset" in "\n".join(lines)


def test_cases_that_need_a_person_can_be_skipped(h: Harness) -> None:
    lines: list[str] = []
    rc = driver.run_cases(
        driver.ConsoleClient(h.base), skip_approval=True, poll=0.05, say=lines.append
    )
    assert rc == 0, "\n".join(lines)
    assert "SKIP  hero-partial-refund" in "\n".join(lines)
    assert h.rai.approvals == {}


def test_unknown_case_names_are_reported(h: Harness) -> None:
    lines: list[str] = []
    assert (
        driver.run_cases(driver.ConsoleClient(h.base), only=["nope"], say=lines.append)
        == 2
    )
    assert "Unknown case" in lines[0]


# ----------------------------------------------------------------- the API
def test_the_page_and_api_are_served_with_safe_headers(h: Harness) -> None:
    with urlopen(h.base + "/", timeout=5) as resp:  # noqa: S310
        page = resp.read().decode()
        assert "Merchant Refund Operations" in page
        assert "default-src 'self'" in resp.headers["Content-Security-Policy"]
    with urlopen(h.base + "/api/state", timeout=5) as resp:  # noqa: S310
        assert resp.headers["Cache-Control"] == "no-store"
        state = json.loads(resp.read())
    assert {o["order_ref"] for o in state["orders"]} == {o[0] for o in ORDERS}


def test_posts_must_be_json_so_a_web_page_cannot_forge_them(h: Harness) -> None:
    body = json.dumps(
        {"merchant_id": "alnoor-salla", "order_ref": "SA-1002", "amount": 10}
    )
    status, _ = h.post("/api/refunds", body.encode(), content_type="text/plain")
    assert status == 415
    status, _ = h.post("/api/refunds", b"{not json")
    assert status == 400
    assert h.app.ledger.intake_log() == [] and h.rai.tool_calls == []


@pytest.mark.parametrize(
    "body",
    [
        {"merchant_id": "alnoor-salla", "order_ref": "SA-1002", "amount": "abc"},
        {"merchant_id": "alnoor-salla", "order_ref": "SA-1002", "amount": -5},
        {"merchant_id": "alnoor-salla", "order_ref": "SA-1002", "amount": 1.005},
        {"merchant_id": "", "order_ref": "SA-1002", "amount": 5},
        {
            "merchant_id": "alnoor-salla",
            "order_ref": "SA-1002",
            "amount": 5,
            "request_id": "bad id!",
        },
        {
            "merchant_id": "alnoor-salla",
            "order_ref": "SA-1002",
            "amount": 5,
            "currency": "XXX",
        },
    ],
)
def test_malformed_requests_are_rejected_before_anything_is_logged_or_sent(
    h: Harness, body: dict[str, Any]
) -> None:
    status, payload = h.post("/api/refunds", body)
    assert status == 422, payload
    assert (
        h.app.ledger.intake_log() == []
        and h.rai.idempotent == {}
        and h.rai.approvals == {}
    )


def test_unknown_fields_cannot_smuggle_parameters_into_the_action(h: Harness) -> None:
    status, case = h.post(
        "/api/refunds",
        {
            "merchant_id": "alnoor-salla",
            "order_ref": "SA-1002",
            "amount": 10,
            "request_id": "smuggle-1",
            "approval_request_id": str(uuid.uuid4()),
            "parameters": {"amount": 1},
            "tool_key": "change_payout_destination",
        },
    )
    assert status == 200
    assert set(case["parameters"]) == {
        "merchant_id",
        "order_ref",
        "amount",
        "currency",
        "request_id",
    }
    assert case["parameters"]["amount"] == 10


def test_reusing_a_request_id_for_a_different_refund_is_a_conflict(h: Harness) -> None:
    ok = {
        "merchant_id": "alnoor-salla",
        "order_ref": "SA-1002",
        "request_id": "same-id",
    }
    assert h.post("/api/refunds", {**ok, "amount": 10})[0] == 200
    status, payload = h.post("/api/refunds", {**ok, "amount": 20})
    assert status == 409 and "different action" in payload["error"]


def test_unknown_route_and_case_return_clean_errors(h: Harness) -> None:
    assert h.post("/api/nope", {})[0] == 404
    assert h.post("/api/cases/missing-case/resolve", {})[0] == 404


def test_raicentral_being_down_is_a_502_and_the_request_can_be_resent(
    h: Harness,
) -> None:
    h.rai.httpd.shutdown()
    h.rai.httpd.server_close()
    body = {
        "merchant_id": "alnoor-salla",
        "order_ref": "SA-1002",
        "amount": 10,
        "request_id": "down-1",
    }
    status, payload = h.post("/api/refunds", body)
    assert status == 502 and "RAICentral" in payload["error"]
    assert h.app.cases.get("down-1")["state"] == CaseState.NEW  # nothing was decided
    assert h.app.ledger.refunds("SA-1002") == []


# ----------------------------------------------------------------- service
def test_intake_log_is_independent_so_coverage_gaps_show_up(h: Harness) -> None:
    h.app.service.request_refund(
        merchant_id="alnoor-salla", order_ref="SA-1002", amount=10, request_id="cov-1"
    )
    # A request that reached the provider's intake but never went through governance.
    h.app.ledger.record_intake("cov-bypass", "alnoor-salla", "SA-1002", 5000, "SAR")
    intake = h.app.service.snapshot()["intake"]
    assert intake["requests"] == 2 and intake["governed"] == 1
    assert intake["ungoverned"] == ["cov-bypass"]


def test_resolve_review_only_applies_to_cases_needing_review(h: Harness) -> None:
    h.app.service.request_refund(
        merchant_id="alnoor-salla", order_ref="SA-1002", amount=10, request_id="res-1"
    )
    with pytest.raises(RequestError) as exc:
        h.app.service.resolve_review("res-1")
    assert exc.value.status == 409


def test_resolve_review_says_failed_when_the_provider_never_saw_the_request(
    h: Harness,
) -> None:
    h.app.cases.create("ghost-1", "request_refund", {"merchant_id": "alnoor-salla"})
    h.app.cases.transition("ghost-1", CaseState.NEEDS_REVIEW)
    closed = h.app.service.resolve_review("ghost-1")
    assert closed["state"] == CaseState.FAILED and "nothing moved" in closed["detail"]


def test_a_provider_decline_shows_on_the_case_and_frees_the_balance(h: Harness) -> None:
    h.app.faults.update({"decline_at_provider": ["dec-1"]})
    case = h.app.service.request_refund(
        merchant_id="alnoor-salla", order_ref="SA-1002", amount=100, request_id="dec-1"
    )
    assert case["state"] == CaseState.COMPLETED  # governed and executed
    deadline = time.time() + 5
    while time.time() < deadline:
        view = next(
            c for c in h.app.service.snapshot()["cases"] if c["case_id"] == "dec-1"
        )
        if view["provider_state"] == "PROVIDER_FAILED":
            break
        time.sleep(0.05)
    assert view["provider_state"] == "PROVIDER_FAILED"
    order = next(
        o for o in h.app.service.snapshot()["orders"] if o["order_ref"] == "SA-1002"
    )
    assert order["remaining"] == "SAR 800.00"


# --------------------------------------------------------------- startup
def test_seeding_is_idempotent_across_restarts(tmp_path: Path) -> None:
    first = Harness(state_dir=tmp_path)
    before = [
        (o["order_ref"], o["remaining_minor"], len(o["refunds"]))
        for o in first.app.service.snapshot()["orders"]
    ]
    first.close()
    second = Harness(state_dir=tmp_path)
    try:
        after = [
            (o["order_ref"], o["remaining_minor"], len(o["refunds"]))
            for o in second.app.service.snapshot()["orders"]
        ]
        assert before == after
        hero = next(x for x in after if x[0] == "SA-1001")
        assert hero[1] == 90_000 and hero[2] == 1  # SAR 900 left, one prior refund
    finally:
        second.close()


def test_a_connection_without_a_webhook_secret_cannot_start() -> None:
    conn = RaiConnection(
        base_url="http://127.0.0.1:1", agent_key="k", integration_id="i", tools=TOOL_IDS
    )
    with pytest.raises(SystemExit, match="webhook_secret"):
        build_app(conn, tool_port=0, webhook_port=0, web_port=0)


# ------------------------------------------------------------- trajectories
def run_everything(h: Harness) -> None:
    h.supervise()
    rc = driver.run_cases(
        driver.ConsoleClient(h.base),
        with_rejection=True,
        approval_timeout=30,
        poll=0.05,
        say=lambda _: None,
    )
    assert rc == 0


def get_json(h: Harness, path: str) -> Any:
    with urlopen(h.base + path, timeout=10) as resp:  # noqa: S310
        return json.loads(resp.read())


def test_all_five_control_moments_point_at_real_cases(h: Harness) -> None:
    run_everything(h)
    moments = get_json(h, "/api/control-moments")
    assert [m["key"] for m in moments] == [
        "approval_hold",
        "duplicate",
        "wrong_store",
        "payout_denied",
        "unknown_result",
    ]
    missing = [m["key"] for m in moments if not m["case_id"]]
    assert not missing, missing
    # Live finding: the uncertain-result case also resends its id. Each moment
    # must show its own request, not borrow another's.
    ids = [m["case_id"] for m in moments]
    assert len(set(ids)) == len(ids), moments


def test_the_approval_hold_trajectory_tells_the_story_in_order(h: Harness) -> None:
    run_everything(h)
    moments = {m["key"]: m["case_id"] for m in get_json(h, "/api/control-moments")}
    t = get_json(h, f"/api/trajectory/{moments['approval_hold']}")
    titles = [s["title"] for s in t["steps"]]
    wanted = [
        "Request received by the agent app",
        "RAICentral held the action for approval",
        "Approved in RAICentral (webhook received)",
        "App replayed the exact action",
        "Provider accepted the refund (pending)",
        "Provider confirmed the refund",
    ]
    positions = [titles.index(w) for w in wanted]
    assert positions == sorted(positions), titles
    times = [s["at"] for s in t["steps"]]
    assert times == sorted(times)
    ev = t["evidence"]
    assert ev["first_decision"] == "REQUIRE_APPROVAL"
    assert ev["approval_url"].startswith(
        "https://console.example.com/governance/approvals/"
    )
    assert {s["actor"] for s in t["steps"]} >= {
        "App",
        "RAICentral",
        "Approver",
        "Provider",
    }


def test_denials_and_the_duplicate_show_what_stopped_them(h: Harness) -> None:
    run_everything(h)
    moments = {m["key"]: m["case_id"] for m in get_json(h, "/api/control-moments")}
    payout = get_json(h, f"/api/trajectory/{moments['payout_denied']}")
    assert payout["case"]["state"] == "DENIED"
    assert "RAICentral denied the action" in [s["title"] for s in payout["steps"]]
    assert not any("Provider accepted" in s["title"] for s in payout["steps"])
    dup = get_json(h, f"/api/trajectory/{moments['duplicate']}")
    assert "Same request id sent again: ignored" in [s["title"] for s in dup["steps"]]


def test_trajectory_for_an_unknown_request_is_404_and_page_is_served(
    h: Harness,
) -> None:
    with pytest.raises(HTTPError) as err:
        get_json(h, "/api/trajectory/nope")
    assert err.value.code == 404
    with urlopen(h.base + "/trajectory", timeout=10) as resp:  # noqa: S310
        assert resp.status == 200 and b"Control moments" in resp.read()


def test_moments_are_empty_before_anything_runs(h: Harness) -> None:
    assert all(m["case_id"] is None for m in get_json(h, "/api/control-moments"))
