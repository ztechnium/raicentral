"""AI_SYSTEM_OWNER is scoped to the AI systems whose accountability names them."""

from __future__ import annotations

import uuid
from uuid import UUID

import pytest

from rai_gateway.core.principal import Principal
from rai_gateway.core.tenant_context import TenantContext
from rai_gateway.governance.domain import GovernanceRole, MembershipStatus
from rai_gateway.governance.service import GovernanceService
from rai_gateway.registry import ownership
from rai_gateway.registry.errors import NotFoundError
from rai_gateway.registry.service import RegistryService


@pytest.fixture()
def gov(db_session) -> GovernanceService:
    return GovernanceService(db_session)


@pytest.fixture()
def registry(db_session) -> RegistryService:
    return RegistryService(db_session)


def _system(registry: RegistryService):
    key = uuid.uuid4().hex[:8]
    return registry.create_ai_system(
        system_key=f"own-{key}", name=f"Owned {key}", created_by="tester"
    )


def _member(gov: GovernanceService, role: GovernanceRole) -> dict:
    return gov.create_membership(
        user_id=f"user-{role.value.lower()}-{uuid.uuid4().hex[:6]}",
        role=role.value,
        created_by="tester",
        status=MembershipStatus.ACTIVE.value,
    )


def _tenant(member: dict, *extra_roles: str, platform: tuple[str, ...] = ()):
    principal = Principal(
        user_id=member["user_id"],
        email=f"{member['user_id']}@example.com",
        session_id=None,
        platform_roles=platform,
    )
    return TenantContext(
        principal=principal,
        membership_ids=(UUID(member["id"]),),
        roles=(member["role"], *extra_roles),
        permissions=frozenset({"registry:read", "registry:write"}),
    )


def test_owner_sees_only_their_systems(db_session, gov, registry):
    owner = _member(gov, GovernanceRole.AI_SYSTEM_OWNER)
    mine, other = _system(registry), _system(registry)
    gov.upsert_accountability(
        mine.id,
        created_by="tester",
        ai_system_owner_membership_id=UUID(owner["id"]),
    )
    tenant = _tenant(owner)

    assert ownership.is_owner_scoped(tenant)
    assert ownership.scoped_system_ids(db_session, tenant) == {mine.id}
    ownership.assert_system_access(db_session, tenant, mine.id)
    with pytest.raises(NotFoundError):
        ownership.assert_system_access(db_session, tenant, other.id)


def test_owner_with_no_systems_sees_nothing(db_session, gov, registry):
    owner = _member(gov, GovernanceRole.AI_SYSTEM_OWNER)
    system = _system(registry)
    tenant = _tenant(owner)
    assert ownership.scoped_system_ids(db_session, tenant) == set()
    with pytest.raises(NotFoundError):
        ownership.assert_system_access(db_session, tenant, system.id)


def test_other_roles_are_not_scoped(db_session, gov, registry):
    admin = _member(gov, GovernanceRole.ORGANIZATION_ADMIN)
    system = _system(registry)
    tenant = _tenant(admin)
    assert not ownership.is_owner_scoped(tenant)
    assert ownership.scoped_system_ids(db_session, tenant) is None
    ownership.assert_system_access(db_session, tenant, system.id)


def test_owner_who_also_holds_another_role_is_not_scoped(db_session, gov):
    owner = _member(gov, GovernanceRole.AI_SYSTEM_OWNER)
    tenant = _tenant(owner, GovernanceRole.AUDITOR.value)
    assert not ownership.is_owner_scoped(tenant)


def test_platform_admin_is_never_scoped(db_session, gov):
    owner = _member(gov, GovernanceRole.AI_SYSTEM_OWNER)
    tenant = _tenant(owner, platform=("platform_admin",))
    assert not ownership.is_owner_scoped(tenant)


def test_claim_system_makes_creator_the_owner(db_session, gov, registry):
    owner = _member(gov, GovernanceRole.AI_SYSTEM_OWNER)
    created = _system(registry)
    tenant = _tenant(owner)

    ownership.claim_system(db_session, tenant, created.id)

    assert ownership.owned_system_ids(db_session, tenant) == {created.id}


def test_claim_system_ignores_unscoped_callers(db_session, gov, registry):
    admin = _member(gov, GovernanceRole.ORGANIZATION_ADMIN)
    created = _system(registry)
    ownership.claim_system(db_session, _tenant(admin), created.id)
    assert ownership.owned_system_ids(db_session, _tenant(admin)) == set()


# --- HTTP level: every scoped surface ---------------------------------------

from fastapi.testclient import TestClient  # noqa: E402

from rai_gateway.core.authorization import require_user  # noqa: E402
from rai_gateway.main import app  # noqa: E402


@pytest.fixture()
def http(db_session, test_client, monkeypatch):
    """Client whose caller is chosen per test through ``as_user``."""
    import rai_gateway.core.authorization as authorization

    # Mutations need a verified email; that is not what these tests exercise.
    monkeypatch.setattr(
        authorization, "is_email_verified_for_mutation", lambda *_: True
    )
    current: dict[str, Principal] = {}

    app.dependency_overrides[require_user] = lambda: current["p"]

    def as_user(member: dict, *, platform: tuple[str, ...] = ()) -> TestClient:
        current["p"] = Principal(
            user_id=member["user_id"],
            email=f"{member['user_id']}@example.com",
            session_id=None,
            platform_roles=platform,
        )
        return test_client

    try:
        yield as_user
    finally:
        app.dependency_overrides.pop(require_user, None)


@pytest.fixture()
def world(db_session, gov, registry):
    owner = _member(gov, GovernanceRole.AI_SYSTEM_OWNER)
    admin = _member(gov, GovernanceRole.ORGANIZATION_ADMIN)
    mine, other = _system(registry), _system(registry)
    gov.upsert_accountability(
        mine.id, created_by="tester", ai_system_owner_membership_id=UUID(owner["id"])
    )
    return {"owner": owner, "admin": admin, "mine": mine, "other": other}


def test_registry_http_scoping(http, world):
    owner, admin = world["owner"], world["admin"]
    mine, other = str(world["mine"].id), str(world["other"].id)

    client = http(owner)
    ids = {s["id"] for s in client.get("/v1/ai-systems").json()}
    assert ids == {mine}
    assert client.get(f"/v1/ai-systems/{mine}").status_code == 200
    assert client.get(f"/v1/ai-systems/{other}").status_code == 404
    assert (
        client.patch(f"/v1/ai-systems/{other}", json={"name": "x"}).status_code == 404
    )
    assert client.get(f"/v1/ai-systems/{other}/agents").status_code == 404

    client = http(admin)
    ids = {s["id"] for s in client.get("/v1/ai-systems").json()}
    assert {mine, other} <= ids


def test_reports_http_scoping(http, world):
    owner, admin = world["owner"], world["admin"]
    mine, other = str(world["mine"].id), str(world["other"].id)

    client = http(owner)
    assert client.get("/v1/reports/summary").status_code == 403
    assert client.get(f"/v1/reports/summary?ai_system_id={other}").status_code == 404
    assert client.get(f"/v1/reports/summary?ai_system_id={mine}").status_code == 200
    assert client.get(f"/v1/reports/ai-systems/{other}").status_code == 404
    assert client.get("/v1/reports/snapshots").status_code == 403

    assert http(admin).get("/v1/reports/summary").status_code == 200


def test_incidents_http_scoping(http, world):
    owner, admin = world["owner"], world["admin"]
    mine, other = str(world["mine"].id), str(world["other"].id)

    on_mine = http(admin).post(
        "/v1/incidents", json={"ai_system_id": mine, "title": "mine"}
    )
    on_other = http(admin).post(
        "/v1/incidents", json={"ai_system_id": other, "title": "other"}
    )
    assert on_mine.status_code == 200, on_mine.text
    assert on_other.status_code == 200, on_other.text
    mine_id, other_id = on_mine.json()["id"], on_other.json()["id"]

    client = http(owner)
    titles = {i["title"] for i in client.get("/v1/incidents").json()["items"]}
    assert titles == {"mine"}
    assert client.get(f"/v1/incidents?ai_system_id={other}").json()["items"] == []
    assert client.get(f"/v1/incidents/{mine_id}").status_code == 200
    assert client.get(f"/v1/incidents/{other_id}").status_code == 404
    assert client.get(f"/v1/incidents/{other_id}/history").status_code == 404
    # May report on an owned system, not on someone else's, and cannot manage.
    assert (
        client.post(
            "/v1/incidents", json={"ai_system_id": mine, "title": "n"}
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/v1/incidents", json={"ai_system_id": other, "title": "n"}
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/v1/incidents/{mine_id}/transition", json={"to_status": "TRIAGED"}
        ).status_code
        == 403
    )


def test_portfolio_http_scoping(http, world):
    owner, admin = world["owner"], world["admin"]
    mine = str(world["mine"].id)

    client = http(owner)
    inventory = client.get("/v1/portfolio/ai-systems").json()
    assert [i["ai_system_id"] for i in inventory["items"]] == [mine]
    assert inventory["count"] == 1
    for path in ("summary", "dashboard", "risk", "incidents", "attention", "export"):
        assert client.get(f"/v1/portfolio/{path}").status_code == 403, path

    assert http(admin).get("/v1/portfolio/summary").status_code == 200


def test_approvals_http_scoping(http, world):
    owner = world["owner"]
    client = http(owner)
    assert client.get("/v1/approval-requests").json() == []
    assert client.get(f"/v1/approval-requests/{uuid.uuid4()}").status_code == 404
