"""The demo app's own record of every action it asked RAICentral to govern.

RAICentral's approval webhook deliberately carries no action parameters, so the
app must keep the original action itself to replay it after approval. This store
also holds the timestamps the approval SLA is computed from.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime
from typing import Any

from .store import Database, Row, iso, parse_iso, utcnow


class CaseState:
    NEW = "NEW"  # created locally, outcome from RAICentral not recorded yet
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    APPROVED = "APPROVED"  # approved in RAICentral, not yet replayed
    REPLAYING = "REPLAYING"
    COMPLETED = "COMPLETED"  # executed through the governed path
    DENIED = "DENIED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"  # no effect happened
    NEEDS_REVIEW = "NEEDS_REVIEW"  # effect uncertain: check the provider first


TERMINAL = frozenset(
    {
        CaseState.COMPLETED,
        CaseState.DENIED,
        CaseState.REJECTED,
        CaseState.EXPIRED,
        CaseState.CANCELLED,
        CaseState.FAILED,
    }
)

_TRANSITIONS: dict[str, frozenset[str]] = {
    CaseState.NEW: frozenset(
        {
            CaseState.AWAITING_APPROVAL,
            CaseState.COMPLETED,
            CaseState.DENIED,
            CaseState.FAILED,
            CaseState.NEEDS_REVIEW,
        }
    ),
    CaseState.AWAITING_APPROVAL: frozenset(
        {
            CaseState.APPROVED,
            CaseState.REJECTED,
            CaseState.EXPIRED,
            CaseState.CANCELLED,
        }
    ),
    CaseState.APPROVED: frozenset({CaseState.REPLAYING, CaseState.EXPIRED}),
    CaseState.REPLAYING: frozenset(
        {
            CaseState.APPROVED,  # RAICentral unreachable: safe to retry, same key
            CaseState.AWAITING_APPROVAL,  # a new approval is needed
            CaseState.COMPLETED,
            CaseState.DENIED,
            CaseState.FAILED,
            CaseState.NEEDS_REVIEW,
        }
    ),
    CaseState.NEEDS_REVIEW: frozenset({CaseState.COMPLETED, CaseState.FAILED}),
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
    case_id             TEXT PRIMARY KEY,
    tool_key            TEXT NOT NULL,
    parameters          TEXT NOT NULL,
    state               TEXT NOT NULL,
    approval_request_id TEXT,
    receipt_id          TEXT,
    correlation_id      TEXT,
    rai_effect          TEXT,
    reason_code         TEXT,
    detail              TEXT,
    attempts            INTEGER NOT NULL DEFAULT 0,
    created_at          TEXT NOT NULL,
    held_at             TEXT,
    approved_at         TEXT,
    replayed_at         TEXT,
    closed_at           TEXT
);
CREATE INDEX IF NOT EXISTS cases_state ON cases(state);
CREATE INDEX IF NOT EXISTS cases_approval ON cases(approval_request_id);
CREATE TABLE IF NOT EXISTS case_events (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id  TEXT NOT NULL,
    at       TEXT NOT NULL,
    event    TEXT NOT NULL,
    detail   TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS webhook_events (
    event_id     TEXT PRIMARY KEY,
    event_type   TEXT NOT NULL,
    received_at  TEXT NOT NULL,
    remote_at    TEXT
);
"""

_UPDATABLE = frozenset(
    {
        "approval_request_id",
        "receipt_id",
        "correlation_id",
        "rai_effect",
        "reason_code",
        "detail",
        "held_at",
        "approved_at",
        "replayed_at",
        "closed_at",
    }
)


class InvalidTransition(Exception):
    pass


class CaseStore:
    def __init__(
        self, db: Database | None = None, *, clock: Callable[[], datetime] = utcnow
    ) -> None:
        self.db = db or Database()
        self.clock = clock
        self.db.script(_SCHEMA)
        self.db.ensure_column("cases", "first_effect", "TEXT")
        self.db.ensure_column("cases", "source", "TEXT NOT NULL DEFAULT 'live'")

    # ---------------------------------------------------------------- create
    def create(
        self, case_id: str, tool_key: str, parameters: dict[str, Any]
    ) -> tuple[Row, bool]:
        """Insert a case once. Returns ``(case, created)``; an existing id is a duplicate."""
        with self.db.transaction():
            created = (
                self.db.execute(
                    "INSERT OR IGNORE INTO cases (case_id, tool_key, parameters, "
                    "state, created_at) VALUES (?,?,?,?,?)",
                    (
                        case_id,
                        tool_key,
                        json.dumps(parameters, sort_keys=True),
                        CaseState.NEW,
                        iso(self.clock()),
                    ),
                )
                == 1
            )
            if created:
                self.add_event(case_id, "case_created", tool_key=tool_key)
        case = self.get(case_id)
        assert case is not None
        return case, created

    # ----------------------------------------------------------------- reads
    def get(self, case_id: str) -> Row | None:
        return self._decode(
            self.db.one("SELECT * FROM cases WHERE case_id = ?", (case_id,))
        )

    def find_by_approval(self, approval_request_id: str) -> Row | None:
        return self._decode(
            self.db.one(
                "SELECT * FROM cases WHERE approval_request_id = ? "
                "ORDER BY created_at DESC LIMIT 1",
                (approval_request_id,),
            )
        )

    def list_by_state(self, *states: str, limit: int = 100) -> list[Row]:
        marks = ",".join("?" for _ in states)
        rows = self.db.all(
            f"SELECT * FROM cases WHERE state IN ({marks}) "  # noqa: S608
            "ORDER BY created_at LIMIT ?",
            (*states, limit),
        )
        return [self._decode(r) for r in rows if r]  # type: ignore[misc]

    def events(self, case_id: str) -> list[Row]:
        return self.db.all(
            "SELECT * FROM case_events WHERE case_id = ? ORDER BY id", (case_id,)
        )

    # ---------------------------------------------------------------- writes
    def transition(self, case_id: str, new_state: str, **fields: Any) -> Row:
        """Move a case to ``new_state`` if the transition is allowed."""
        unknown = set(fields) - _UPDATABLE
        if unknown:
            raise ValueError(f"Cannot set {sorted(unknown)}")
        with self.db.transaction():
            current = self.db.one(
                "SELECT state FROM cases WHERE case_id = ?", (case_id,)
            )
            if current is None:
                raise KeyError(case_id)
            if new_state not in _TRANSITIONS.get(current["state"], frozenset()):
                raise InvalidTransition(f"{current['state']} -> {new_state}")
            if new_state in TERMINAL and "closed_at" not in fields:
                fields["closed_at"] = iso(self.clock())
            self._set(case_id, new_state, fields)
            self.add_event(
                case_id,
                f"state_{new_state.lower()}",
                **{k: v for k, v in fields.items() if k in {"reason_code", "detail"}},
            )
        case = self.get(case_id)
        assert case is not None
        return case

    def claim_for_replay(self, case_id: str) -> Row | None:
        """Atomically move APPROVED -> REPLAYING. Only one worker wins."""
        with self.db.transaction():
            claimed = self.db.execute(
                "UPDATE cases SET state = ?, attempts = attempts + 1, "
                "replayed_at = ? WHERE case_id = ? AND state = ?",
                (
                    CaseState.REPLAYING,
                    iso(self.clock()),
                    case_id,
                    CaseState.APPROVED,
                ),
            )
            if claimed != 1:
                return None
            self.add_event(case_id, "replay_claimed")
        return self.get(case_id)

    def add_event(self, case_id: str, event: str, **detail: Any) -> None:
        self.db.execute(
            "INSERT INTO case_events (case_id, at, event, detail) VALUES (?,?,?,?)",
            (case_id, iso(self.clock()), event, json.dumps(detail, default=str)),
        )

    def record_webhook_event(
        self, event_id: str, event_type: str, remote_at: str | None
    ) -> bool:
        """True the first time an event id is seen; False for a redelivery."""
        return (
            self.db.execute(
                "INSERT OR IGNORE INTO webhook_events VALUES (?,?,?,?)",
                (event_id, event_type, iso(self.clock()), remote_at),
            )
            == 1
        )

    # ------------------------------------------------------------------- SLA
    @staticmethod
    def approval_wait_seconds(case: Row) -> float | None:
        """Held in RAICentral until the approval was recorded."""
        if not case.get("held_at") or not case.get("approved_at"):
            return None
        return (
            parse_iso(case["approved_at"]) - parse_iso(case["held_at"])
        ).total_seconds()

    @staticmethod
    def end_to_end_seconds(case: Row) -> float | None:
        """Request created until the governed action completed."""
        if case["state"] != CaseState.COMPLETED or not case.get("closed_at"):
            return None
        return (
            parse_iso(case["closed_at"]) - parse_iso(case["created_at"])
        ).total_seconds()

    # -------------------------------------------------------------- internal
    def _set(self, case_id: str, state: str, fields: dict[str, Any]) -> None:
        cols = ["state = ?"] + [f"{k} = ?" for k in fields]
        if fields.get("rai_effect"):
            # The first decision never changes: an approved replay is ALLOW,
            # but the request was still held first.
            cols.append("first_effect = COALESCE(first_effect, ?)")
            values: tuple[Any, ...] = (state, *fields.values(), fields["rai_effect"])
        else:
            values = (state, *fields.values())
        self.db.execute(
            f"UPDATE cases SET {', '.join(cols)} WHERE case_id = ?",  # noqa: S608
            (*values, case_id),
        )

    @staticmethod
    def _decode(row: Row | None) -> Row | None:
        if row is None:
            return None
        row["parameters"] = json.loads(row["parameters"])
        return row
