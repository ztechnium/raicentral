"""Synthetic orders for the payment-provider console. Fictional merchant, SAR."""

from __future__ import annotations

from payments_demo.core import Ledger

# order_ref, merchant account, channel, captured SAR (minor units), prior confirmed refunds
ORDERS = [
    # The hero case: SAR 1,200 captured, SAR 300 already refunded, SAR 900 left.
    ("SA-1001", "alnoor-salla", "salla", 120_000, [30_000]),
    ("SA-1002", "alnoor-salla", "salla", 80_000, []),
    # Only SAR 50 left: a small refund passes policy but exceeds the balance.
    ("SA-1003", "alnoor-salla", "salla", 25_000, [20_000]),
    ("SH-2001", "alnoor-shopify", "shopify", 150_000, []),
    ("SH-2002", "alnoor-shopify", "shopify", 60_000, []),
    # Belongs to a merchant this agent is not scoped to.
    ("OT-9001", "other-merchant", "salla", 90_000, []),
]


def seed_demo(ledger: Ledger) -> None:
    """Idempotent: safe to run on every start."""
    for order_ref, merchant, channel, captured, prior in ORDERS:
        ledger.seed_order(order_ref, merchant, channel, captured, "SAR")
        for n, amount in enumerate(prior, start=1):
            ledger.seed_confirmed_refund(
                order_ref, amount, request_id=f"seed-{order_ref}-{n}"
            )
