"""Deterministic synthetic history so the dashboard has something to show.

Every row is written with ``source = 'synthetic'`` and the dashboard labels it.
Same ``seed`` and ``as_of`` always produce the same rows. This does not touch
RAICentral: it is a stand-in for weeks of past traffic, not a claim about it.
"""

from __future__ import annotations

import json
import random
from datetime import datetime, timedelta

from .cases import CaseState
from .ledger import (
    PROVIDER_CONFIRMED,
    PROVIDER_FAILED,
    PROVIDER_PENDING,
    SOURCE_SYNTHETIC,
    Ledger,
)
from .reconcile import (
    AMOUNT_MISMATCH,
    DELAYED_PLATFORM_UPDATE,
    EXCEPTION,
    MISSING_PROVIDER_RECORD,
    RECONCILED,
)
from .store import Database, iso

MERCHANTS = {"salla": "alnoor-salla", "shopify": "alnoor-shopify"}
_PREFIX = {"salla": "SA", "shopify": "SH"}
# Median approval wait in minutes per channel: Shopify merchants' approvers are slower.
_APPROVAL_MEDIAN_MIN = {"salla": 6.0, "shopify": 11.0}
_DENY_REASONS = (
    ("MERCHANT_SCOPE", 0.45),
    ("CURRENCY_NOT_ALLOWED", 0.2),
    ("PAYOUT_CHANGE_BLOCKED", 0.35),
)


def has_history(ledger: Ledger) -> bool:
    row = ledger.db.one(
        "SELECT COUNT(*) AS n FROM intake WHERE source = ?", (SOURCE_SYNTHETIC,)
    )
    return bool(row and row["n"])


def clear_history(ledger: Ledger, cases: Database) -> None:
    with ledger.db.transaction():
        ledger.db.execute(
            "DELETE FROM reconciliation WHERE request_id IN "
            "(SELECT request_id FROM refunds WHERE source = ?)",
            (SOURCE_SYNTHETIC,),
        )
        for table in ("refunds", "intake", "orders"):
            ledger.db.execute(
                f"DELETE FROM {table} WHERE source = ?", (SOURCE_SYNTHETIC,)
            )  # noqa: S608
    with cases.transaction():
        cases.execute("DELETE FROM cases WHERE source = ?", (SOURCE_SYNTHETIC,))


def backfill(
    ledger: Ledger,
    cases: Database,
    *,
    as_of: datetime,
    days: int = 14,
    per_day: int = 12,
    seed: int = 7,
) -> int:
    """Write ``days`` of history ending at ``as_of``. Returns requests created.

    Idempotent: does nothing when synthetic history already exists.
    """
    if has_history(ledger):
        return 0
    rng = random.Random(seed)
    count = 0
    with ledger.db.transaction(), cases.transaction():
        for back in range(days, 0, -1):
            day = as_of - timedelta(days=back)
            for _ in range(rng.randint(max(1, per_day - 4), per_day + 4)):
                count += 1
                _one(ledger, cases, rng, count, day, as_of)
    return count


def _one(
    ledger: Ledger,
    cases: Database,
    rng: random.Random,
    n: int,
    day: datetime,
    as_of: datetime,
) -> None:
    channel = rng.choices(("salla", "shopify"), weights=(0.6, 0.4))[0]
    created = day.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(
        seconds=rng.randint(7 * 3600, 21 * 3600)
    )
    request_id = f"syn-{n:05d}"
    order_ref = f"{_PREFIX[channel]}-S{n:05d}"
    merchant = MERCHANTS[channel]
    roll = rng.random()
    kind = "refund"
    if roll < 0.74:
        effect, amount = "ALLOW", float(rng.randrange(40, 500, 5))
    elif roll < 0.93:
        effect, amount = "REQUIRE_APPROVAL", float(rng.randrange(500, 1500, 25))
    else:
        effect, amount = "DENY", float(rng.randrange(100, 1400, 25))
    reason = None
    if effect == "DENY":
        reason = rng.choices(
            [r for r, _ in _DENY_REASONS], weights=[w for _, w in _DENY_REASONS]
        )[0]
        if reason == "PAYOUT_CHANGE_BLOCKED":
            kind, amount = "payout_change", 0.0

    captured = int(max(amount, 100.0) * 100 * 2)
    params: dict[str, object] = {"merchant_id": merchant}
    if kind == "refund":
        params |= {"order_ref": order_ref, "amount": amount, "currency": "SAR"}
        if reason == "CURRENCY_NOT_ALLOWED":
            params["currency"] = "USD"
        if reason == "MERCHANT_SCOPE":
            params["merchant_id"] = "other-merchant"
    else:
        params["destination_ref"] = f"acct-{n:04d}"

    ledger.db.execute(
        "INSERT INTO orders (order_ref, merchant_id, channel, captured_minor, "
        "currency, captured_at, source) VALUES (?,?,?,?,?,?,?)",
        (order_ref, merchant, channel, captured, "SAR", iso(created), SOURCE_SYNTHETIC),
    )
    ledger.db.execute(
        "INSERT INTO intake (request_id, merchant_id, order_ref, amount_minor, "
        "currency, kind, received_at, source) VALUES (?,?,?,?,?,?,?,?)",
        (
            request_id,
            merchant,
            order_ref if kind == "refund" else "-",
            int(amount * 100),
            str(params.get("currency", "SAR")),
            kind,
            iso(created),
            SOURCE_SYNTHETIC,
        ),
    )

    held_at = approved_at = closed_at = None
    state = CaseState.COMPLETED
    approval_id = None
    if effect == "DENY":
        state, closed_at = CaseState.DENIED, created + timedelta(seconds=1)
    elif effect == "REQUIRE_APPROVAL":
        held_at = created + timedelta(seconds=1)
        approval_id = f"apr_syn_{n:05d}"
        wait = rng.lognormvariate(
            mu=_ln(_APPROVAL_MEDIAN_MIN[channel] * 60), sigma=0.75
        )
        decided = held_at + timedelta(seconds=wait)
        if decided > as_of - timedelta(minutes=5):
            state = CaseState.AWAITING_APPROVAL  # still open at the cut-off
        elif rng.random() < 0.1:
            state, approved_at = CaseState.REJECTED, None
            closed_at = decided
        else:
            approved_at = decided
            closed_at = decided + timedelta(seconds=2)
    else:
        closed_at = created + timedelta(seconds=1)

    cases.execute(
        "INSERT INTO cases (case_id, tool_key, parameters, state, "
        "approval_request_id, receipt_id, rai_effect, first_effect, reason_code, "
        "created_at, held_at, approved_at, closed_at, source) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            request_id,
            "request_refund" if kind == "refund" else "change_payout_destination",
            json.dumps(params, sort_keys=True),
            state,
            approval_id,
            f"rcpt_syn_{n:05d}" if state != CaseState.AWAITING_APPROVAL else None,
            "ALLOW" if state == CaseState.COMPLETED else effect,
            effect,
            reason,
            iso(created),
            iso(held_at) if held_at else None,
            iso(approved_at) if approved_at else None,
            iso(closed_at) if closed_at else None,
            SOURCE_SYNTHETIC,
        ),
    )
    if state == CaseState.COMPLETED and kind == "refund":
        _provider(
            ledger, rng, request_id, order_ref, merchant, amount, closed_at, as_of
        )


def _provider(
    ledger: Ledger,
    rng: random.Random,
    request_id: str,
    order_ref: str,
    merchant: str,
    amount: float,
    submitted: datetime | None,
    as_of: datetime,
) -> None:
    assert submitted is not None
    due = submitted + timedelta(minutes=5)
    # Mostly minutes, with a slow tail; a few stay pending or are declined.
    took = rng.lognormvariate(mu=_ln(12 * 60), sigma=0.9)
    roll = rng.random()
    finished = submitted + timedelta(seconds=took)
    state = PROVIDER_CONFIRMED
    confirmed_at: datetime | None = finished
    failed_at: datetime | None = None
    why: str | None = None
    if roll < 0.03:
        state, confirmed_at = PROVIDER_FAILED, None
        failed_at, why = finished, "PROVIDER_DECLINED"
    elif roll < 0.07 or finished > as_of:
        state, confirmed_at = PROVIDER_PENDING, None
    ledger.db.execute(
        "INSERT INTO refunds (refund_id, request_id, order_ref, merchant_id, "
        "amount_minor, currency, state, submitted_at, due_at, confirmed_at, "
        "failed_at, failure_reason, source) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            f"rf_{request_id}",
            request_id,
            order_ref,
            merchant,
            int(amount * 100),
            "SAR",
            state,
            iso(submitted),
            iso(due),
            iso(confirmed_at) if confirmed_at else None,
            iso(failed_at) if failed_at else None,
            why,
            SOURCE_SYNTHETIC,
        ),
    )
    if state != PROVIDER_CONFIRMED or confirmed_at is None:
        return
    outcome = rng.random()
    cause = None
    if outcome < 0.04:
        cause = DELAYED_PLATFORM_UPDATE
    elif outcome < 0.055:
        cause = AMOUNT_MISMATCH
    elif outcome < 0.065:
        cause = MISSING_PROVIDER_RECORD
    # Old timing exceptions have usually cleared; keep only recent ones open.
    recent = confirmed_at > as_of - timedelta(days=3)
    if cause == DELAYED_PLATFORM_UPDATE and not recent:
        cause = None
    detected = min(confirmed_at + timedelta(hours=1), as_of)
    ledger.db.execute(
        "INSERT INTO reconciliation (request_id, state, cause, amount_minor, "
        "currency, detected_at, resolved_at) VALUES (?,?,?,?,?,?,?)",
        (
            request_id,
            EXCEPTION if cause else RECONCILED,
            cause,
            int(amount * 100),
            "SAR",
            iso(detected),
            None if cause else iso(detected),
        ),
    )


def _ln(median_seconds: float) -> float:
    import math

    return math.log(median_seconds)
