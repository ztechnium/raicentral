"""KPI read model for the payments dashboard.

Everything is computed from the two stores the demo already keeps: the case
store (what RAICentral decided, and when) and the provider ledger (what moved
and what the provider and storefront later reported). Nothing here calls
RAICentral, so the numbers can be audited from the tables.

Conventions, repeated in the API so the page can print them:
* Times are UTC. A "day" is a UTC calendar day.
* A window ends at ``as_of`` and starts ``window_days`` earlier.
* ``seed`` rows (balances that pre-date the demo) never count. ``synthetic``
  rows count only when ``include_synthetic`` is true and are labelled so.
* Money is SAR. Requests in another currency are counted but not summed.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from .cases import CaseState
from .ledger import (
    PROVIDER_CONFIRMED,
    PROVIDER_FAILED,
    PROVIDER_PENDING,
    SOURCE_LIVE,
    SOURCE_SYNTHETIC,
    Ledger,
)
from .reconcile import EXCEPTION, MISMATCH_CAUSES, RECONCILED
from .store import Database, Row, iso, parse_iso

ALLOW = "ALLOW"
REQUIRE_APPROVAL = "REQUIRE_APPROVAL"
DENY = "DENY"
EFFECTS = (ALLOW, REQUIRE_APPROVAL, DENY)

CHANNELS = ("salla", "shopify")


@dataclass(frozen=True)
class Targets:
    """Service levels the cards are measured against. Editable on the page."""

    refund_confirm_minutes: float = 60.0
    approval_minutes: float = 15.0
    approval_threshold_sar: float = 500.0


@dataclass(frozen=True)
class Assumptions:
    """Inputs for the illustrative business-value estimate. Not measured."""

    manual_check_minutes: float = 6.0
    loaded_cost_per_hour_sar: float = 120.0


@dataclass
class _Data:
    cases: list[Row] = field(default_factory=list)
    intake: list[Row] = field(default_factory=list)
    refunds: list[Row] = field(default_factory=list)
    recon: list[Row] = field(default_factory=list)
    duplicates: int = 0
    channel_of_order: dict[str, str] = field(default_factory=dict)
    channel_of_merchant: dict[str, str] = field(default_factory=dict)


def percentile(values: list[float], q: float) -> float | None:
    """Linear-interpolated percentile (q in 0..100); None for no data."""
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * q / 100
    low = int(pos)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (pos - low)


def _ratio(num: int, den: int) -> float | None:
    return None if den == 0 else num / den


def _sar(case: Row) -> float | None:
    params = case["parameters"]
    amount = params.get("amount")
    if params.get("currency", "SAR") != "SAR" or not isinstance(amount, int | float):
        return None
    return float(amount)


def compute_kpis(
    ledger: Ledger,
    case_db: Database,
    *,
    as_of: datetime,
    window_days: int = 30,
    include_synthetic: bool = True,
    targets: Targets | None = None,
    assumptions: Assumptions | None = None,
) -> dict[str, Any]:
    targets = targets or Targets()
    assumptions = assumptions or Assumptions()
    start = as_of - timedelta(days=window_days)
    data = _load(ledger, case_db, start, as_of, include_synthetic)

    refund_view = _refund_view(data, targets)
    approvals = _approvals(data, as_of, targets)
    recon = _reconciliation(data, as_of)
    coverage = _coverage(data)
    funnel = _funnel(data)
    decisions = _decisions(data, start, as_of)
    risk = _risk(data, as_of, targets)
    return {
        "meta": {
            "as_of": iso(as_of),
            "window_start": iso(start),
            "window_days": window_days,
            "timezone": "UTC",
            "include_synthetic": include_synthetic,
            "synthetic_rows": sum(
                1 for c in data.cases if c["source"] == SOURCE_SYNTHETIC
            ),
            "live_rows": sum(1 for c in data.cases if c["source"] == SOURCE_LIVE),
            "currency": "SAR",
            "targets": targets.__dict__,
        },
        "cards": {
            "refund_sla": refund_view["sla"],
            "governed_coverage": coverage,
            "approvals": approvals["card"],
            "reconciliation": recon["card"],
            "evidence": _evidence(data),
        },
        "decisions": decisions,
        "funnel": funnel,
        "confirmation_by_channel": refund_view["by_channel"],
        "approval_by_channel": approvals["by_channel"],
        "exceptions": recon["rows"],
        "queue": _queue(data, as_of, targets, recon["rows"]),
        "risk": risk,
        "business_value": _business_value(data, risk, recon, assumptions),
    }


# ----------------------------------------------------------------------- load
def _load(
    ledger: Ledger,
    case_db: Database,
    start: datetime,
    end: datetime,
    include_synthetic: bool,
) -> _Data:
    sources = [SOURCE_LIVE] + ([SOURCE_SYNTHETIC] if include_synthetic else [])
    marks = ",".join("?" for _ in sources)
    lo, hi = iso(start), iso(end)
    data = _Data()

    import json

    for row in case_db.all(
        f"SELECT * FROM cases WHERE source IN ({marks}) "  # noqa: S608
        "AND created_at >= ? AND created_at <= ? ORDER BY created_at",
        (*sources, lo, hi),
    ):
        row["parameters"] = json.loads(row["parameters"])
        data.cases.append(row)
    data.intake = ledger.db.all(
        f"SELECT * FROM intake WHERE source IN ({marks}) "  # noqa: S608
        "AND received_at >= ? AND received_at <= ?",
        (*sources, lo, hi),
    )
    data.refunds = ledger.db.all(
        f"SELECT * FROM refunds WHERE source IN ({marks}) "  # noqa: S608
        "AND submitted_at >= ? AND submitted_at <= ?",
        (*sources, lo, hi),
    )
    data.recon = ledger.db.all(
        "SELECT c.*, r.order_ref, r.merchant_id FROM reconciliation c "
        f"JOIN refunds r ON r.request_id = c.request_id WHERE r.source IN ({marks}) "  # noqa: S608
        "AND r.submitted_at >= ? AND r.submitted_at <= ?",
        (*sources, lo, hi),
    )
    data.duplicates = int(
        (
            ledger.db.one(
                "SELECT COUNT(*) AS n FROM ledger_events WHERE event = "
                "'duplicate_request_ignored' AND at >= ? AND at <= ?",
                (lo, hi),
            )
            or {"n": 0}
        )["n"]
    )
    for o in ledger.db.all("SELECT order_ref, merchant_id, channel FROM orders"):
        data.channel_of_order[o["order_ref"]] = o["channel"]
        data.channel_of_merchant[o["merchant_id"]] = o["channel"]
    return data


def _channel(data: _Data, *, order_ref: str | None, merchant_id: str | None) -> str:
    if order_ref and order_ref in data.channel_of_order:
        return data.channel_of_order[order_ref]
    if merchant_id and merchant_id in data.channel_of_merchant:
        return data.channel_of_merchant[merchant_id]
    return "other"


def _case_channel(data: _Data, case: Row) -> str:
    p = case["parameters"]
    return _channel(
        data, order_ref=p.get("order_ref"), merchant_id=p.get("merchant_id")
    )


# --------------------------------------------------------------------- refunds
def _refund_view(data: _Data, targets: Targets) -> dict[str, Any]:
    started = {c["case_id"]: parse_iso(c["created_at"]) for c in data.cases}
    target_s = targets.refund_confirm_minutes * 60
    confirmed = pending = failed = within = 0
    all_times: list[float] = []
    per_channel: dict[str, list[float]] = {}
    for r in data.refunds:
        if r["state"] == PROVIDER_PENDING:
            pending += 1
        elif r["state"] == PROVIDER_FAILED:
            failed += 1
        elif r["state"] == PROVIDER_CONFIRMED and r["confirmed_at"]:
            confirmed += 1
            begin = started.get(r["request_id"]) or parse_iso(r["submitted_at"])
            took = (parse_iso(r["confirmed_at"]) - begin).total_seconds()
            all_times.append(took)
            per_channel.setdefault(
                _channel(data, order_ref=r["order_ref"], merchant_id=r["merchant_id"]),
                [],
            ).append(took)
            within += took <= target_s
    submitted = confirmed + pending + failed
    sla = {
        "target_minutes": targets.refund_confirm_minutes,
        "within_target": within,
        "confirmed": confirmed,
        "submitted": submitted,
        "pending": pending,
        "failed": failed,
        "rate_of_confirmed": _ratio(within, confirmed),
        "rate_of_submitted": _ratio(within, submitted),
        "median_seconds": percentile(all_times, 50),
        "p90_seconds": percentile(all_times, 90),
    }
    by_channel = [
        {
            "channel": ch,
            "n": len(per_channel[ch]),
            "median_seconds": percentile(per_channel[ch], 50),
            "p90_seconds": percentile(per_channel[ch], 90),
            "target_seconds": target_s,
        }
        for ch in sorted(per_channel)
    ]
    return {"sla": sla, "by_channel": by_channel}


# ------------------------------------------------------------------- approvals
def _approvals(data: _Data, as_of: datetime, targets: Targets) -> dict[str, Any]:
    sla_s = targets.approval_minutes * 60
    held = [c for c in data.cases if c["first_effect"] == REQUIRE_APPROVAL]
    waits: list[float] = []
    per_channel: dict[str, list[float]] = {}
    awaiting = overdue = 0
    for c in held:
        if c["state"] == CaseState.AWAITING_APPROVAL:
            awaiting += 1
            overdue += (
                as_of - parse_iso(c["held_at"] or c["created_at"])
            ).total_seconds() > sla_s
        wait = (
            (parse_iso(c["approved_at"]) - parse_iso(c["held_at"])).total_seconds()
            if c["held_at"] and c["approved_at"]
            else None
        )
        if wait is not None:
            waits.append(wait)
            per_channel.setdefault(_case_channel(data, c), []).append(wait)
    in_sla = sum(1 for w in waits if w <= sla_s)
    return {
        "card": {
            "held": len(held),
            "awaiting": awaiting,
            "overdue": overdue,
            "decided": len(waits),
            "sla_minutes": targets.approval_minutes,
            "within_sla": in_sla,
            "rate_within_sla": _ratio(in_sla, len(waits)),
            "average_seconds": statistics.fmean(waits) if waits else None,
            "median_seconds": percentile(waits, 50),
            "p90_seconds": percentile(waits, 90),
        },
        "by_channel": [
            {
                "channel": ch,
                "n": len(w),
                "median_seconds": percentile(w, 50),
                "p90_seconds": percentile(w, 90),
                "target_seconds": sla_s,
            }
            for ch, w in sorted(per_channel.items())
        ],
    }


# -------------------------------------------------------------- reconciliation
def _reconciliation(data: _Data, as_of: datetime) -> dict[str, Any]:
    reconciled = sum(1 for r in data.recon if r["state"] == RECONCILED)
    open_rows = [r for r in data.recon if r["state"] == EXCEPTION]
    confirmed_ids = {
        r["request_id"] for r in data.refunds if r["state"] == PROVIDER_CONFIRMED
    }
    checked = {r["request_id"] for r in data.recon}
    by_cause: dict[str, dict[str, float]] = {}
    rows: list[dict[str, Any]] = []
    sar = 0.0
    for r in open_rows:
        amount = r["amount_minor"] / 100 if r["currency"] == "SAR" else 0.0
        sar += amount
        bucket = by_cause.setdefault(r["cause"], {"count": 0, "amount": 0.0})
        bucket["count"] += 1
        bucket["amount"] += amount
        rows.append(
            {
                "request_id": r["request_id"],
                "order_ref": r["order_ref"],
                "cause": r["cause"],
                "kind": "mismatch" if r["cause"] in MISMATCH_CAUSES else "timing",
                "amount": amount,
                "currency": r["currency"],
                "age_seconds": (as_of - parse_iso(r["detected_at"])).total_seconds(),
            }
        )
    rows.sort(key=lambda x: -x["age_seconds"])
    mismatches = sum(1 for r in rows if r["kind"] == "mismatch")
    return {
        "card": {
            "reconciled": reconciled,
            "open": len(open_rows),
            "open_mismatches": mismatches,
            "open_timing": len(open_rows) - mismatches,
            "open_amount": sar,
            "by_cause": by_cause,
            "in_grace": len(confirmed_ids - checked),
            "rate": _ratio(reconciled, reconciled + len(open_rows)),
        },
        "rows": rows,
    }


# -------------------------------------------------------------------- coverage
def _coverage(data: _Data) -> dict[str, Any]:
    governed_ids = {c["case_id"] for c in data.cases}
    gaps = [i for i in data.intake if i["request_id"] not in governed_ids]
    total = len(data.intake)
    return {
        "requests": total,
        "governed": total - len(gaps),
        "rate": _ratio(total - len(gaps), total),
        "gaps": [
            {
                "request_id": g["request_id"],
                "merchant_id": g["merchant_id"],
                "kind": g["kind"],
            }
            for g in gaps[:20]
        ],
    }


# -------------------------------------------------------------------- evidence
_REQUIRED: dict[str, tuple[str, ...]] = {
    CaseState.COMPLETED: ("first_effect", "receipt_id", "closed_at"),
    CaseState.DENIED: ("first_effect", "reason_code", "closed_at"),
    CaseState.REJECTED: ("first_effect", "approval_request_id", "closed_at"),
    CaseState.AWAITING_APPROVAL: ("first_effect", "approval_request_id", "held_at"),
}


def _evidence(data: _Data) -> dict[str, Any]:
    checked = complete = 0
    missing: dict[str, int] = {}
    for c in data.cases:
        fields = _REQUIRED.get(c["state"])
        if fields is None:
            continue
        needed = list(fields)
        if c["first_effect"] == REQUIRE_APPROVAL and c["state"] == CaseState.COMPLETED:
            needed += ["approval_request_id", "approved_at"]
        absent = [f for f in needed if not c.get(f)]
        checked += 1
        complete += not absent
        for f in absent:
            missing[f] = missing.get(f, 0) + 1
    return {
        "checked": checked,
        "complete": complete,
        "rate": _ratio(complete, checked),
        "missing": missing,
    }


# ------------------------------------------------------------------- decisions
def _decisions(data: _Data, start: datetime, end: datetime) -> dict[str, Any]:
    days: list[str] = []
    cursor = start.date()
    while cursor <= end.date():
        days.append(cursor.isoformat())
        cursor += timedelta(days=1)
    grid: dict[str, dict[str, dict[str, int]]] = {
        ch: {d: dict.fromkeys(EFFECTS, 0) for d in days} for ch in CHANNELS
    }
    totals = dict.fromkeys(EFFECTS, 0)
    undecided = 0
    for c in data.cases:
        effect = c["first_effect"]
        if effect not in EFFECTS:
            undecided += 1
            continue
        ch = _case_channel(data, c)
        day = parse_iso(c["created_at"]).date().isoformat()
        if ch in grid and day in grid[ch]:
            grid[ch][day][effect] += 1
        totals[effect] += 1
    return {
        "days": days,
        "channels": list(CHANNELS),
        "by_channel": grid,
        "totals": totals,
        "undecided": undecided,
    }


# ---------------------------------------------------------------------- funnel
def _funnel(data: _Data) -> dict[str, Any]:
    refund_requests = [i for i in data.intake if i["kind"] == "refund"]
    ids = {i["request_id"] for i in refund_requests}
    governed = {c["case_id"] for c in data.cases} & ids
    submitted = {r["request_id"] for r in data.refunds} & ids
    confirmed = {
        r["request_id"] for r in data.refunds if r["state"] == PROVIDER_CONFIRMED
    } & ids
    reconciled = {
        r["request_id"] for r in data.recon if r["state"] == RECONCILED
    } & confirmed
    case_state = {c["case_id"]: c["state"] for c in data.cases}
    stops = {
        "denied": sum(1 for i in ids if case_state.get(i) == CaseState.DENIED),
        "rejected": sum(1 for i in ids if case_state.get(i) == CaseState.REJECTED),
        "awaiting_approval": sum(
            1 for i in ids if case_state.get(i) == CaseState.AWAITING_APPROVAL
        ),
        "provider_pending": len(submitted - confirmed)
        - sum(
            1
            for r in data.refunds
            if r["state"] == PROVIDER_FAILED and r["request_id"] in ids
        ),
        "provider_failed": sum(
            1
            for r in data.refunds
            if r["state"] == PROVIDER_FAILED and r["request_id"] in ids
        ),
        "reconciliation_open": len(confirmed - reconciled),
    }
    return {
        "stages": [
            {"key": "requests", "label": "Requested", "n": len(ids)},
            {"key": "governed", "label": "Governed by RAICentral", "n": len(governed)},
            {"key": "submitted", "label": "Sent to provider", "n": len(submitted)},
            {"key": "confirmed", "label": "Provider confirmed", "n": len(confirmed)},
            {"key": "reconciled", "label": "Reconciled", "n": len(reconciled)},
        ],
        "stops": stops,
    }


# ------------------------------------------------------------------------ risk
def _risk(data: _Data, as_of: datetime, targets: Targets) -> dict[str, Any]:
    denied_amount = held_amount = 0.0
    denied = 0
    reasons: dict[str, int] = {}
    over = approved_over = 0
    refunds_by_id = {r["request_id"]: r for r in data.refunds}
    for c in data.cases:
        amount = _sar(c)
        if c["state"] == CaseState.DENIED:
            denied += 1
            reasons[c["reason_code"] or "UNSPECIFIED"] = (
                reasons.get(c["reason_code"] or "UNSPECIFIED", 0) + 1
            )
            denied_amount += amount or 0.0
        if c["state"] == CaseState.AWAITING_APPROVAL:
            held_amount += amount or 0.0
        # Approval adherence: every refund at or over the threshold that reached
        # the provider must have been held first.
        if (
            c["case_id"] in refunds_by_id
            and (amount or 0.0) >= targets.approval_threshold_sar
        ):
            over += 1
            approved_over += c["first_effect"] == REQUIRE_APPROVAL
    return {
        "denied": denied,
        "denied_amount": denied_amount,
        "denied_by_reason": dict(sorted(reasons.items(), key=lambda kv: -kv[1])),
        "held_amount": held_amount,
        "duplicates_absorbed": data.duplicates,
        "approval_adherence": {
            "threshold": targets.approval_threshold_sar,
            "over_threshold": over,
            "approved_first": approved_over,
            "rate": _ratio(approved_over, over),
        },
    }


# ----------------------------------------------------------------------- queue
def _queue(
    data: _Data, as_of: datetime, targets: Targets, recon_rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    sla_s = targets.approval_minutes * 60
    rows: list[dict[str, Any]] = []
    for c in data.cases:
        age = (as_of - parse_iso(c["held_at"] or c["created_at"])).total_seconds()
        if c["state"] == CaseState.AWAITING_APPROVAL and age > sla_s:
            rows.append(
                {
                    "type": "Approval overdue",
                    "id": c["case_id"],
                    "age_seconds": age,
                    "amount": _sar(c),
                    "approval_request_id": c["approval_request_id"],
                    "source": c["source"],
                }
            )
        elif c["state"] == CaseState.NEEDS_REVIEW:
            rows.append(
                {
                    "type": "Result uncertain: check provider",
                    "id": c["case_id"],
                    "age_seconds": age,
                    "amount": _sar(c),
                    "approval_request_id": c["approval_request_id"],
                    "source": c["source"],
                }
            )
    for r in recon_rows:
        rows.append(
            {
                "type": "Reconciliation mismatch"
                if r["kind"] == "mismatch"
                else "Reconciliation timing",
                "id": r["request_id"],
                "age_seconds": r["age_seconds"],
                "amount": r["amount"],
                "approval_request_id": None,
                "source": "live",
            }
        )
    rows.sort(key=lambda x: -x["age_seconds"])
    return rows[:25]


# -------------------------------------------------------------- business value
def _business_value(
    data: _Data, risk: dict[str, Any], recon: dict[str, Any], a: Assumptions
) -> dict[str, Any]:
    allow = sum(1 for c in data.cases if c["first_effect"] == ALLOW)
    deny = sum(1 for c in data.cases if c["first_effect"] == DENY)
    held = sum(1 for c in data.cases if c["first_effect"] == REQUIRE_APPROVAL)
    decided = allow + deny + held
    minutes = (allow + deny) * a.manual_check_minutes
    hours = minutes / 60
    return {
        "illustrative": True,
        "assumptions": a.__dict__,
        "decided": decided,
        "decided_without_a_person": allow + deny,
        "human_review_share": _ratio(held, decided),
        "hours_returned": hours,
        "value_sar": hours * a.loaded_cost_per_hour_sar,
        "blocked_amount": risk["denied_amount"],
        "mismatches_caught": recon["card"]["open_mismatches"],
        "notes": [
            "Estimate = requests decided by policy without a person x your minutes per "
            "manual check x your hourly cost. Change the inputs; nothing here is measured.",
            "Blocked amount is what was asked for in requests policy denied. "
            "It is exposure avoided, not savings.",
        ],
    }
