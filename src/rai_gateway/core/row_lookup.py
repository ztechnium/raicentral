"""Rows by id for list responses, without one query per item.

``load`` reads the rows a page needs in one query; ``get`` then answers from memory. A
lookup lives for one response, so it never serves a row that changed since.
"""

from __future__ import annotations

from collections.abc import Callable, Hashable, Iterable
from typing import Any, TypeVar

from sqlalchemy.orm import Session

T = TypeVar("T")


class RowLookup:
    def __init__(self, db: Session) -> None:
        self._db = db
        self._rows: dict[tuple[type, Any], Any] = {}
        self._values: dict[Hashable, Any] = {}

    def load(self, model: type[T], ids: Iterable[Any]) -> None:
        missing = {i for i in ids if i is not None and (model, i) not in self._rows}
        if not missing:
            return
        found = {
            row.id: row
            for row in self._db.query(model).filter(model.id.in_(missing)).all()
        }
        for row_id in missing:
            self._rows[(model, row_id)] = found.get(row_id)

    def get(self, model: type[T], row_id: Any) -> T | None:
        if row_id is None:
            return None
        self.load(model, (row_id,))
        return self._rows[(model, row_id)]

    def once(self, key: Hashable, compute: Callable[[], T]) -> T:
        """``compute`` for the first item that needs ``key``; later items reuse it."""
        if key not in self._values:
            self._values[key] = compute()
        return self._values[key]

    def put(self, key: Hashable, value: Any) -> None:
        self._values[key] = value
