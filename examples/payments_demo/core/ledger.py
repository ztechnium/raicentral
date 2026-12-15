"""Simulated payment-provider ledger. Synthetic data only.

This is the system of record for money in the demos, the way a PSP or BNPL
provider's own ledger would be. RAICentral governs the decision; this module
records what actually happened. It also holds an independent intake log, the
denominator for "governed coverage".
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from .faults import FaultPlan
from .store import Database, Row, iso, utcnow

PROVIDER_PENDING = "PROVIDER_PENDING"
PROVIDER_CONFIRMED = "PROVIDER_CONFIRMED"
PROVIDER_FAILED = "PROVIDER_FAILED"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    order_ref       TEXT PRIMARY KEY,
    merchant_id     TEXT NOT NULL,
    channel         TEXT NOT NULL,
    captured_minor  INTEGER NOT NULL CHECK (captured_minor > 0),
    currency        TEXT NOT NULL,
    captured_at     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS refunds (
    refund_id       TEXT PRIMARY KEY,
    request_id      TEXT NOT NULL UNIQUE,
    order_ref       TEXT NOT NULL REFERENCES orders(order_ref),
    merchant_id     TEXT NOT NULL,
    amount_minor    INTEGER NOT NULL CHECK (amount_minor > 0),
    currency        TEXT NOT NULL,
    state           TEXT NOT NULL,
    submitted_at    TEXT NOT NULL,
    due_at          TEXT NOT NULL,
    confirmed_at    TEXT,
    failed_at       TEXT,
    failure_reason  TEXT
);
CREATE INDEX IF NOT EXISTS refunds_order ON refunds(order_ref, state);
CREATE TABLE IF NOT EXISTS intake (
    request_id   TEXT PRIMARY KEY,
    merchant_id  TEXT NOT NULL,
    order_ref    TEXT NOT NULL,
    amount_minor INTEGER NOT NULL,
    currency     TEXT NOT NULL,
    kind         TEXT NOT NULL,
    received_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ledger_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    at          TEXT NOT NULL,
    refund_id   TEXT,
    request_id  TEXT,
    event       TEXT NOT NULL,
    detail      TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS settlement_feed (
    request_id   TEXT PRIMARY KEY,
    amount_minor INTEGER NOT NULL,
    currency     TEXT NOT NULL,
    reported_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS platform_updates (
    request_id   TEXT PRIMARY KEY,
    order_ref    TEXT NOT NULL,
    amount_minor INTEGER NOT NULL,
    updated_at   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reconciliation (
    request_id   TEXT PRIMARY KEY,
    state        TEXT NOT NULL,
    cause        TEXT,
    amount_minor INTEGER NOT NULL,
    currency     TEXT NOT NULL,
    detected_at  TEXT NOT NULL,
    resolved_at  TEXT
);
"""

SOURCE_LIVE = "live"
SOURCE_SEED = "seed"
SOURCE_SYNTHETIC = "synthetic"


class LedgerError(Exception):
    """A business-rule failure. ``code`` is stable and safe to show to a user."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class RefundOutcome:
    refund: Row
    duplicate: bool


Clock = Callable[[], datetime]


class Ledger:
    def __init__(self, db: Database | None = None, *, clock: Clock = utcnow) -> None:
        self.db = db or Database()
        self.clock = clock
        self.db.script(_SCHEMA)
        for table in ("orders", "refunds", "intake"):
            self.db.ensure_column(table, "source", "TEXT NOT NULL DEFAULT 'live'")

    # ------------------------------------------------------------------ seed
    def seed_order(
        self,
        order_ref: str,
        merchant_id: str,
        channel: str,
        captured_minor: int,
        currency: str,
        source: str = SOURCE_SEED,
    ) -> None:
        with self.db.transaction():
            self.db.execute(
                "INSERT OR IGNORE INTO orders (order_ref, merchant_id, channel, "
                "captured_minor, currency, captured_at, source) VALUES (?,?,?,?,?,?,?)",
                (
                    order_ref,
                    merchant_id,
                    channel,
                    captured_minor,
                    currency.upper(),
                    iso(self.clock()),
                    source,
                ),
            )

    def seed_confirmed_refund(
        self, order_ref: str, amount_minor: int, request_id: str | None = None
    ) -> None:
        """History that happened before the demo window (already confirmed)."""
        order = self._order(order_ref)
        now = iso(self.clock())
        request_id = request_id or f"seed-{uuid.uuid4().hex[:12]}"
        with self.db.transaction():
            self.db.execute(
                "INSERT OR IGNORE INTO refunds (refund_id, request_id, order_ref, "
                "merchant_id, amount_minor, currency, state, submitted_at, due_at, "
                "confirmed_at, source) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    f"rf_{uuid.uuid4().hex[:12]}",
                    request_id,
                    order_ref,
                    order["merchant_id"],
                    amount_minor,
                    order["currency"],
                    PROVIDER_CONFIRMED,
                    now,
                    now,
                    now,
                    SOURCE_SEED,
                ),
            )

    # ---------------------------------------------------------------- intake
    def record_intake(
        self,
        request_id: str,
        merchant_id: str,
        order_ref: str,
        amount_minor: int,
        currency: str,
        kind: str = "refund",
    ) -> bool:
        """Log a request the moment the merchant makes it, before any governance.

        Independent of RAICentral on purpose: it is the denominator for coverage.
        Returns False if the request was already logged.
        """
        with self.db.transaction():
            return (
                self.db.execute(
                    "INSERT OR IGNORE INTO intake (request_id, merchant_id, order_ref, "
                    "amount_minor, currency, kind, received_at) VALUES (?,?,?,?,?,?,?)",
                    (
                        request_id,
                        merchant_id,
                        order_ref,
                        amount_minor,
                        currency.upper(),
                        kind,
                        iso(self.clock()),
                    ),
                )
                == 1
            )

    # --------------------------------------------------------------- refunds
    def submit_refund(
        self,
        *,
        request_id: str,
        merchant_id: str,
        order_ref: str,
        amount_minor: int,
        currency: str,
        confirm_delay_seconds: float = 2.0,
    ) -> RefundOutcome:
        """Create a refund exactly once per ``request_id``.

        The balance check and the insert share one write transaction, so two
        parallel requests cannot both spend the same remaining balance.
        """
        currency = currency.upper()
        with self.db.transaction():
            existing = self.db.one(
                "SELECT * FROM refunds WHERE request_id = ?", (request_id,)
            )
            if existing is not None:
                same = (
                    existing["merchant_id"],
                    existing["order_ref"],
                    existing["amount_minor"],
                    existing["currency"],
                ) == (merchant_id, order_ref, amount_minor, currency)
                if not same:
                    raise LedgerError(
                        "IDEMPOTENCY_CONFLICT",
                        "request_id was already used for a different refund",
                    )
                self._event(existing, "duplicate_request_ignored")
                return RefundOutcome(refund=existing, duplicate=True)

            order = self.db.one(
                "SELECT * FROM orders WHERE order_ref = ?", (order_ref,)
            )
            if order is None:
                raise LedgerError("ORDER_NOT_FOUND", f"Unknown order {order_ref}")
            if order["merchant_id"] != merchant_id:
                raise LedgerError(
                    "MERCHANT_SCOPE_MISMATCH",
                    "Order does not belong to this merchant",
                )
            if order["currency"] != currency:
                raise LedgerError(
                    "CURRENCY_MISMATCH",
                    f"Order was captured in {order['currency']}",
                )
            remaining = self._remaining(order)
            if amount_minor > remaining:
                raise LedgerError(
                    "AMOUNT_EXCEEDS_BALANCE",
                    f"Requested {amount_minor} minor units but only {remaining} "
                    "remain refundable",
                )
            now = self.clock()
            refund = {
                "refund_id": f"rf_{uuid.uuid4().hex[:12]}",
                "request_id": request_id,
                "order_ref": order_ref,
                "merchant_id": merchant_id,
                "amount_minor": amount_minor,
                "currency": currency,
                "state": PROVIDER_PENDING,
                "submitted_at": iso(now),
                "due_at": iso(now + timedelta(seconds=confirm_delay_seconds)),
                "confirmed_at": None,
                "failed_at": None,
                "failure_reason": None,
            }
            self.db.execute(
                "INSERT INTO refunds (refund_id, request_id, order_ref, merchant_id, "
                "amount_minor, currency, state, submitted_at, due_at, confirmed_at, "
                "failed_at, failure_reason) VALUES (:refund_id, :request_id, "
                ":order_ref, :merchant_id, :amount_minor, :currency, :state, "
                ":submitted_at, :due_at, :confirmed_at, :failed_at, :failure_reason)",
                refund,  # type: ignore[arg-type]
            )
            self._event(refund, "refund_submitted")
            return RefundOutcome(refund=refund, duplicate=False)

    def refund_by_request(self, request_id: str) -> Row | None:
        return self.db.one("SELECT * FROM refunds WHERE request_id = ?", (request_id,))

    def order_summary(self, order_ref: str) -> Row:
        order = self._order(order_ref)
        sums = {
            row["state"]: row["total"]
            for row in self.db.all(
                "SELECT state, SUM(amount_minor) AS total FROM refunds "
                "WHERE order_ref = ? GROUP BY state",
                (order_ref,),
            )
        }
        confirmed = int(sums.get(PROVIDER_CONFIRMED, 0))
        pending = int(sums.get(PROVIDER_PENDING, 0))
        return {
            **order,
            "refunded_confirmed_minor": confirmed,
            "refund_pending_minor": pending,
            "remaining_refundable_minor": order["captured_minor"] - confirmed - pending,
        }

    def orders(self) -> list[Row]:
        return self.db.all("SELECT * FROM orders ORDER BY captured_at, order_ref")

    def refunds(self, order_ref: str | None = None) -> list[Row]:
        if order_ref:
            return self.db.all(
                "SELECT * FROM refunds WHERE order_ref = ? ORDER BY submitted_at, refund_id",
                (order_ref,),
            )
        return self.db.all("SELECT * FROM refunds ORDER BY submitted_at, refund_id")

    def intake_log(self) -> list[Row]:
        return self.db.all("SELECT * FROM intake ORDER BY received_at, request_id")

    def events(self, request_id: str | None = None) -> list[Row]:
        if request_id:
            return self.db.all(
                "SELECT * FROM ledger_events WHERE request_id = ? ORDER BY id",
                (request_id,),
            )
        return self.db.all("SELECT * FROM ledger_events ORDER BY id")

    # -------------------------------------------------------------- internal
    def _order(self, order_ref: str) -> Row:
        order = self.db.one("SELECT * FROM orders WHERE order_ref = ?", (order_ref,))
        if order is None:
            raise LedgerError("ORDER_NOT_FOUND", f"Unknown order {order_ref}")
        return order

    def _remaining(self, order: Row) -> int:
        spent = self.db.one(
            "SELECT COALESCE(SUM(amount_minor), 0) AS total FROM refunds "
            "WHERE order_ref = ? AND state IN (?, ?)",
            (order["order_ref"], PROVIDER_PENDING, PROVIDER_CONFIRMED),
        )
        return int(order["captured_minor"]) - int(spent["total"] if spent else 0)

    def _event(self, refund: Row, event: str, **detail: Any) -> None:
        self.db.execute(
            "INSERT INTO ledger_events (at, refund_id, request_id, event, detail) "
            "VALUES (?,?,?,?,?)",
            (
                iso(self.clock()),
                refund["refund_id"],
                refund["request_id"],
                event,
                json.dumps(detail, sort_keys=True),
            ),
        )


class ProviderSimulator:
    """Settles pending refunds once their delay has passed.

    Stands in for the provider's asynchronous confirmation. A refund is
    ``PROVIDER_PENDING`` until ``tick`` runs after ``due_at``; requests listed in
    the fault plan are declined instead of confirmed.
    """

    def __init__(self, ledger: Ledger, faults: FaultPlan | None = None) -> None:
        self.ledger = ledger
        self.faults = faults or FaultPlan()

    def tick(self) -> dict[str, int]:
        now = self.ledger.clock()
        confirmed = failed = 0
        db = self.ledger.db
        with db.transaction():
            due = db.all(
                "SELECT * FROM refunds WHERE state = ? AND due_at <= ?",
                (PROVIDER_PENDING, iso(now)),
            )
            for refund in due:
                if self.faults.provider_declines(refund["request_id"]):
                    db.execute(
                        "UPDATE refunds SET state = ?, failed_at = ?, "
                        "failure_reason = ? WHERE refund_id = ?",
                        (
                            PROVIDER_FAILED,
                            iso(now),
                            "PROVIDER_DECLINED",
                            refund["refund_id"],
                        ),
                    )
                    self.ledger._event(refund, "provider_declined")  # noqa: SLF001
                    failed += 1
                else:
                    db.execute(
                        "UPDATE refunds SET state = ?, confirmed_at = ? "
                        "WHERE refund_id = ?",
                        (PROVIDER_CONFIRMED, iso(now), refund["refund_id"]),
                    )
                    self.ledger._event(refund, "provider_confirmed")  # noqa: SLF001
                    confirmed += 1
        return {"confirmed": confirmed, "failed": failed}
