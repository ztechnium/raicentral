"""Deferred writes keep their order, are bounded, and are finished on drain."""

from __future__ import annotations

import threading
from contextvars import ContextVar

from rai_gateway.core.deferred import DeferredWriter


def test_jobs_of_one_key_run_in_order():
    writer = DeferredWriter(workers=4)
    seen: list[int] = []
    for number in range(50):
        writer.submit("receipt", lambda number=number: seen.append(number))
    assert writer.drain(timeout=5)
    assert seen == list(range(50))
    assert writer.pending == 0


def test_submit_does_not_wait_for_the_job():
    writer = DeferredWriter()
    release = threading.Event()
    done = threading.Event()
    writer.submit("a", lambda: (release.wait(5), done.set()))
    assert not done.is_set()
    assert not writer.drain(timeout=0.01)
    release.set()
    assert writer.drain(timeout=5)
    assert done.is_set()


def test_full_backlog_runs_in_the_caller_and_loses_nothing():
    writer = DeferredWriter(workers=1, max_pending=2)
    release = threading.Event()
    seen: list[str] = []
    writer.submit("a", lambda: (release.wait(5), seen.append("first")))
    writer.submit("b", lambda: seen.append("second"))
    threads: list[int] = []
    writer.submit(
        "c", lambda: (threads.append(threading.get_ident()), seen.append("inline"))
    )
    assert threads == [threading.get_ident()]
    assert seen == ["inline"]
    release.set()
    assert writer.drain(timeout=5)
    assert sorted(seen) == ["first", "inline", "second"]


def test_inline_job_still_waits_for_earlier_jobs_of_its_key():
    writer = DeferredWriter(workers=1, max_pending=1)
    seen: list[str] = []
    started = threading.Event()
    release = threading.Event()

    def first() -> None:
        started.set()
        release.wait(5)
        seen.append("first")

    writer.submit("a", first)
    started.wait(5)
    threading.Timer(0.05, release.set).start()
    writer.submit("a", lambda: seen.append("second"))
    assert seen == ["first", "second"]


def test_failing_job_neither_raises_nor_stops_the_next():
    writer = DeferredWriter(workers=1)
    seen: list[str] = []
    writer.submit("a", lambda: 1 / 0)
    writer.submit("a", lambda: seen.append("next"))
    assert writer.drain(timeout=5)
    assert seen == ["next"]


def test_job_sees_the_context_of_its_caller():
    tenant: ContextVar[str] = ContextVar("tenant", default="none")
    writer = DeferredWriter()
    seen: list[str] = []
    token = tenant.set("acme")
    writer.submit("a", lambda: seen.append(tenant.get()))
    tenant.reset(token)
    assert writer.drain(timeout=5)
    assert seen == ["acme"]
