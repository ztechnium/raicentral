"""The one door through which a demo app performs a governed action.

``ActionService.submit`` records the case, asks RAICentral, and files the answer.
Held actions wait for the approval webhook; ``ReplayWorker`` (replay.py) resends
them afterwards. Every outcome goes through ``record_outcome`` so the first call
and the replay behave identically.
"""

from __future__ import annotations

import re
from typing import Any

from .cases import CaseState, CaseStore
from .rai_client import ExecuteOutcome, Kind, RaiClient
from .store import Row, iso

CHECK_PROVIDER_FIRST = (
    "Outcome uncertain. Check the provider's status for this request id before "
    "any resubmission."
)


# RAICentral reports a failed tool call as "Downstream returned HTTP <code>". A 4xx
# means the tool refused the request before changing anything (a demo-tool
# contract, and ordinary HTTP practice), so nothing needs checking. 408 is a
# timeout, which says nothing about whether the effect happened.
_TOOL_REFUSED = re.compile(r"Downstream returned HTTP (4\d\d)")


def tool_refused(explanation: str | None) -> bool:
    match = _TOOL_REFUSED.search(explanation or "")
    return bool(match) and match.group(1) != "408"  # type: ignore[union-attr]


class ActionService:
    def __init__(self, cases: CaseStore, client: RaiClient) -> None:
        self.cases = cases
        self.client = client

    def submit(
        self, tool_key: str, parameters: dict[str, Any], *, request_id: str
    ) -> Row:
        """Run one governed action. Safe to call again with the same ``request_id``.

        The request id is injected into the tool parameters. It therefore becomes
        part of the action RAICentral digests and an approver signs off on, and it
        is the key the tool endpoint deduplicates on. RAICentral does not forward
        its idempotency key to the tool, so this is the only duplicate guard there.
        """
        if not request_id:
            raise ValueError("request_id is required")
        if parameters.get("request_id", request_id) != request_id:
            raise ValueError("parameters.request_id must equal request_id")
        parameters = {**parameters, "request_id": request_id}

        case, created = self.cases.create(request_id, tool_key, parameters)
        if not created:
            if case["parameters"] != parameters or case["tool_key"] != tool_key:
                raise ValueError(
                    f"request_id {request_id!r} was already used for a different action"
                )
            self.cases.add_event(request_id, "duplicate_submit_ignored")
            if case["state"] != CaseState.NEW:
                return case
            # A previous attempt never recorded an answer. The same idempotency key
            # makes resending safe at RAICentral.

        outcome = self.client.execute(tool_key, parameters, request_id=request_id)
        return record_outcome(self.cases, case, outcome)


def record_outcome(cases: CaseStore, case: Row, outcome: ExecuteOutcome) -> Row:
    """File RAICentral's answer against the case and move its state."""
    case_id = case["case_id"]
    common: dict[str, Any] = {
        "rai_effect": outcome.effect,
        "receipt_id": outcome.receipt_id,
        "correlation_id": outcome.correlation_id,
        "reason_code": outcome.reason_code,
    }
    kind = outcome.kind

    if kind == Kind.EXECUTED:
        return cases.transition(
            case_id,
            CaseState.COMPLETED,
            detail=outcome.downstream_reference or outcome.human_explanation,
            **common,
        )

    if kind == Kind.HELD:
        if not outcome.approval_request_id:
            return cases.transition(
                case_id,
                CaseState.NEEDS_REVIEW,
                detail="Held for approval but no approval request id was returned",
                **common,
            )
        return cases.transition(
            case_id,
            CaseState.AWAITING_APPROVAL,
            approval_request_id=outcome.approval_request_id,
            held_at=iso(cases.clock()),
            detail=outcome.human_explanation,
            **common,
        )

    if kind == Kind.DENIED:
        return cases.transition(
            case_id,
            CaseState.DENIED,
            detail=outcome.human_explanation,
            **common,
        )

    if kind == Kind.EXECUTION_FAILED:
        if tool_refused(outcome.human_explanation):
            return cases.transition(
                case_id,
                CaseState.FAILED,
                detail=f"Tool refused the request, no change made ({outcome.human_explanation})",
                **common,
            )
        # Allowed and attempted, but the tool call failed or timed out. The tool
        # may have applied the effect before failing, so never resubmit blindly.
        return cases.transition(
            case_id,
            CaseState.NEEDS_REVIEW,
            detail=f"{CHECK_PROVIDER_FIRST} ({outcome.human_explanation})",
            **common,
        )

    return cases.transition(
        case_id,
        CaseState.FAILED,
        detail=outcome.human_explanation or "Unrecognised enforcement response",
        **common,
    )
