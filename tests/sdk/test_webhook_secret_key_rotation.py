"""Rotating EVIDENCE_ENCRYPTION_KEY keeps stored webhook secrets readable."""

from __future__ import annotations

import pytest
from cryptography.fernet import InvalidToken

from rai_gateway.core.config import settings
from rai_gateway.sdk.webhooks import decrypt_webhook_secret, encrypt_webhook_secret

OLD_KEY = "short-old-key"
NEW_KEY = "n" * 48


def test_secret_from_the_old_key_decrypts_while_previous_is_set(monkeypatch):
    monkeypatch.setattr(settings, "evidence_encryption_key", OLD_KEY)
    monkeypatch.setattr(settings, "evidence_encryption_key_previous", None)
    stored = encrypt_webhook_secret("whsec_example")

    monkeypatch.setattr(settings, "evidence_encryption_key", NEW_KEY)
    monkeypatch.setattr(settings, "evidence_encryption_key_previous", OLD_KEY)
    assert decrypt_webhook_secret(stored) == "whsec_example"


def test_new_secrets_use_the_current_key(monkeypatch):
    monkeypatch.setattr(settings, "evidence_encryption_key", NEW_KEY)
    monkeypatch.setattr(settings, "evidence_encryption_key_previous", OLD_KEY)
    stored = encrypt_webhook_secret("whsec_new")

    # Readable with the current key alone, once the previous key is removed.
    monkeypatch.setattr(settings, "evidence_encryption_key_previous", None)
    assert decrypt_webhook_secret(stored) == "whsec_new"


def test_without_the_previous_key_old_secrets_do_not_decrypt(monkeypatch):
    monkeypatch.setattr(settings, "evidence_encryption_key", OLD_KEY)
    monkeypatch.setattr(settings, "evidence_encryption_key_previous", None)
    stored = encrypt_webhook_secret("whsec_example")

    monkeypatch.setattr(settings, "evidence_encryption_key", NEW_KEY)
    with pytest.raises(InvalidToken):
        decrypt_webhook_secret(stored)
