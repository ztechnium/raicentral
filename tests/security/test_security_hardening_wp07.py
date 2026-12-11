"""RAI-WP07: threat model + pen-test regression anchors (negative paths)."""

from __future__ import annotations

from pathlib import Path

import pytest

from rai_gateway.core.config import settings
from rai_gateway.core.security_config import validate_production_security
from rai_gateway.provider_gateway.errors import ProviderGatewayError
from rai_gateway.provider_gateway.production.upstream_guard import validate_upstream_url

REPO = Path(__file__).resolve().parents[2]
THREAT = REPO / "docs" / "security" / "THREAT_MODEL.md"
PENTEST = REPO / "docs" / "security" / "PENTEST_REGRESSION.md"
ASSURANCE = REPO / "docs" / "security" / "SECURITY_ASSURANCE.md"


def test_threat_model_doc_covers_stride_and_boundaries() -> None:
    text = THREAT.read_text(encoding="utf-8").lower()
    for needle in (
        "stride",
        "spoof",
        "tamper",
        "repudiation",
        "information",
        "denial",
        "elevation",
        "trust boundaries",
        "ssrf",
        "bypass",
        "residual",
    ):
        assert needle in text


def test_pentest_regression_map_lists_attack_cases() -> None:
    text = PENTEST.read_text(encoding="utf-8").lower()
    for needle in (
        "csrf",
        "ssrf",
        "oidc",
        "fail-closed",
        "api key",
        "metadata",
        "pytest",
    ):
        assert needle in text
    # Table should reference concrete modules.
    assert "test_cookie_csrf.py" in text
    assert "test_upstream_security.py" in text


def test_security_assurance_links_threat_model() -> None:
    text = ASSURANCE.read_text(encoding="utf-8")
    assert "THREAT_MODEL.md" in text or "Threat model" in text


def test_unauthenticated_governed_execute_is_denied(test_client) -> None:
    """Pen-test negative: missing/invalid credential cannot execute."""
    response = test_client.post(
        "/v1/execute",
        json={
            "prompt_id": "any",
            "prompt_version": 1,
            "system_id": "test_system",
            "module": "test_module",
            "variables": {},
        },
        headers={"X-API-Key": "invalid-key"},
    )
    assert response.status_code == 401
    assert response.json()["error"] == "UNAUTHENTICATED"


def test_ssrf_to_cloud_metadata_is_denied() -> None:
    """Pen-test negative: gateway must not fetch instance metadata."""
    with pytest.raises(ProviderGatewayError) as exc:
        validate_upstream_url("https://169.254.169.254/latest/meta-data/")
    assert exc.value.code == "UPSTREAM_HOST_DENIED"


def test_short_evidence_encryption_key_is_production_error(monkeypatch) -> None:
    """Pen-test negative: weak at-rest key refused in production checks."""
    monkeypatch.setattr(settings, "jwt_secret_key", "j" * 64)
    monkeypatch.setattr(settings, "evidence_encryption_key", "too-short")
    errors, _warnings = validate_production_security()
    assert any("Evidence encryption key is too short" in e for e in errors)


def test_disabling_fail_closed_is_warned(monkeypatch) -> None:
    """Configuration negative: turning off fail-closed must surface a warning."""
    monkeypatch.setattr(settings, "jwt_secret_key", "j" * 64)
    monkeypatch.setattr(settings, "evidence_encryption_key", "e" * 32)
    monkeypatch.setattr(settings, "fail_closed_on_rai_unavailable", False)
    _errors, warnings = validate_production_security()
    assert any("fail-closed" in w.lower() for w in warnings)
