"""License endpoint, OWASP mapping and red-team run over HTTP."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from rai_gateway.core.authorization import require_user
from rai_gateway.core.config import settings
from rai_gateway.core.principal import Principal
from rai_gateway.extensions.domain import ExtensionKind, ExtensionManifest
from rai_gateway.extensions.registry import get_extension_registry
from rai_gateway.governance.domain import GovernanceRole
from rai_gateway.licensing.service import LicenseService
from rai_gateway.main import app
from rai_gateway.models.extensions import ExtensionEntitlement
from rai_gateway.models.message_interception import MessageInterceptionReceipt

EXT = "premium.test"
URL = f"/admin/api/extensions/{EXT}/license"


@pytest.fixture()
def extension(db_session, monkeypatch):
    registry = get_extension_registry()
    monkeypatch.setattr(registry, "_manifests", dict(registry._manifests))
    registry.register(
        ExtensionManifest(
            extension_id=EXT,
            version="1.0.0",
            display_name="Test",
            kind=ExtensionKind.PREMIUM,
        )
    )
    yield
    db_session.query(ExtensionEntitlement).filter_by(extension_id=EXT).delete()
    db_session.commit()


@pytest.fixture()
def platform_admin(client):
    app.dependency_overrides[require_user] = lambda: Principal(
        user_id="root", email="root@example.com", session_id=None,
        platform_roles=("admin",),
    )  # fmt: skip
    yield
    app.dependency_overrides.pop(require_user, None)


def _license(db_session, **changes) -> dict:
    now = datetime.now(timezone.utc)
    values = {
        "extension_id": EXT,
        "extension_version": "1.0.0",
        "valid_from": now - timedelta(days=1),
        "valid_to": now + timedelta(days=1),
        **changes,
    }
    return LicenseService(db_session).issue(**values).to_dict()


def test_license_needs_a_platform_admin(client, login, extension, db_session) -> None:
    body = _license(db_session)
    assert client.post(URL, json=body).status_code == 401
    member = login(GovernanceRole.AUDITOR)
    assert client.post(URL, json=body, headers=member).status_code == 403


def test_license_activates_and_expires(
    client, platform_admin, extension, db_session
) -> None:
    ok = client.post(URL, json=_license(db_session))
    assert ok.status_code == 200, ok.text
    assert ok.json()["license_status"] == "ACTIVE" and ok.json()["active"] is True

    # None of these may touch the license in place.
    tampered = {**_license(db_session), "valid_to": "2099-01-01T00:00:00+00:00"}
    bad = [
        tampered,
        {},
        _license(db_session, extension_version="2.0.0"),
        _license(db_session, extension_id="premium.other"),
        _license(db_session, tenant_id=uuid.uuid4()),
    ]
    for body in bad:
        assert client.post(URL, json=body).status_code == 400
    assert client.get(f"/admin/api/extensions/{EXT}").json()["active"] is True

    past = datetime.now(timezone.utc) - timedelta(hours=1)
    expired = client.post(URL, json=_license(db_session, valid_to=past)).json()
    assert expired["license_status"] == "EXPIRED" and expired["active"] is False


def test_production_refuses_the_development_key(
    client, platform_admin, extension, db_session, monkeypatch
) -> None:
    body = _license(db_session)
    monkeypatch.delenv("RAI_LICENSE_SIGNING_KEY", raising=False)
    monkeypatch.setattr(settings, "environment", "production")
    res = client.post(URL, json=body)
    assert res.status_code == 503
    assert res.json()["detail"]["error"] == "LICENSE_KEY_MISSING"


def test_owasp_mapping(client, login) -> None:
    url = "/v1/security/owasp-agentic"
    assert client.get(url).status_code == 401
    officer = login(GovernanceRole.INFORMATION_SECURITY_OFFICER)
    body = client.get(url, headers=officer).json()
    assert len(body["categories"]) == 10
    assert body["certification_claim"] is False
    assert (
        client.get(url, headers=login(GovernanceRole.FINANCIAL_OFFICER)).status_code
        == 403
    )


def test_redteam_run_passes_and_leaves_no_receipts(client, login, db_session) -> None:
    url = "/v1/security/policy-redteam/run"
    assert client.post(url).status_code == 401
    auditor = login(GovernanceRole.AUDITOR)
    assert client.post(url, headers=auditor).status_code == 403
    before = db_session.query(MessageInterceptionReceipt).count()
    admin = login(GovernanceRole.ORGANIZATION_ADMIN)
    body = client.post(url, headers=admin).json()
    assert body["passed"] is True and len(body["suites"]) == 2
    assert db_session.query(MessageInterceptionReceipt).count() == before
