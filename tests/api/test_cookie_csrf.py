"""Cookie-authenticated mutations need the double-submit CSRF token."""

from __future__ import annotations

import uuid

import pytest

from rai_gateway.cli.admin import create_admin_user
from rai_gateway.core.config import settings
from rai_gateway.core.csrf import CSRFProtection

PASSWORD = "Correct-Horse-Battery-9"


@pytest.fixture()
def cookie_session(test_client, db_session, monkeypatch):
    monkeypatch.setattr(settings, "auth_set_cookies", True)
    monkeypatch.setattr(
        settings, "auth_cookie_secure", False
    )  # TestClient is plain http
    email = f"csrf-{uuid.uuid4().hex[:8]}@example.com"
    create_admin_user(
        db_session, email=email, password=PASSWORD, name="Csrf", role="admin"
    )
    login = test_client.post(
        "/v1/auth/login", json={"email": email, "password": PASSWORD}
    )
    assert login.status_code == 200, login.text  # login itself is exempt
    assert test_client.cookies.get(settings.auth_access_cookie_name)
    return test_client, login.json()["access_token"]


def _error(response) -> str | None:
    body = (
        response.json()
        if response.headers.get("content-type", "").startswith("application/json")
        else {}
    )
    detail = body.get("detail") if isinstance(body, dict) else None
    return detail.get("error") if isinstance(detail, dict) else None


def test_cookie_only_mutation_without_token_is_refused(cookie_session):
    client, _ = cookie_session
    response = client.post("/v1/auth/logout")
    assert response.status_code == 403
    assert _error(response) == "CSRF_TOKEN_MISSING"


def test_cookie_only_mutation_with_wrong_token_is_refused(cookie_session):
    client, _ = cookie_session
    response = client.post("/v1/auth/logout", headers={"X-CSRF-Token": "forged.0000"})
    assert response.status_code == 403
    assert _error(response) == "CSRF_TOKEN_INVALID"


def test_cookie_only_mutation_with_matching_token_passes(cookie_session):
    client, _ = cookie_session
    token = client.cookies.get(CSRFProtection.COOKIE_NAME)
    response = client.post("/v1/auth/logout", headers={"X-CSRF-Token": token})
    assert _error(response) is None
    assert response.status_code < 400, response.text


def test_bearer_requests_are_not_affected(cookie_session):
    client, access_token = cookie_session
    response = client.post(
        "/v1/auth/logout", headers={"Authorization": f"Bearer {access_token}"}
    )
    assert _error(response) is None
    assert response.status_code < 400, response.text


def test_safe_methods_are_not_affected(cookie_session):
    client, _ = cookie_session
    response = client.get("/v1/auth/me")
    assert _error(response) is None
