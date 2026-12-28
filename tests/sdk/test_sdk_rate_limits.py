"""The SDK rate limits follow their settings."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from rai_gateway.core.config import settings
from rai_gateway.sdk import rate_limit
from rai_gateway.sdk.errors import SdkError
from rai_gateway.sdk.service import SdkService


def _service(authenticate) -> SdkService:
    service = SdkService.__new__(SdkService)
    service._auth = SimpleNamespace(authenticate=authenticate)
    return service


def _code(call) -> str:
    with pytest.raises(SdkError) as caught:
        call()
    return str(getattr(caught.value.code, "value", caught.value.code))


def test_identity_limit_comes_from_settings(monkeypatch):
    monkeypatch.setattr(settings, "sdk_rate_limit_per_minute", 2)
    identity = SimpleNamespace(id=uuid.uuid4(), status="ACTIVE")
    service = _service(lambda **_: SimpleNamespace(runtime_identity=identity))
    for _ in range(2):
        service.authenticate(secret="good", token=None)
    assert (
        _code(lambda: service.authenticate(secret="good", token=None)) == "RATE_LIMITED"
    )


def test_failed_attempts_are_limited_per_credential(monkeypatch):
    monkeypatch.setattr(settings, "sdk_auth_failure_limit_per_minute", 2)
    calls: list[str] = []

    def reject(*, secret, **_):
        calls.append(secret)
        raise SdkError("AUTHENTICATION_FAILED", "no")

    service = _service(reject)
    bad = f"bad-{uuid.uuid4()}"
    for _ in range(2):
        assert (
            _code(lambda: service.authenticate(secret=bad, token=None))
            == "AUTHENTICATION_FAILED"
        )
    assert _code(lambda: service.authenticate(secret=bad, token=None)) == "RATE_LIMITED"
    assert calls == [bad, bad]
    other = f"bad-{uuid.uuid4()}"
    assert (
        _code(lambda: service.authenticate(secret=other, token=None))
        == "AUTHENTICATION_FAILED"
    )


def test_old_keys_are_dropped(monkeypatch):
    monkeypatch.setattr(rate_limit, "_MAX_KEYS", 3)
    limiter = rate_limit.SlidingWindowRateLimiter()
    for n in range(5):
        limiter.check(f"k{n}", limit=1, window_seconds=-1)
    assert len(limiter._hits) <= 4
