"""HTTP client and user login for tests that call the API."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from rai_gateway.auth.passwords import hash_password
from rai_gateway.core.database import get_db
from rai_gateway.governance.domain import GovernanceRole, MembershipStatus
from rai_gateway.main import app
from rai_gateway.models.database import AdminCredential, UserAccount
from rai_gateway.models.governance import OrganizationMembership
from rai_gateway.services.admin_console import _ensure_default_rbac_seed


@pytest.fixture()
def client(db_session):
    app.dependency_overrides[get_db] = lambda: db_session
    yield TestClient(app)
    app.dependency_overrides.pop(get_db, None)


@pytest.fixture()
def login(db_session, test_organization, client):
    _ensure_default_rbac_seed(db_session)

    def _login(role: GovernanceRole) -> dict[str, str]:
        user_id = f"user-{uuid.uuid4().hex[:8]}"
        email = f"{user_id}@example.com"
        db_session.add(
            UserAccount(
                user_id=user_id,
                email=email,
                name="G",
                status="active",
                email_verified_at=datetime.now(timezone.utc),
            )
        )
        db_session.flush()
        db_session.add(
            AdminCredential(
                email=email,
                user_id=user_id,
                password_hash=hash_password("SecurePass123!"),
                is_active=True,
            )
        )
        db_session.add(
            OrganizationMembership(
                user_id=user_id,
                role=role.value,
                status=MembershipStatus.ACTIVE.value,
                created_by=user_id,
            )
        )
        db_session.commit()
        res = client.post(
            "/v1/auth/login", json={"email": email, "password": "SecurePass123!"}
        )
        assert res.status_code == 200, res.text
        return {"Authorization": f"Bearer {res.json()['access_token']}"}

    return _login
