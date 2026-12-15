"""Replay approved actions from the app's side.

RAICentral approves; it does not execute a held action. The contract is
``RETRY_EXACT_ACTION``: the client resends the identical action with the
approval request id, RAICentral checks the action digest, consumes the approval
once, and only then calls the tool.
"""

from __future__ import annotations

import time
from datetime import timedelta
from typing import Any

from .actions import record_outcome
from .cases import CaseState, CaseStore
from .rai_client import RaiClient, RaiError, RaiUnavailable
from .store import iso, parse_iso

MAX_REPLAY_ATTEMPTS = 5

_REMOTE_TERMINAL = {
    "REJECTED": CaseState.REJECTED,
    "EXPIRED": CaseState.EXPIRED,
    "CANCELLED": CaseState.CANCELLED,
}


class ReplayWorker:
    def __init__(
        self,
        cases: CaseStore,
        client: RaiClient,
        *,
        max_attempts: int = MAX_REPLAY_ATTEMPTS,
    ) -> None:
        self.cases = cases
        self.client = client
        self.max_attempts = max_attempts

    def run_once(self, *, poll_after_seconds: float | None = 10.0) -> dict[str, int]:
        stats = {"replayed": 0, "polled": 0, "errors": 0}
        if poll_after_seconds is not None:
            stats["polled"] = self.poll_pending(older_than_seconds=poll_after_seconds)
        for case in self.cases.list_by_state(CaseState.APPROVED):
            try:
                self.replay(case["case_id"])
                stats["replayed"] += 1
            except RaiError:
                stats["errors"] += 1
        return stats

    def replay(self, case_id: str) -> dict[str, Any] | None:
        """Resend one approved action. Returns the updated case, or None if another
        worker already claimed it."""
        case = self.cases.claim_for_replay(case_id)
        if case is None:
            return None
        try:
            outcome = self.client.execute(
                case["tool_key"],
                case["parameters"],
                request_id=case["case_id"],
                approval_request_id=case["approval_request_id"],
            )
        except RaiUnavailable as exc:
            # The same idempotency key makes a retry safe, but not forever.
            self.cases.add_event(case_id, "replay_unavailable", error=str(exc))
            if case["attempts"] >= self.max_attempts:
                return self.cases.transition(
                    case_id,
                    CaseState.NEEDS_REVIEW,
                    detail=f"RAICentral unreachable after {case['attempts']} attempts",
                )
            self.cases.transition(case_id, CaseState.APPROVED)
            raise
        except RaiError as exc:
            # For example a rejected credential: nothing ran, but retrying alone
            # will not help, so hand it to a person instead of looping.
            self.cases.transition(
                case_id, CaseState.NEEDS_REVIEW, detail=f"Replay failed: {exc}"
            )
            raise
        return record_outcome(self.cases, case, outcome)

    def poll_pending(self, *, older_than_seconds: float) -> int:
        """Fallback for a missed webhook: ask RAICentral about stale held cases."""
        cutoff = self.cases.clock() - timedelta(seconds=older_than_seconds)
        changed = 0
        for case in self.cases.list_by_state(CaseState.AWAITING_APPROVAL):
            held_at = case.get("held_at")
            if not held_at or parse_iso(held_at) > cutoff:
                continue
            try:
                status = self.client.approval_status(case["approval_request_id"])
            except RaiError:
                continue
            remote = str(status.get("status", "")).upper()
            if remote == "APPROVED" or status.get("can_retry"):
                self.cases.transition(
                    case["case_id"],
                    CaseState.APPROVED,
                    approved_at=iso(self.cases.clock()),
                )
                self.cases.add_event(case["case_id"], "approval_found_by_poll")
                changed += 1
            elif remote in _REMOTE_TERMINAL:
                self.cases.transition(case["case_id"], _REMOTE_TERMINAL[remote])
                changed += 1
        return changed

    def run_loop(self, interval_seconds: float = 2.0) -> None:
        while True:
            self.run_once()
            time.sleep(interval_seconds)
