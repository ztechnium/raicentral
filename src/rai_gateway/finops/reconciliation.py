"""FinOps totals reconciliation (RAI-WP25).

Compares dashboard known-cost against dimension rollups and the settlement
ledger, explaining legitimate deltas (ledger-only settlements, UNAVAILABLE).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from rai_gateway.finops.reporting import FinOpsFilters, FinOpsReportingService
from rai_gateway.models.finops import UsageSettlement

# Dimensions that must partition the filtered span set for rollup equality.
ROLLUP_DIMENSIONS = (
    "model",
    "agent",
    "ai_system",
    "tenant",
    "trajectory",
)


def reconcile_totals(db: Session, filters: FinOpsFilters) -> dict[str, Any]:
    """Reconcile FinOps dashboard totals with dimension and ledger views."""
    reporting = FinOpsReportingService(db)
    scope = reporting.currency_scope(filters)
    dashboard = reporting.dashboard(filters)
    totals = dashboard["totals"]
    known = totals.get("total_cost")

    rollups: dict[str, Any] = {}
    all_match = True
    for dimension in ROLLUP_DIMENSIONS:
        try:
            result = reporting.breakdown(
                filters, dimension=dimension, limit=10_000, offset=0
            )
        except ValueError as exc:
            rollups[dimension] = {"error": str(exc), "matches_dashboard": False}
            all_match = False
            continue
        items = result.get("items") or []
        summed = _sum_costs(items)
        if scope.get("mixed"):
            matches = summed is None
        elif known is None and summed is None:
            matches = True
        else:
            matches = _costs_equal(known, summed)
        if not matches:
            all_match = False
        rollups[dimension] = {
            "item_count": len(items),
            "sum_cost": summed,
            "matches_dashboard": matches,
        }

    ledger = _ledger_summary(db, filters)
    span_cost = known
    ledger_with_span = ledger["linked_cost"]
    ledger_only = ledger["ledger_only_cost"]
    explained = {
        "span_known_cost": span_cost,
        "settlement_linked_to_span_cost": ledger_with_span,
        "ledger_only_cost": ledger_only,
        "unavailable_spans": totals.get("span_counts", {}).get("unavailable"),
        "notes": [
            "FinOps dashboard totals count metering spans only (known cost states).",
            "UNAVAILABLE spans never contribute money.",
            "Settlements with metering_span_id are adopted into their span; "
            "ledger_only_cost is the explained difference when settlements lack a span.",
            "Dimension rollups must sum to dashboard known-cost for a single currency.",
        ],
    }

    reconciled = all_match and (
        scope.get("mixed")
        or _costs_equal(span_cost, ledger_with_span)
        or ledger_with_span is None
        or span_cost is None
    )

    return {
        "period": {
            "start": filters.period_start.isoformat(),
            "end": filters.period_end.isoformat(),
        },
        "currency": scope.get("currency"),
        "currencies": scope.get("currencies"),
        "mixed_currency": bool(scope.get("mixed")),
        "dashboard_total_cost": known,
        "dashboard_cost_state": totals.get("cost_state"),
        "dimension_rollups": rollups,
        "ledger": explained,
        "reconciled": reconciled and not scope.get("mixed"),
        "definition": (
            "Reconciliation compares span known-cost, per-dimension rollups, and "
            "settlement ledger amounts. Mixed-currency windows are not reconciled "
            "to a single number."
        ),
    }


def _sum_costs(items: list[dict[str, Any]]) -> float | None:
    total = 0.0
    saw = False
    for item in items:
        cost = item.get("total_cost")
        if cost is None:
            cost = item.get("cost")
        if cost is None:
            continue
        saw = True
        total += float(cost)
    return round(total, 8) if saw else None


def _costs_equal(a: float | None, b: float | None, *, tol: float = 1e-6) -> bool:
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    return abs(float(a) - float(b)) <= tol


def _ledger_summary(db: Session, filters: FinOpsFilters) -> dict[str, Any]:
    """Sum settlements in the period, split by metering_span linkage."""
    q = db.query(UsageSettlement).filter(
        UsageSettlement.created_at >= filters.period_start,
        UsageSettlement.created_at < filters.period_end,
    )
    if filters.ai_system_id:
        q = q.filter(UsageSettlement.ai_system_id == filters.ai_system_id)
    if filters.agent_id:
        q = q.filter(UsageSettlement.agent_id == filters.agent_id)
    if getattr(filters, "tenant_id", None):
        q = q.filter(UsageSettlement.tenant_id == filters.tenant_id)
    if filters.delegation_id:
        q = q.filter(UsageSettlement.delegation_id == filters.delegation_id)
    if filters.currency:
        q = q.filter(UsageSettlement.currency == filters.currency)

    linked = 0.0
    linked_n = 0
    only = 0.0
    only_n = 0
    currencies: set[str] = set()
    for row in q.all():
        amount = _settlement_amount(row)
        if amount is None:
            continue
        currencies.add(row.currency or "USD")
        if row.metering_span_id is not None:
            linked += amount
            linked_n += 1
        else:
            only += amount
            only_n += 1

    if len(currencies) > 1:
        return {
            "linked_cost": None,
            "ledger_only_cost": None,
            "linked_count": linked_n,
            "ledger_only_count": only_n,
            "currency": "MIXED",
        }
    return {
        "linked_cost": round(linked, 8) if linked_n else None,
        "ledger_only_cost": round(only, 8) if only_n else None,
        "linked_count": linked_n,
        "ledger_only_count": only_n,
        "currency": next(iter(currencies)) if currencies else filters.currency,
    }


def _settlement_amount(row: UsageSettlement) -> float | None:
    for value in (
        row.billed_cost,
        row.metered_cost,
        row.estimated_cost,
        row.actual_cost,
    ):
        if value is not None:
            return float(value)
    return None
