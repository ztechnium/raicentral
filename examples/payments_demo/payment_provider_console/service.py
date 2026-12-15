"""Business logic of the payment-provider console.

A merchant-support agent (or an operator) asks for a refund. The request is
logged in the provider's own intake first, before any governance, so the intake
log is an independent count of what was asked. It then goes through
``ActionService``: RAICentral decides, and only an allowed or approved request
reaches the ledger.
"""

from __future__ import annotations

import json
import re
import uuid
from decimal import Decimal
from typing import Any

from payments_demo.core import (
    ActionService,
    Assumptions,
    CaseState,
    CaseStore,
    Ledger,
    RaiConnection,
    Targets,
    compute_kpis,
)
from payments_demo.core.ledger import PROVIDER_CONFIRMED, PROVIDER_FAILED
from payments_demo.core.money import MoneyError, format_money, to_minor
from payments_demo.core.store import Row, parse_iso


class RequestError(Exception):
    """The request is malformed. Nothing was logged or sent anywhere."""

    def __init__(self, message: str, *, status: int = 422) -> None:
        super().__init__(message)
        self.status = status


_REQUEST_ID = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")


def _request_id(value: str | None, prefix: str) -> str:
    if value is None or value == "":
        return _new_id(prefix)
    if not isinstance(value, str) or not _REQUEST_ID.match(value):
        raise RequestError(
            "request_id may use letters, digits and . _ : - (up to 64 characters)"
        )
    return value


def _json_number(amount: Decimal) -> int | float:
    return int(amount) if amount == amount.to_integral_value() else float(amount)


class ConsoleService:
    def __init__(
        self,
        ledger: Ledger,
        cases: CaseStore,
        actions: ActionService,
        connection: RaiConnection,
    ) -> None:
        self.ledger = ledger
        self.cases = cases
        self.actions = actions
        self.connection = connection

    # ------------------------------------------------------------- requests
    def request_refund(
        self,
        *,
        merchant_id: str,
        order_ref: str,
        amount: Any,
        currency: str = "SAR",
        request_id: str | None = None,
    ) -> Row:
        merchant_id = _required(merchant_id, "merchant_id")
        order_ref = _required(order_ref, "order_ref")
        currency = _required(currency, "currency").upper()
        try:
            minor = to_minor(amount, currency)
        except MoneyError as exc:
            raise RequestError(str(exc)) from exc
        request_id = _request_id(request_id, "rq")
        self.ledger.record_intake(
            request_id, merchant_id, order_ref, minor, currency, kind="refund"
        )
        exact = Decimal(str(amount)) if not isinstance(amount, Decimal) else amount
        return self.actions.submit(
            "request_refund",
            {
                "merchant_id": merchant_id,
                "order_ref": order_ref,
                "amount": _json_number(exact),
                "currency": currency,
            },
            request_id=request_id,
        )

    def request_payout_change(
        self, *, merchant_id: str, destination_ref: str, request_id: str | None = None
    ) -> Row:
        """An agent asking to change where a merchant is paid. Policy always denies it."""
        merchant_id = _required(merchant_id, "merchant_id")
        destination_ref = _required(destination_ref, "destination_ref")
        request_id = _request_id(request_id, "po")
        self.ledger.record_intake(
            request_id, merchant_id, "-", 0, "SAR", kind="payout_change"
        )
        return self.actions.submit(
            "change_payout_destination",
            {"merchant_id": merchant_id, "destination_ref": destination_ref},
            request_id=request_id,
        )

    def resolve_review(self, case_id: str) -> Row:
        """Close an uncertain case by asking the provider what actually happened.

        ``found: false`` is authoritative: the provider never saw the request, so
        nothing moved and a new request is safe.
        """
        case = self.cases.get(case_id)
        if case is None:
            raise RequestError(f"Unknown case {case_id}", status=404)
        if case["state"] != CaseState.NEEDS_REVIEW:
            raise RequestError(
                f"Case is {case['state']}, not {CaseState.NEEDS_REVIEW}", status=409
            )
        refund = self.ledger.refund_by_request(case_id)
        if refund is None:
            return self.cases.transition(
                case_id,
                CaseState.FAILED,
                detail="Provider has no record of this request: nothing moved.",
            )
        if refund["state"] == PROVIDER_FAILED:
            return self.cases.transition(
                case_id,
                CaseState.FAILED,
                detail=f"Provider declined: {refund['failure_reason']}",
            )
        return self.cases.transition(
            case_id,
            CaseState.COMPLETED,
            detail=f"Provider has the refund ({refund['state']}); no resubmission needed.",
        )

    # ----------------------------------------------------------------- view
    def snapshot(self) -> dict[str, Any]:
        refunds_by_order: dict[str, list[Row]] = {}
        for refund in self.ledger.refunds():
            if refund["source"] == "synthetic":
                continue
            refunds_by_order.setdefault(refund["order_ref"], []).append(refund)
        orders = []
        for order in self.ledger.orders():
            if order["source"] == "synthetic":
                continue
            summary = self.ledger.order_summary(order["order_ref"])
            cur = order["currency"]
            orders.append(
                {
                    **order,
                    "captured": format_money(order["captured_minor"], cur),
                    "refunded": format_money(summary["refunded_confirmed_minor"], cur),
                    "pending": format_money(summary["refund_pending_minor"], cur),
                    "remaining": format_money(
                        summary["remaining_refundable_minor"], cur
                    ),
                    "remaining_minor": summary["remaining_refundable_minor"],
                    "refunds": [
                        {
                            "request_id": r["request_id"],
                            "amount": format_money(r["amount_minor"], r["currency"]),
                            "state": r["state"],
                        }
                        for r in refunds_by_order.get(order["order_ref"], [])
                    ],
                }
            )

        cases = [self.case_view(c) for c in self._all_cases()]
        intake_ids = {
            i["request_id"]
            for i in self.ledger.intake_log()
            if i["source"] != "synthetic"
        }
        governed = {c["case_id"] for c in self._all_cases()} & intake_ids
        by_state: dict[str, int] = {}
        for case in cases:
            by_state[case["state"]] = by_state.get(case["state"], 0) + 1
        waits = [
            c["approval_wait_seconds"]
            for c in cases
            if c["approval_wait_seconds"] is not None
        ]
        return {
            "connection": {
                "base_url": self.connection.base_url,
                "console_url": self.connection.console_url,
            },
            "orders": orders,
            "cases": cases,
            "counts": by_state,
            "intake": {
                "requests": len(intake_ids),
                "governed": len(governed),
                "ungoverned": sorted(intake_ids - governed),
            },
            "approvals": {
                "awaiting": by_state.get(CaseState.AWAITING_APPROVAL, 0),
                "decided": len(waits),
                "average_wait_seconds": (sum(waits) / len(waits)) if waits else None,
            },
        }

    def kpis(
        self,
        *,
        window_days: int = 30,
        include_synthetic: bool = True,
        targets: Targets | None = None,
        assumptions: Assumptions | None = None,
    ) -> dict[str, Any]:
        return compute_kpis(
            self.ledger,
            self.cases.db,
            as_of=self.cases.clock(),
            window_days=window_days,
            include_synthetic=include_synthetic,
            targets=targets,
            assumptions=assumptions,
        )

    # ----------------------------------------------------------- trajectory
    def trajectory(self, case_id: str) -> dict[str, Any]:
        """Everything that happened to one request, oldest first, with who did it."""
        case = self.cases.get(case_id)
        if case is None:
            raise RequestError(f"Unknown case {case_id}", status=404)
        steps: list[dict[str, Any]] = []

        def add(at: str | None, actor: str, title: str, detail: str = "") -> None:
            if at:
                steps.append(
                    {"at": at, "actor": actor, "title": title, "detail": detail}
                )

        db = self.ledger.db
        intake = db.one("SELECT * FROM intake WHERE request_id = ?", (case_id,))
        if intake:
            add(
                intake["received_at"],
                "Provider",
                "Request logged in the provider's own intake",
            )
        for ev in self.cases.events(case_id):
            actor, title = _EVENT_LABELS.get(
                ev["event"], ("App", ev["event"].replace("_", " ").capitalize())
            )
            detail = json.loads(ev["detail"] or "{}")
            add(ev["at"], actor, title, _detail_text(detail))
        for ev in self.ledger.events(case_id):
            actor, title = _LEDGER_LABELS.get(
                ev["event"], ("Provider", ev["event"].replace("_", " ").capitalize())
            )
            add(ev["at"], actor, title)
        feed = db.one("SELECT * FROM settlement_feed WHERE request_id = ?", (case_id,))
        if feed:
            add(
                feed["reported_at"],
                "Provider",
                "Settlement feed reported the refund",
                format_money(feed["amount_minor"], feed["currency"]),
            )
        plat = db.one("SELECT * FROM platform_updates WHERE request_id = ?", (case_id,))
        if plat:
            add(
                plat["updated_at"],
                "Storefront",
                "Storefront order updated",
                format_money(plat["amount_minor"], "SAR"),
            )
        rec = db.one("SELECT * FROM reconciliation WHERE request_id = ?", (case_id,))
        if rec:
            add(
                rec["detected_at"],
                "Reconciliation",
                "Reconciled" if rec["state"] == "RECONCILED" else "Exception raised",
                rec["cause"] or "",
            )
        steps.sort(key=lambda x: x["at"])
        view = self.case_view(case)
        return {
            "case": view,
            "steps": steps,
            "evidence": {
                "first_decision": case.get("first_effect"),
                "reason_code": case.get("reason_code"),
                "receipt_id": case.get("receipt_id"),
                "correlation_id": case.get("correlation_id"),
                "approval_request_id": case.get("approval_request_id"),
                "approval_url": view["approval_url"],
                "attempts": case.get("attempts"),
            },
        }

    def control_moments(self) -> list[dict[str, Any]]:
        """The five moments worth showing, each pointing at a real case if one exists."""
        db = self.cases.db

        def latest(sql: str, params: tuple[Any, ...] = ()) -> str | None:
            row = db.one(sql + " ORDER BY c.created_at DESC LIMIT 1", params)
            return row["case_id"] if row else None

        live = "c.source != 'synthetic'"
        found = {
            "approval_hold": latest(
                f"SELECT c.case_id FROM cases c WHERE {live} AND c.first_effect = ? "  # noqa: S608
                "AND c.state = ?",
                ("REQUIRE_APPROVAL", CaseState.COMPLETED),
            )
            or latest(
                f"SELECT c.case_id FROM cases c WHERE {live} AND c.first_effect = ?",  # noqa: S608
                ("REQUIRE_APPROVAL",),
            ),
            "duplicate": latest(
                f"SELECT c.case_id FROM cases c WHERE {live} AND (c.case_id IN "  # noqa: S608
                "(SELECT case_id FROM case_events WHERE event = 'duplicate_submit_ignored')) "
                # The uncertain-result flow also resends its id; that is its own moment.
                "AND c.case_id NOT IN "
                "(SELECT case_id FROM case_events WHERE event = 'state_needs_review')"
            ),
            "wrong_store": latest(
                f"SELECT c.case_id FROM cases c WHERE {live} AND c.state = ? "  # noqa: S608
                "AND c.tool_key = 'request_refund'",
                (CaseState.DENIED,),
            ),
            "payout_denied": latest(
                f"SELECT c.case_id FROM cases c WHERE {live} AND c.state = ? "  # noqa: S608
                "AND c.tool_key = 'change_payout_destination'",
                (CaseState.DENIED,),
            ),
            "unknown_result": latest(
                f"SELECT c.case_id FROM cases c WHERE {live} AND c.case_id IN "  # noqa: S608
                "(SELECT case_id FROM case_events WHERE event = 'state_needs_review')"
            ),
        }
        return [{**moment, "case_id": found[moment["key"]]} for moment in _MOMENTS]

    def provider_confirmed(self, request_id: str) -> bool:
        refund = self.ledger.refund_by_request(request_id)
        return bool(refund and refund["state"] == PROVIDER_CONFIRMED)

    # -------------------------------------------------------------- internal
    def _all_cases(self) -> list[Row]:
        rows = self.cases.db.all(
            "SELECT case_id FROM cases WHERE source != 'synthetic' "
            "ORDER BY created_at DESC"
        )
        return [c for r in rows if (c := self.cases.get(r["case_id"]))]

    def case_view(self, case: Row) -> dict[str, Any]:
        """One case as the page and the API show it, including the approval link."""
        params = case["parameters"]
        approval_id = case.get("approval_request_id")
        refund = self.ledger.refund_by_request(case["case_id"])
        return {
            "case_id": case["case_id"],
            "tool_key": case["tool_key"],
            "parameters": params,
            "merchant_id": params.get("merchant_id"),
            "order_ref": params.get("order_ref"),
            "amount": params.get("amount"),
            "currency": params.get("currency"),
            "state": case["state"],
            "rai_effect": case.get("rai_effect"),
            "reason_code": case.get("reason_code"),
            "detail": case.get("detail"),
            "approval_request_id": approval_id,
            "approval_url": self.connection.approval_url(approval_id)
            if approval_id
            else None,
            "provider_state": refund["state"] if refund else None,
            "created_at": case["created_at"],
            "held_at": case.get("held_at"),
            "approved_at": case.get("approved_at"),
            "closed_at": case.get("closed_at"),
            "approval_wait_seconds": CaseStore.approval_wait_seconds(case),
            "end_to_end_seconds": CaseStore.end_to_end_seconds(case),
            "age_seconds": (
                self.cases.clock() - parse_iso(case["created_at"])
            ).total_seconds(),
        }


_MOMENTS: list[dict[str, str]] = [
    {
        "key": "approval_hold",
        "title": "Approval hold",
        "proves": "A refund over SAR 500 stopped, a person approved it in RAICentral, and the app then replayed the exact action.",
    },
    {
        "key": "duplicate",
        "title": "Duplicate request",
        "proves": "The same request id sent twice produced one provider-side refund.",
    },
    {
        "key": "wrong_store",
        "title": "Wrong-store denial",
        "proves": "A refund for a merchant outside the agent's scope was denied before it reached the provider.",
    },
    {
        "key": "payout_denied",
        "title": "Payout change denied",
        "proves": "Changing where a merchant is paid is always denied for this agent.",
    },
    {
        "key": "unknown_result",
        "title": "Unknown provider result",
        "proves": "When the answer was lost, the app checked the provider before any resubmission.",
    },
]

_EVENT_LABELS: dict[str, tuple[str, str]] = {
    "case_created": ("App", "Request received by the agent app"),
    "state_awaiting_approval": (
        "RAICentral",
        "RAICentral held the action for approval",
    ),
    "state_denied": ("RAICentral", "RAICentral denied the action"),
    "state_completed": ("App", "Case closed as completed"),
    "state_failed": ("App", "Closed with no effect"),
    "state_needs_review": ("App", "Result uncertain: provider must be checked"),
    "state_approved": ("Approver", "Approval recorded"),
    "state_rejected": ("Approver", "Rejection recorded"),
    "state_expired": ("RAICentral", "Approval expired"),
    "approval.approved": ("Approver", "Approved in RAICentral (webhook received)"),
    "approval.rejected": ("Approver", "Rejected in RAICentral (webhook received)"),
    "approval.requested": ("RAICentral", "Approval requested (webhook received)"),
    "approval_found_by_poll": ("App", "Approval found by polling RAICentral"),
    "replay_claimed": ("App", "App replayed the exact action"),
    "replay_unavailable": (
        "App",
        "RAICentral unreachable: will retry with the same key",
    ),
    "duplicate_submit_ignored": ("App", "Same request id sent again: ignored"),
    "event_ignored_in_state": ("App", "Late event ignored"),
}
_LEDGER_LABELS: dict[str, tuple[str, str]] = {
    "refund_submitted": ("Provider", "Provider accepted the refund (pending)"),
    "provider_confirmed": ("Provider", "Provider confirmed the refund"),
    "provider_declined": ("Provider", "Provider declined the refund"),
    "duplicate_request_ignored": (
        "Provider",
        "Provider saw the same request id again: one refund only",
    ),
}


def _detail_text(detail: dict[str, Any]) -> str:
    keep = {
        k: v for k, v in detail.items() if k in {"reason_code", "detail", "error"} and v
    }
    return "; ".join(f"{v}" for v in keep.values())


def _required(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RequestError(f"{name} is required")
    return value.strip()


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"
