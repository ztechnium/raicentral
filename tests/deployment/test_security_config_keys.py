"""Production startup refuses weak secrets for signing and encryption."""

from __future__ import annotations

from rai_gateway.core.config import settings
from rai_gateway.core.csrf import CSRFProtection
from rai_gateway.core.security_config import validate_production_security


def test_short_evidence_encryption_key_is_an_error(monkeypatch):
    monkeypatch.setattr(settings, "jwt_secret_key", "j" * 64)
    monkeypatch.setattr(settings, "evidence_encryption_key", "short-but-not-default")
    errors, _warnings = validate_production_security()
    assert any("Evidence encryption key is too short" in e for e in errors)


def test_32_char_evidence_key_passes_the_length_check(monkeypatch):
    monkeypatch.setattr(settings, "jwt_secret_key", "j" * 64)
    monkeypatch.setattr(settings, "evidence_encryption_key", "e" * 32)
    errors, _warnings = validate_production_security()
    assert not any("Evidence encryption key" in e for e in errors)


def test_short_jwt_secret_is_an_error(monkeypatch):
    monkeypatch.setattr(settings, "jwt_secret_key", "x" * 31)
    errors, _warnings = validate_production_security()
    assert any("Insecure JWT secret" in e for e in errors)


def test_csrf_tag_is_128_bits_and_verifies():
    token = CSRFProtection.generate_token()
    _random, tag = token.rsplit(".", 1)
    assert len(tag) == 32
    assert CSRFProtection.verify_token(token)
    assert not CSRFProtection.verify_token(
        token[:-1] + ("0" if token[-1] != "0" else "1")
    )


def test_default_cors_origin_is_not_a_wildcard():
    from rai_gateway.core.config import Settings

    assert (
        Settings.model_fields["cors_allowed_origins"].default == "http://localhost:3000"
    )
