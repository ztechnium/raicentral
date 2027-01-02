"""What a gateway call settles before it answers, and what it writes afterwards."""

from __future__ import annotations

import json
from uuid import UUID

import httpx
import pytest
from sqlalchemy import event

from rai_gateway.models.evidence import EvidenceEvent, RuntimeTrajectory
from rai_gateway.models.metering import RuntimeMeteringSpan
from rai_gateway.provider_gateway.domain import ProxyRequest
from rai_gateway.runtime_enforcement.receipt_serializer import (
    serialize_receipt_summaries,
    serialize_receipt_summary,
)
from rai_gateway.runtime_enforcement.repository import RuntimeEnforcementRepository


class HeldWriter:
    """Collects the deferred jobs so a test decides when they run."""

    def __init__(self) -> None:
        self.jobs: list = []

    def submit(self, key, job) -> None:
        self.jobs.append(job)

    def run(self) -> None:
        while self.jobs:
            self.jobs.pop(0)()


def _request(stack) -> ProxyRequest:
    return ProxyRequest(
        method="POST",
        path="/fake/chat",
        headers={
            "authorization": f"Bearer {stack['secret']}",
            "content-type": "application/json",
        },
        body=json.dumps({"model": stack["model_name"]}).encode(),
    )


def _ok(_request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200, json={"ok": True, "usage": {"in": 11, "out": 5, "total": 16}}
    )


def _trajectories(db, receipt):
    return (
        db.query(RuntimeTrajectory)
        .filter(RuntimeTrajectory.correlation_id == receipt.correlation_id)
        .all()
    )


@pytest.mark.asyncio
async def test_receipt_and_cost_are_settled_before_the_response(
    db_session, model_stack, make_proxy
):
    writer = HeldWriter()
    proxy, _ = make_proxy(_ok, deferred=writer)
    response = await proxy.handle(_request(model_stack), db=db_session)
    assert response.status_code == 200

    receipt_id = UUID(response.receipt_id)
    receipt = RuntimeEnforcementRepository(db_session).get_receipt(receipt_id)
    assert receipt.execution_status == "SUCCEEDED"
    span = (
        db_session.query(RuntimeMeteringSpan)
        .filter(RuntimeMeteringSpan.enforcement_receipt_id == receipt_id)
        .one()
    )
    assert span.total_tokens == 16
    assert _trajectories(db_session, receipt) == []

    writer.run()
    (trajectory,) = _trajectories(db_session, receipt)
    db_session.refresh(span)
    assert span.trajectory_id == trajectory.id
    events = (
        db_session.query(EvidenceEvent)
        .filter(EvidenceEvent.trajectory_id == trajectory.id)
        .order_by(EvidenceEvent.sequence_number)
        .all()
    )
    assert [e.sequence_number for e in events] == list(range(1, len(events) + 1))
    assert trajectory.event_count == len(events)
    assert "TOOL_EXECUTION_SUCCEEDED" in {e.event_type for e in events}


@pytest.mark.asyncio
async def test_no_database_transaction_is_open_while_the_provider_answers(
    db_session, model_stack, make_proxy
):
    open_during_call: list[bool] = []

    def upstream(request: httpx.Request) -> httpx.Response:
        open_during_call.append(db_session.in_transaction())
        return _ok(request)

    proxy, _ = make_proxy(upstream)
    response = await proxy.handle(_request(model_stack), db=db_session)
    assert response.status_code == 200
    assert open_during_call == [False]


@pytest.mark.asyncio
async def test_receipt_list_reads_a_page_with_a_fixed_number_of_queries(
    db_session, model_stack, make_proxy
):
    proxy, _ = make_proxy(_ok)
    ids = []
    for _ in range(6):
        response = await proxy.handle(_request(model_stack), db=db_session)
        ids.append(UUID(response.receipt_id))
    repo = RuntimeEnforcementRepository(db_session)
    receipts = [repo.get_receipt(i) for i in ids]
    [r.id for r in receipts]

    statements: list[str] = []
    bind = db_session.get_bind()

    def count(_conn, _cursor, statement, *_rest):
        statements.append(statement)

    # Warm up any shared process caches so both measurements compare steady state.
    serialize_receipt_summaries(receipts[:1], db_session)
    event.listen(bind, "before_cursor_execute", count)
    try:
        serialize_receipt_summaries(receipts[:2], db_session)
        two, _ = len(statements), statements.clear()
        page = serialize_receipt_summaries(receipts, db_session)
        six = len(statements)
    finally:
        event.remove(bind, "before_cursor_execute", count)
    assert six == two
    assert page == [serialize_receipt_summary(r, db_session) for r in receipts]
    assert all(row["agent_name"] == "PG Agent" for row in page)
