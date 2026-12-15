"""KPI read model, reconciliation, synthetic history and the dashboard routes.

The KPI expectations are computed by hand from a small scenario, not from the
code under test.
"""

from __future__ import annotations

import json
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "examples"))

from payments_demo.core import (  # noqa: E402
    CaseState,
    CaseStore,
    Database,
    FaultPlan,
    FeedSimulator,
    Ledger,
    RaiConnection,
    Reconciler,
    compute_kpis,
)
from payments_demo.core.history import backfill, clear_history  # noqa: E402
from payments_demo.core.kpis import Targets, percentile  # noqa: E402
from payments_demo.core.ledger import SOURCE_LIVE  # noqa: E402
from payments_demo.core.store import iso  # noqa: E402
from payments_demo.payment_provider_console.app import build_app  # noqa: E402

T0 = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)


class Clock:
    def __init__(self, now: datetime = T0) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def at(minutes: float) -> datetime:
    """A moment ``minutes`` before T0."""
    return T0 - timedelta(minutes=minutes)


@pytest.fixture
def world() -> tuple[Ledger, CaseStore, Clock]:
    clock = Clock()
    return Ledger(clock=clock), CaseStore(clock=clock), clock


def add_order(ledger: Ledger, ref: str, merchant: str, channel: str) -> None:
    ledger.seed_order(ref, merchant, channel, 300_000, "SAR", source=SOURCE_LIVE)


def add_intake(
    ledger: Ledger, request_id: str, order: str, sar: float, when: datetime
) -> None:
    ledger.db.execute(
        "INSERT INTO intake (request_id, merchant_id, order_ref, amount_minor, "
        "currency, kind, received_at) VALUES (?,?,?,?,?,?,?)",
        (request_id, "alnoor-salla", order, int(sar * 100), "SAR", "refund", iso(when)),
    )


def add_refund(
    ledger: Ledger,
    request_id: str,
    order: str,
    sar: float,
    submitted: datetime,
    state: str,
    confirmed: datetime | None = None,
) -> None:
    ledger.db.execute(
        "INSERT INTO refunds (refund_id, request_id, order_ref, merchant_id, "
        "amount_minor, currency, state, submitted_at, due_at, confirmed_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            f"rf_{request_id}",
            request_id,
            order,
            "alnoor-salla",
            int(sar * 100),
            "SAR",
            state,
            iso(submitted),
            iso(submitted),
            iso(confirmed) if confirmed else None,
        ),
    )


def make_case(
    cases: CaseStore, clock: Clock, case_id: str, created: datetime, sar: float
) -> None:
    clock.now = created
    cases.create(
        case_id,
        "request_refund",
        {
            "merchant_id": "alnoor-salla",
            "order_ref": f"O-{case_id}",
            "amount": sar,
            "currency": "SAR",
        },
    )


def scenario(ledger: Ledger, cases: CaseStore, clock: Clock) -> None:
    """Six requests; see ``test_cards_match_hand_computed_values``."""
    for rid in "ABCDEF":
        add_order(ledger, f"O-{rid}", "alnoor-salla", "salla")
    # A: allowed, confirmed 20 minutes after the request.
    make_case(cases, clock, "A", at(120), 200)
    cases.transition("A", CaseState.COMPLETED, rai_effect="ALLOW", receipt_id="r-A")
    add_intake(ledger, "A", "O-A", 200, at(120))
    add_refund(ledger, "A", "O-A", 200, at(120), "PROVIDER_CONFIRMED", at(100))
    # B: held at -180, approved after 10 minutes, then replayed; confirmed at -90.
    make_case(cases, clock, "B", at(180), 750)
    cases.transition(
        "B",
        CaseState.AWAITING_APPROVAL,
        rai_effect="REQUIRE_APPROVAL",
        approval_request_id="apr-B",
        held_at=iso(at(180)),
    )
    cases.transition("B", CaseState.APPROVED, approved_at=iso(at(170)))
    cases.claim_for_replay("B")
    clock.now = at(169)
    cases.transition("B", CaseState.COMPLETED, rai_effect="ALLOW", receipt_id="r-B")
    add_intake(ledger, "B", "O-B", 750, at(180))
    add_refund(ledger, "B", "O-B", 750, at(169), "PROVIDER_CONFIRMED", at(90))
    # C: denied.
    make_case(cases, clock, "C", at(60), 900)
    cases.transition(
        "C", CaseState.DENIED, rai_effect="DENY", reason_code="MERCHANT_SCOPE"
    )
    add_intake(ledger, "C", "O-C", 900, at(60))
    # D: held 40 minutes ago, still waiting (SLA 15 min).
    make_case(cases, clock, "D", at(40), 600)
    cases.transition(
        "D",
        CaseState.AWAITING_APPROVAL,
        rai_effect="REQUIRE_APPROVAL",
        approval_request_id="apr-D",
        held_at=iso(at(40)),
    )
    add_intake(ledger, "D", "O-D", 600, at(40))
    # E: asked at the provider but never reached RAICentral (a coverage gap).
    add_intake(ledger, "E", "O-E", 100, at(30))
    # F: allowed; the provider has not confirmed yet.
    make_case(cases, clock, "F", at(20), 300)
    cases.transition("F", CaseState.COMPLETED, rai_effect="ALLOW", receipt_id="r-F")
    add_intake(ledger, "F", "O-F", 300, at(20))
    add_refund(ledger, "F", "O-F", 300, at(20), "PROVIDER_PENDING")
    # Reconciliation: A agrees; B differs in amount.
    ledger.db.execute(
        "INSERT INTO reconciliation VALUES ('A','RECONCILED',NULL,20000,'SAR',?,?)",
        (iso(at(90)), iso(at(90))),
    )
    ledger.db.execute(
        "INSERT INTO reconciliation VALUES ('B','EXCEPTION','AMOUNT_MISMATCH',75000,'SAR',?,NULL)",
        (iso(at(30)),),
    )
    clock.now = T0


def kpis(world: tuple[Ledger, CaseStore, Clock], **kw: Any) -> dict[str, Any]:
    ledger, cases, _ = world
    return compute_kpis(ledger, cases.db, as_of=T0, **kw)


def test_percentile_interpolates() -> None:
    assert percentile([], 50) is None
    assert percentile([5.0], 90) == 5.0
    assert percentile([10.0, 20.0], 50) == 15.0
    assert percentile([0.0, 10.0, 20.0, 30.0, 40.0], 90) == pytest.approx(36.0)


def test_first_effect_survives_the_approved_replay(world) -> None:  # type: ignore[no-untyped-def]
    ledger, cases, clock = world
    scenario(ledger, cases, clock)
    b = cases.get("B")
    assert b is not None
    assert b["rai_effect"] == "ALLOW"  # the replay was allowed
    assert b["first_effect"] == "REQUIRE_APPROVAL"  # but it was held first


def test_cards_match_hand_computed_values(world) -> None:  # type: ignore[no-untyped-def]
    scenario(*world)
    k = kpis(world, window_days=1)
    sla = k["cards"]["refund_sla"]
    # Confirmed: A took 20 min (within 60), B took 90 min from request at -180...
    # B's case was created at -180 and confirmed at -90: 90 minutes, over target.
    assert (
        sla["confirmed"],
        sla["within_target"],
        sla["pending"],
        sla["submitted"],
    ) == (2, 1, 1, 3)
    assert sla["rate_of_confirmed"] == pytest.approx(1 / 2)
    assert sla["rate_of_submitted"] == pytest.approx(1 / 3)
    assert sla["median_seconds"] == pytest.approx(55 * 60)  # between 20 and 90 min

    appr = k["cards"]["approvals"]
    assert (appr["held"], appr["awaiting"], appr["overdue"], appr["decided"]) == (
        2,
        1,
        1,
        1,
    )
    assert appr["median_seconds"] == 600 and appr["rate_within_sla"] == 1.0

    cov = k["cards"]["governed_coverage"]
    assert (cov["requests"], cov["governed"]) == (6, 5)
    assert [g["request_id"] for g in cov["gaps"]] == ["E"]

    rec = k["cards"]["reconciliation"]
    assert (
        rec["reconciled"],
        rec["open"],
        rec["open_mismatches"],
        rec["open_timing"],
    ) == (1, 1, 1, 0)
    assert rec["open_amount"] == 750.0

    assert k["decisions"]["totals"] == {"ALLOW": 2, "REQUIRE_APPROVAL": 2, "DENY": 1}
    assert k["risk"]["denied"] == 1 and k["risk"]["denied_amount"] == 900.0
    assert k["risk"]["held_amount"] == 600.0
    # Both refunds at or above SAR 500 that reached the provider were held first.
    assert k["risk"]["approval_adherence"]["rate"] == 1.0

    types = {q["type"] for q in k["queue"]}
    assert {"Approval overdue", "Reconciliation mismatch"} <= types


def test_funnel_never_grows_and_matches_the_scenario(world) -> None:  # type: ignore[no-untyped-def]
    scenario(*world)
    stages = kpis(world)["funnel"]["stages"]
    counts = [s["n"] for s in stages]
    assert counts == [6, 5, 3, 2, 1]
    assert counts == sorted(counts, reverse=True)


def test_evidence_flags_a_decision_missing_its_receipt(world) -> None:  # type: ignore[no-untyped-def]
    ledger, cases, clock = world
    scenario(ledger, cases, clock)
    assert kpis(world)["cards"]["evidence"]["rate"] == 1.0
    cases.db.execute("UPDATE cases SET receipt_id = NULL WHERE case_id = 'F'")
    ev = kpis(world)["cards"]["evidence"]
    assert ev["missing"] == {"receipt_id": 1}
    assert ev["complete"] == ev["checked"] - 1


def test_window_and_targets_change_the_answer(world) -> None:  # type: ignore[no-untyped-def]
    scenario(*world)
    assert kpis(world, window_days=1)["cards"]["governed_coverage"]["requests"] == 6
    # Everything above happened within the last 3 hours, so a 1-minute window is empty.
    ledger, cases, _ = world
    empty = compute_kpis(ledger, cases.db, as_of=T0 - timedelta(days=5), window_days=1)
    assert empty["cards"]["governed_coverage"]["rate"] is None
    loose = kpis(world, targets=Targets(refund_confirm_minutes=120))
    assert loose["cards"]["refund_sla"]["rate_of_confirmed"] == 1.0


def test_synthetic_rows_are_excluded_on_request(world) -> None:  # type: ignore[no-untyped-def]
    ledger, cases, clock = world
    scenario(ledger, cases, clock)
    backfill(ledger, cases.db, as_of=T0, days=3, per_day=6)
    with_syn = kpis(world, include_synthetic=True)
    without = kpis(world, include_synthetic=False)
    assert with_syn["meta"]["synthetic_rows"] > 0
    assert without["meta"]["synthetic_rows"] == 0
    assert without["cards"]["governed_coverage"]["requests"] == 6


def test_seed_rows_never_count(world) -> None:  # type: ignore[no-untyped-def]
    ledger, cases, _ = world
    ledger.seed_order("S-1", "alnoor-salla", "salla", 100_000, "SAR")
    ledger.seed_confirmed_refund("S-1", 30_000)
    k = compute_kpis(ledger, cases.db, as_of=T0)
    assert k["cards"]["refund_sla"]["submitted"] == 0


# --------------------------------------------------------------- reconciliation
def reconcile_world() -> tuple[Ledger, FaultPlan, FeedSimulator, Reconciler, Clock]:
    clock = Clock()
    ledger = Ledger(clock=clock)
    faults = FaultPlan()
    add_order(ledger, "O-1", "alnoor-salla", "salla")
    add_refund(ledger, "rq1", "O-1", 100, T0, "PROVIDER_CONFIRMED", T0)
    return (
        ledger,
        faults,
        FeedSimulator(ledger, faults, delay_seconds=2),
        Reconciler(ledger, grace_seconds=10),
        clock,
    )


def run(feed: FeedSimulator, rec: Reconciler, clock: Clock, seconds: float) -> None:
    clock.now = T0 + timedelta(seconds=seconds)
    feed.tick()
    rec.tick()


def state_of(ledger: Ledger) -> tuple[str, str | None]:
    row = ledger.db.one(
        "SELECT state, cause FROM reconciliation WHERE request_id='rq1'"
    )
    assert row is not None
    return row["state"], row["cause"]


def test_clean_refund_reconciles_once_feed_and_platform_report() -> None:
    ledger, _, feed, rec, clock = reconcile_world()
    run(feed, rec, clock, 1)  # inside the feed delay: nothing yet
    assert ledger.db.one("SELECT * FROM reconciliation") is None
    run(feed, rec, clock, 3)
    assert state_of(ledger) == ("RECONCILED", None)


@pytest.mark.parametrize(
    ("fault", "cause"),
    [
        ("feed_missing", "MISSING_PROVIDER_RECORD"),
        ("feed_amount_mismatch", "AMOUNT_MISMATCH"),
        ("platform_delayed", "DELAYED_PLATFORM_UPDATE"),
    ],
)
def test_faults_become_exceptions_only_after_the_grace_period(
    fault: str, cause: str
) -> None:
    ledger, faults, feed, rec, clock = reconcile_world()
    faults.update({fault: ["rq1"]})
    run(feed, rec, clock, 5)
    assert ledger.db.one("SELECT * FROM reconciliation") is None  # still in grace
    run(feed, rec, clock, 12)
    assert state_of(ledger) == ("EXCEPTION", cause)


def test_an_exception_clears_when_the_cause_is_fixed() -> None:
    ledger, faults, feed, rec, clock = reconcile_world()
    faults.update({"platform_delayed": ["rq1"]})
    run(feed, rec, clock, 12)
    assert state_of(ledger)[0] == "EXCEPTION"
    faults.update({"platform_delayed": []})
    run(feed, rec, clock, 14)
    # The row keeps its cause as an audit trail but is no longer open.
    assert state_of(ledger) == ("RECONCILED", "DELAYED_PLATFORM_UPDATE")
    row = ledger.db.one("SELECT resolved_at FROM reconciliation WHERE request_id='rq1'")
    assert row is not None and row["resolved_at"] is not None
    k = compute_kpis(
        ledger, CaseStore(clock=clock).db, as_of=T0 + timedelta(seconds=20)
    )
    assert k["cards"]["reconciliation"]["open"] == 0


def test_seed_refunds_are_not_reconciled() -> None:
    clock = Clock()
    ledger = Ledger(clock=clock)
    ledger.seed_order("S-1", "alnoor-salla", "salla", 100_000, "SAR")
    ledger.seed_confirmed_refund("S-1", 30_000)
    clock.now = T0 + timedelta(hours=1)
    FeedSimulator(ledger).tick()
    Reconciler(ledger, grace_seconds=1).tick()
    assert ledger.db.all("SELECT * FROM reconciliation") == []


# --------------------------------------------------------------------- history
def test_history_is_deterministic_idempotent_and_labelled() -> None:
    def build() -> tuple[Ledger, CaseStore]:
        clock = Clock()
        ledger, cases = Ledger(clock=clock), CaseStore(clock=clock)
        assert backfill(ledger, cases.db, as_of=T0, days=7) > 0
        return ledger, cases

    (la, ca), (lb, _) = build(), build()
    assert la.db.all(
        "SELECT request_id, amount_minor FROM intake ORDER BY request_id"
    ) == lb.db.all("SELECT request_id, amount_minor FROM intake ORDER BY request_id")
    assert backfill(la, ca.db, as_of=T0, days=7) == 0  # already there
    for table in ("orders", "intake", "refunds"):
        assert (
            la.db.one(f"SELECT COUNT(*) AS n FROM {table} WHERE source != 'synthetic'")[
                "n"
            ]
            == 0
        )  # type: ignore[index]
    assert (
        ca.db.one("SELECT COUNT(*) AS n FROM cases WHERE source != 'synthetic'")["n"]
        == 0
    )  # type: ignore[index]


def test_history_is_internally_consistent() -> None:
    clock = Clock()
    ledger, cases = Ledger(clock=clock), CaseStore(clock=clock)
    backfill(ledger, cases.db, as_of=T0, days=14)
    k = compute_kpis(ledger, cases.db, as_of=T0, window_days=14)
    counts = [s["n"] for s in k["funnel"]["stages"]]
    assert counts == sorted(counts, reverse=True) and counts[0] > 50
    assert k["cards"]["governed_coverage"]["rate"] == 1.0
    assert (
        sum(k["decisions"]["totals"].values())
        == k["cards"]["governed_coverage"]["governed"]
    )
    daily = sum(
        sum(day.values())
        for ch in k["decisions"]["by_channel"].values()
        for day in ch.values()
    )
    assert daily == sum(k["decisions"]["totals"].values())
    assert (
        k["cards"]["reconciliation"]["open"]
        + k["cards"]["reconciliation"]["reconciled"]
        > 0
    )
    # Everything is held or decided within the window, never in the future.
    assert all(r["age_seconds"] >= 0 for r in k["exceptions"])


def test_clear_history_removes_only_synthetic_rows() -> None:
    clock = Clock()
    ledger, cases = Ledger(clock=clock), CaseStore(clock=clock)
    scenario(ledger, cases, clock)
    backfill(ledger, cases.db, as_of=T0, days=3)
    clear_history(ledger, cases.db)
    assert (
        cases.db.one("SELECT COUNT(*) AS n FROM cases WHERE source='synthetic'")["n"]
        == 0
    )  # type: ignore[index]
    assert cases.db.one("SELECT COUNT(*) AS n FROM cases")["n"] == 5  # type: ignore[index]
    assert len(ledger.db.all("SELECT 1 FROM refunds")) == 3


def test_old_state_files_are_migrated(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    old = Database(path)
    old.script(
        "CREATE TABLE orders (order_ref TEXT PRIMARY KEY, merchant_id TEXT NOT NULL,"
        " channel TEXT NOT NULL, captured_minor INTEGER NOT NULL, currency TEXT NOT NULL,"
        " captured_at TEXT NOT NULL);"
        "INSERT INTO orders VALUES ('X-1','m','salla',100,'SAR','2026-01-01T00:00:00+00:00');"
    )
    old.close()
    ledger = Ledger(Database(path))
    row = ledger.db.one("SELECT source FROM orders WHERE order_ref='X-1'")
    assert row == {"source": "live"}


# ------------------------------------------------------------------------- web
@pytest.fixture
def served():  # type: ignore[no-untyped-def]
    connection = RaiConnection(
        base_url="http://127.0.0.1:9",
        agent_key="k",
        integration_id=str(uuid.uuid4()),
        tools={},
        webhook_secret="s",
        console_url="https://console.example.com",
    )
    app = build_app(connection, tool_port=0, webhook_port=0, web_port=0, history_days=7)
    app.web.start_background()
    yield f"http://127.0.0.1:{app.web.port}", app
    app.web.shutdown()


def get(url: str) -> tuple[int, str, str]:
    with urlopen(url, timeout=10) as resp:  # noqa: S310
        return resp.status, resp.headers["Content-Type"], resp.read().decode()


def test_dashboard_and_kpi_routes(served) -> None:  # type: ignore[no-untyped-def]
    base, _ = served
    status, ctype, body = get(base + "/dashboard")
    assert status == 200 and ctype.startswith("text/html")
    assert "Include synthetic history" in body and "textContent" in body
    status, ctype, body = get(base + "/api/kpis?window=7")
    k = json.loads(body)
    assert status == 200 and k["meta"]["window_days"] == 7
    assert k["meta"]["include_synthetic"] is True and k["meta"]["synthetic_rows"] > 0
    live_only = json.loads(get(base + "/api/kpis?window=7&synthetic=0")[2])
    assert live_only["meta"]["synthetic_rows"] == 0


def test_kpi_query_is_clamped_and_tolerates_garbage(served) -> None:  # type: ignore[no-untyped-def]
    base, _ = served
    k = json.loads(
        get(base + "/api/kpis?window=99999&refund_target=abc&hourly_cost=-5")[2]
    )
    assert k["meta"]["window_days"] == 365
    assert k["meta"]["targets"]["refund_confirm_minutes"] == 60.0
    assert k["business_value"]["assumptions"]["loaded_cost_per_hour_sar"] == 0


def test_console_page_hides_synthetic_orders_and_cases(served) -> None:  # type: ignore[no-untyped-def]
    base, _ = served
    state = json.loads(get(base + "/api/state")[2])
    assert {o["order_ref"] for o in state["orders"]} == {
        "SA-1001",
        "SA-1002",
        "SA-1003",
        "SH-2001",
        "SH-2002",
        "OT-9001",
    }
    assert state["cases"] == []
    assert state["intake"]["requests"] == 0


def test_unknown_route_is_404(served) -> None:  # type: ignore[no-untyped-def]
    base, _ = served
    with pytest.raises(HTTPError) as err:
        get(base + "/api/nope")
    assert err.value.code == 404
