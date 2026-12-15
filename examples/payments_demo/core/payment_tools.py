"""Payment tools shared by every demo: refund and refund status."""

from __future__ import annotations

from typing import Any

from .ledger import Ledger, LedgerError
from .money import MoneyError, format_money, to_minor
from .tool_runtime import ToolError, ToolRegistry

# Business-rule failures and the HTTP status they map to. RAICentral records any
# 4xx/5xx from the tool as a failed execution, so the code travels in the body.
_STATUS = {
    "MERCHANT_SCOPE_MISMATCH": 403,
    "ORDER_NOT_FOUND": 404,
    "CURRENCY_MISMATCH": 422,
    "AMOUNT_EXCEEDS_BALANCE": 409,
    "IDEMPOTENCY_CONFLICT": 409,
}


def _text(parameters: dict[str, Any], key: str) -> str:
    value = parameters.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ToolError("INVALID_PARAMETERS", f"{key} is required", status=422)
    return value.strip()


def register_payment_tools(
    registry: ToolRegistry, ledger: Ledger, *, confirm_delay_seconds: float = 2.0
) -> None:
    def request_refund(parameters: dict[str, Any]) -> dict[str, Any]:
        request_id = _text(parameters, "request_id")
        merchant_id = _text(parameters, "merchant_id")
        order_ref = _text(parameters, "order_ref")
        currency = _text(parameters, "currency")
        try:
            amount_minor = to_minor(parameters.get("amount"), currency)
            outcome = ledger.submit_refund(
                request_id=request_id,
                merchant_id=merchant_id,
                order_ref=order_ref,
                amount_minor=amount_minor,
                currency=currency,
                confirm_delay_seconds=confirm_delay_seconds,
            )
        except MoneyError as exc:
            raise ToolError("INVALID_AMOUNT", str(exc), status=422) from exc
        except LedgerError as exc:
            raise ToolError(
                exc.code, exc.message, status=_STATUS.get(exc.code, 400)
            ) from exc
        refund = outcome.refund
        summary = ledger.order_summary(order_ref)
        return {
            "refund_id": refund["refund_id"],
            "request_id": request_id,
            "state": refund["state"],
            "duplicate": outcome.duplicate,
            "amount": format_money(refund["amount_minor"], refund["currency"]),
            "remaining_refundable": format_money(
                summary["remaining_refundable_minor"], refund["currency"]
            ),
        }

    def get_refund_status(parameters: dict[str, Any]) -> dict[str, Any]:
        request_id = _text(parameters, "request_id")
        refund = ledger.refund_by_request(request_id)
        if refund is None:
            # Authoritative "no": the provider never saw this request, so a
            # resubmission cannot duplicate money.
            return {"request_id": request_id, "found": False}
        return {
            "request_id": request_id,
            "found": True,
            "refund_id": refund["refund_id"],
            "state": refund["state"],
            "confirmed_at": refund["confirmed_at"],
            "failure_reason": refund["failure_reason"],
        }

    registry.register("request_refund", request_refund)
    registry.register("get_refund_status", get_refund_status, read_only=True)
