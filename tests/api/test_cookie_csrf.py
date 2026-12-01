"""CSRF protection for cookie-authenticated requests.

The check runs exactly where a session cookie is chosen as the credential. An
Authorization header, when present, is the only credential considered, so it can
never be used to skip the check while the cookie authenticates.
"""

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
    assert login.status_code == 200, login.text
    assert test_client.cookies.get(settings.auth_access_cookie_name)
    return test_client, login.json(), email


def _error(response) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return None
    detail = body.get("detail") if isinstance(body, dict) else None
    return detail.get("error") if isinstance(detail, dict) else None


def _csrf(client) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies.get(CSRFProtection.COOKIE_NAME)}


# --- access cookie --------------------------------------------------------------


def test_cookie_only_mutation_without_token_is_refused(cookie_session):
    client, _, _ = cookie_session
    response = client.post("/v1/auth/logout")
    assert response.status_code == 403
    assert _error(response) == "CSRF_TOKEN_MISSING"


def test_cookie_only_mutation_with_wrong_token_is_refused(cookie_session):
    client, _, _ = cookie_session
    response = client.post("/v1/auth/logout", headers={"X-CSRF-Token": "forged.0000"})
    assert response.status_code == 403
    assert _error(response) == "CSRF_TOKEN_INVALID"


def test_cookie_only_mutation_with_matching_token_passes(cookie_session):
    client, _, _ = cookie_session
    response = client.post("/v1/auth/logout", headers=_csrf(client))
    assert response.status_code == 200, response.text


def test_valid_bearer_header_authenticates_without_csrf(cookie_session):
    client, body, _ = cookie_session
    response = client.post(
        "/v1/auth/logout", headers={"Authorization": f"Bearer {body['access_token']}"}
    )
    assert response.status_code == 200, response.text


@pytest.mark.parametrize("header", ["Bearer not-a-token", "Basic dXNlcjpwYXNz", "x"])
def test_bogus_authorization_header_cannot_ride_on_the_cookie(cookie_session, header):
    client, _, _ = cookie_session
    response = client.post("/v1/auth/logout", headers={"Authorization": header})
    assert response.status_code in (401, 403), response.text
    assert response.status_code != 200


def test_safe_methods_need_no_token(cookie_session):
    client, _, _ = cookie_session
    response = client.get("/v1/auth/me")
    assert response.status_code == 200, response.text


# --- refresh ----------------------------------------------------------------------


def test_refresh_with_body_token_needs_no_csrf_even_with_the_cookie(cookie_session):
    # The console sends the refresh token in the body; in a same-origin deployment the
    # browser also attaches the rai_refresh cookie.
    client, body, _ = cookie_session
    response = client.post(
        "/v1/auth/refresh", json={"refresh_token": body["refresh_token"]}
    )
    assert response.status_code == 200, response.text


def test_refresh_by_cookie_alone_needs_the_token(cookie_session):
    client, _, _ = cookie_session
    response = client.post("/v1/auth/refresh")
    assert response.status_code == 403
    assert _error(response) == "CSRF_TOKEN_MISSING"
    response = client.post("/v1/auth/refresh", headers=_csrf(client))
    assert response.status_code == 200, response.text


# --- login endpoints are never cookie-authenticated ----------------------------------


def test_login_works_while_a_session_cookie_is_present(cookie_session):
    client, _, email = cookie_session
    again = client.post("/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert again.status_code == 200, again.text
    admin = client.post(
        "/admin/api/auth/login", json={"email": email, "password": PASSWORD}
    )
    assert _error(admin) is None
    assert admin.status_code != 403, admin.text
