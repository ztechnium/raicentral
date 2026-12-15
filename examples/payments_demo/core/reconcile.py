"""Settlement feed, storefront updates and reconciliation. Synthetic data only.

After the provider confirms a refund, two other systems should agree with it:
the provider's settlement feed (what finance reconciles against) and the
storefront's order record (what the shopper sees). ``FeedSimulator`` writes
those records after a delay, optionally misbehaving per the fault plan.
``Reconciler`` compares the three and records one row per refund: ``RECONCILED``
or an ``EXCEPTION`` with a cause, split into true mismatches versus timing.
"""

from __future__ import annotations

from datetime import timedelta

from .faults import FaultPlan
from .ledger import PROVIDER_CONFIRMED, SOURCE_LIVE, Ledger
from .store import iso, parse_iso

RECONCILED = "RECONCILED"
EXCEPTION = "EXCEPTION"

MISSING_PROVIDER_RECORD = "MISSING_PROVIDER_RECORD"
AMOUNT_MISMATCH = "AMOUNT_MISMATCH"
DELAYED_PLATFORM_UPDATE = "DELAYED_PLATFORM_UPDATE"

#: A mismatch needs a person to look. A timing exception usually clears itself.
MISMATCH_CAUSES = frozenset({MISSING_PROVIDER_RECORD, AMOUNT_MISMATCH})
TIMING_CAUSES = frozenset({DELAYED_PLATFORM_UPDATE})

#: How far the faulty feed is off, in minor units (SAR 10.00).
MISMATCH_DELTA_MINOR = 1_000


class FeedSimulator:
    """Writes the provider settlement feed and the storefront update."""

    def __init__(
        self,
        ledger: Ledger,
        faults: FaultPlan | None = None,
        *,
        delay_seconds: float = 2.0,
    ) -> None:
        self.ledger = ledger
        self.faults = faults or FaultPlan()
        self.delay = timedelta(seconds=delay_seconds)

    def tick(self) -> dict[str, int]:
        now = self.ledger.clock()
        db = self.ledger.db
        feed = platform = 0
        with db.transaction():
            rows = db.all(
                "SELECT r.*, f.request_id AS in_feed, p.request_id AS in_platform "
                "FROM refunds r "
                "LEFT JOIN settlement_feed f ON f.request_id = r.request_id "
                "LEFT JOIN platform_updates p ON p.request_id = r.request_id "
                "WHERE r.state = ? AND r.source = ? AND r.confirmed_at <= ?",
                (PROVIDER_CONFIRMED, SOURCE_LIVE, iso(now - self.delay)),
            )
            for r in rows:
                rid = r["request_id"]
                if not r["in_feed"] and not self.faults.feed_fault("feed_missing", rid):
                    skew = (
                        -MISMATCH_DELTA_MINOR
                        if self.faults.feed_fault("feed_amount_mismatch", rid)
                        else 0
                    )
                    db.execute(
                        "INSERT OR IGNORE INTO settlement_feed VALUES (?,?,?,?)",
                        (rid, r["amount_minor"] + skew, r["currency"], iso(now)),
                    )
                    feed += 1
                if not r["in_platform"] and not self.faults.feed_fault(
                    "platform_delayed", rid
                ):
                    db.execute(
                        "INSERT OR IGNORE INTO platform_updates VALUES (?,?,?,?)",
                        (rid, r["order_ref"], r["amount_minor"], iso(now)),
                    )
                    platform += 1
        return {"feed": feed, "platform": platform}


class Reconciler:
    def __init__(self, ledger: Ledger, *, grace_seconds: float = 10.0) -> None:
        self.ledger = ledger
        self.grace = timedelta(seconds=grace_seconds)

    def tick(self) -> dict[str, int]:
        """Reconcile what agrees; raise an exception for what stays off past grace."""
        now = self.ledger.clock()
        db = self.ledger.db
        reconciled = raised = 0
        with db.transaction():
            rows = db.all(
                "SELECT r.request_id, r.amount_minor, r.currency, r.confirmed_at, "
                "f.amount_minor AS feed_amount, p.amount_minor AS platform_amount, "
                "c.state AS rec_state, c.cause AS rec_cause "
                "FROM refunds r "
                "LEFT JOIN settlement_feed f ON f.request_id = r.request_id "
                "LEFT JOIN platform_updates p ON p.request_id = r.request_id "
                "LEFT JOIN reconciliation c ON c.request_id = r.request_id "
                "WHERE r.state = ? AND r.source = ?",
                (PROVIDER_CONFIRMED, SOURCE_LIVE),
            )
            for r in rows:
                cause = _cause(r)
                if r["rec_state"] == RECONCILED:
                    continue
                if cause is None:
                    db.execute(
                        "INSERT INTO reconciliation (request_id, state, cause, "
                        "amount_minor, currency, detected_at, resolved_at) "
                        "VALUES (?,?,?,?,?,?,?) ON CONFLICT(request_id) DO UPDATE "
                        "SET state = excluded.state, resolved_at = excluded.resolved_at",
                        (
                            r["request_id"],
                            RECONCILED,
                            None,
                            r["amount_minor"],
                            r["currency"],
                            iso(now),
                            iso(now),
                        ),
                    )
                    reconciled += 1
                elif parse_iso(r["confirmed_at"]) + self.grace <= now:
                    db.execute(
                        "INSERT INTO reconciliation (request_id, state, cause, "
                        "amount_minor, currency, detected_at) VALUES (?,?,?,?,?,?) "
                        "ON CONFLICT(request_id) DO UPDATE SET cause = excluded.cause",
                        (
                            r["request_id"],
                            EXCEPTION,
                            cause,
                            r["amount_minor"],
                            r["currency"],
                            iso(now),
                        ),
                    )
                    if r["rec_state"] is None:
                        raised += 1
        return {"reconciled": reconciled, "exceptions_raised": raised}


def _cause(row: dict[str, object]) -> str | None:
    if row["feed_amount"] is None:
        return MISSING_PROVIDER_RECORD
    if row["feed_amount"] != row["amount_minor"]:
        return AMOUNT_MISMATCH
    if row["platform_amount"] is None:
        return DELAYED_PLATFORM_UPDATE
    return None
