"""The first API sign-in works on a new database, before anyone opens the console."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from rai_gateway.core.config import settings
from rai_gateway.core.database import get_db
from rai_gateway.main import app
from rai_gateway.models.database import AdminCredential, UserAccount

PASSWORD = "Bootstrap-Pass-123!"


@pytest.fixture()
def client(db_session, monkeypatch):
    # A new address stands for a new database: no credential exists for it yet.
    email = f"bootstrap-{uuid.uuid4().hex[:8]}@example.com"
    monkeypatch.setattr(settings, "admin_bootstrap_email", email)
    monkeypatch.setattr(settings, "admin_bootstrap_password", PASSWORD)
    monkeypatch.setattr(settings, "admin_bootstrap_enabled", True)
    app.dependency_overrides[get_db] = lambda: db_session
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)
        db_session.rollback()
        db_session.query(AdminCredential).filter(
            AdminCredential.email == email
        ).delete()
        db_session.commit()


def _login(client, email, password=PASSWORD):
    return client.post("/v1/auth/login", json={"email": email, "password": password})


def _exists(db, email):
    return (
        db.query(AdminCredential).filter(AdminCredential.email == email).first()
        is not None
    )


def test_first_api_login_works_and_reaches_v1(client, db_session):
    response = _login(client, settings.admin_bootstrap_email)
    assert response.status_code == 200, response.text
    token = response.json()["access_token"]
    systems = client.get("/v1/ai-systems", headers={"Authorization": f"Bearer {token}"})
    assert systems.status_code == 200, systems.text


def test_wrong_password_is_refused(client):
    assert _login(client, settings.admin_bootstrap_email, "wrong").status_code == 401


def test_another_address_does_not_create_the_admin(client, db_session):
    assert _login(client, "someone@example.com").status_code == 401
    assert not _exists(db_session, settings.admin_bootstrap_email)


def test_nothing_is_created_when_bootstrap_is_disabled(client, db_session, monkeypatch):
    monkeypatch.setattr(settings, "admin_bootstrap_enabled", False)
    assert _login(client, settings.admin_bootstrap_email).status_code == 401
    assert not _exists(db_session, settings.admin_bootstrap_email)


def test_a_disabled_admin_is_not_recreated(client, db_session):
    email = settings.admin_bootstrap_email
    assert _login(client, email).status_code == 200
    db_session.query(AdminCredential).filter(AdminCredential.email == email).update(
        {"is_active": False}
    )
    db_session.commit()
    assert _login(client, email).status_code == 401
    assert db_session.query(UserAccount).filter_by(user_id="admin").count() == 1
