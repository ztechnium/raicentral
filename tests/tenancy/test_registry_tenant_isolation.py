"""Each tenant sees only its own registry and what hangs off it."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, true
from sqlalchemy.orm import Session, aliased, joinedload, sessionmaker

from rai_gateway.core import tenant_scope as ts
from rai_gateway.core.config import settings
from rai_gateway.core.database import get_db
from rai_gateway.core.errors import RaiException
from rai_gateway.events.outbox import enqueue_outbox_event
from rai_gateway.governance.domain import GovernanceRole
from rai_gateway.identity.errors import AuthorityDeniedError
from rai_gateway.identity.resolver import RuntimeAuthorityResolver
from rai_gateway.main import app
from rai_gateway.models.database import UserAccount
from rai_gateway.models.governance import OrganizationMembership
from rai_gateway.models.productization import WebhookDelivery, WebhookEndpoint
from rai_gateway.models.registry import Agent, AISystem
from rai_gateway.tenancy.service import (
    create_tenant,
    ensure_default_tenant,
    export_tenant_summary,
    purge_tenant_record,
    set_tenant_status,
)


@pytest.fixture()
def factory(db_session):
    """New sessions on the test database, as each request gets its own."""
    return sessionmaker(bind=db_session.get_bind(), autoflush=False)


@pytest.fixture()
def tenants(client, login, db_session, factory, monkeypatch):
    """``{"a": headers, "b": headers}``: administrators of two tenants."""
    monkeypatch.setattr(settings, "tenancy_mode", "multi")
    default = ensure_default_tenant(db_session)
    other = create_tenant(db_session, slug=f"b-{uuid.uuid4().hex[:6]}", name="B")
    db_session.commit()
    result = {"a_id": default.id, "b_id": other.id}
    for key, tenant in (("a", default), ("b", other)):
        known = {row[0] for row in db_session.query(UserAccount.user_id)}
        headers = login(GovernanceRole.ORGANIZATION_ADMIN)
        (me,) = {row[0] for row in db_session.query(UserAccount.user_id)} - known
        db_session.query(OrganizationMembership).filter_by(user_id=me).update(
            {"tenant_id": tenant.id}
        )
        db_session.commit()
        result[key] = headers

    def per_request():
        session = factory()
        try:
            yield session
            session.commit()
        finally:
            session.close()

    app.dependency_overrides[get_db] = per_request
    return result


@pytest.fixture()
def http(tenants) -> TestClient:
    return TestClient(app)


def _create(http, headers, **extra) -> dict:
    key = f"sys-{uuid.uuid4().hex[:8]}"
    body = {"system_key": key, "name": key, **extra}
    res = http.post("/v1/ai-systems", json=body, headers=headers)
    assert res.status_code in (200, 201), res.text
    return res.json()


def _agent(http, headers, system_id) -> dict:
    key = f"agent-{uuid.uuid4().hex[:8]}"
    res = http.post(
        f"/v1/ai-systems/{system_id}/agents",
        json={"agent_key": key, "name": key},
        headers=headers,
    )
    assert res.status_code in (200, 201), res.text
    return res.json()


def _ids(res) -> set[str]:
    assert res.status_code == 200, res.text
    body = res.json()
    return {row["id"] for row in (body["items"] if isinstance(body, dict) else body)}


# --- over HTTP ---------------------------------------------------------------


def test_systems_and_agents_are_private(http, tenants):
    a, b = _create(http, tenants["a"]), _create(http, tenants["b"])
    agent = _agent(http, tenants["b"], b["id"])
    seen = _ids(http.get("/v1/ai-systems", headers=tenants["a"]))
    assert a["id"] in seen and b["id"] not in seen
    assert _ids(http.get("/v1/ai-systems", headers=tenants["b"])) == {b["id"]}

    system, member = f"/v1/ai-systems/{b['id']}", f"/v1/agents/{agent['id']}"
    for method, url, body in (
        ("GET", system, None),
        ("PATCH", system, {"name": "taken"}),
        ("GET", f"{system}/agents", None),
        ("POST", f"{system}/agents", {"agent_key": "x", "name": "x"}),
        ("GET", member, None),
        ("PATCH", member, {"name": "taken"}),
    ):
        res = http.request(method, url, json=body, headers=tenants["a"])
        assert res.status_code == 404, (method, url, res.text)
    assert http.get(system, headers=tenants["b"]).json()["name"] == b["name"]


def test_a_key_used_by_another_tenant_is_a_conflict(http, tenants):
    taken = _create(http, tenants["a"])
    body = {"system_key": taken["system_key"], "name": "x"}
    res = http.post("/v1/ai-systems", json=body, headers=tenants["b"])
    assert res.status_code == 409, res.text


def test_one_tenant_cannot_reset_the_installation(http, tenants):
    kept = _create(http, tenants["b"])
    name = http.get("/v1/organization/governance-profile", headers=tenants["a"]).json()[
        "name"
    ]
    body = {"confirmation": "DELETE ALL DATA", "organization_name": name}
    res = http.post("/v1/organization/reset", json=body, headers=tenants["a"])
    assert res.status_code == 403, res.text
    res = http.get(f"/v1/ai-systems/{kept['id']}", headers=tenants["b"])
    assert res.status_code == 200


def test_header_cannot_choose_a_foreign_tenant(http, tenants):
    headers = {**tenants["a"], "X-Tenant-ID": str(tenants["b_id"])}
    assert http.get("/v1/ai-systems", headers=headers).status_code == 403


def test_organization_guardrails_are_per_tenant(http, tenants):
    url = "/v1/guardrails/templates"
    template = http.get(url, headers=tenants["a"]).json()["items"][0]["key"]

    def mode(who):
        items = http.get(url, headers=tenants[who]).json()["items"]
        return next(i["configuration"]["mode"] for i in items if i["key"] == template)

    for who, wanted in (("b", "ENFORCE"), ("a", "OBSERVE")):
        res = http.put(
            f"{url}/{template}/configuration",
            json={"mode": wanted},
            headers=tenants[who],
        )
        assert res.status_code == 200, res.text
    assert (mode("a"), mode("b")) == ("OBSERVE", "ENFORCE")
    foreign = _create(http, tenants["b"])["id"]
    res = http.put(
        f"{url}/{template}/configuration",
        json={"mode": "OFF", "ai_system_id": foreign},
        headers=tenants["a"],
    )
    assert res.status_code in (403, 404), res.text


def test_own_catalog_is_private_and_names_can_repeat(http, tenants):
    body = {"tool_key": f"t-{uuid.uuid4().hex[:6]}", "name": "T", "action_type": "READ"}
    ids = {}
    for who in ("a", "b"):
        res = http.post("/v1/registry/tools", json=body, headers=tenants[who])
        assert res.status_code in (200, 201), res.text
        ids[who] = res.json()["id"]
    seen = _ids(http.get("/v1/registry/tools", headers=tenants["b"]))
    assert ids["b"] in seen and ids["a"] not in seen


# --- the session filter ------------------------------------------------------


@pytest.fixture()
def scoped(factory, tenants):
    opened: list[Session] = []

    def _open(tenant_id) -> Session:
        session = factory()
        ts.set_scope(session, ts.scope_for_tenant(session, tenant_id))
        opened.append(session)
        return session

    yield _open
    for session in opened:
        session.close()


def test_every_kind_of_query_is_filtered(http, tenants, scoped):
    a, b = _create(http, tenants["a"]), _create(http, tenants["b"])
    agent = uuid.UUID(_agent(http, tenants["a"], a["id"])["id"])
    a_id, b_id = uuid.UUID(a["id"]), uuid.UUID(b["id"])
    db = scoped(tenants["b_id"])
    assert db.get(AISystem, a_id) is None
    assert db.get(AISystem, b_id) is not None
    assert db.get(Agent, agent) is None
    assert db.query(AISystem.id).all() == [(b_id,)]
    assert db.query(AISystem).count() == 1
    assert db.query(func.count(AISystem.id)).scalar() == 1
    assert db.execute(select(aliased(AISystem).name)).all() == [(b["name"],)]
    joined = db.query(Agent.id).join(AISystem, Agent.ai_system_id == AISystem.id)
    assert joined.all() == []
    inner = db.query(OrganizationMembership.id).filter(
        select(AISystem.id).where(AISystem.id == a_id).exists()
    )
    assert inner.all() == []
    eager = db.query(OrganizationMembership.id, Agent).join(Agent, true())
    assert eager.options(joinedload(Agent.ai_system)).all() == []
    a_db = scoped(tenants["a_id"])
    loaded = a_db.query(Agent).options(joinedload(Agent.ai_system)).all()
    assert agent in {row.id for row in loaded}
    assert b_id not in {row.ai_system.id for row in loaded}
    changed = db.query(AISystem).filter(AISystem.id == a_id).update({"name": "x"})
    deleted = db.query(Agent).filter(Agent.id == agent).delete()
    assert (changed, deleted) == (0, 0)


def test_links_to_foreign_rows_are_refused(http, tenants, scoped):
    a = _create(http, tenants["a"])
    db = scoped(tenants["b_id"])
    db.add(Agent(agent_key="x", name="x", ai_system_id=a["id"], created_by="t"))
    with pytest.raises(RaiException):
        db.flush()


def test_rows_without_a_tenant_belong_to_the_default_one(
    tenants, scoped, factory, db_session
):
    row = AISystem(system_key=f"old-{uuid.uuid4().hex}", name="old", created_by="t")
    db_session.add(row)
    db_session.commit()
    assert row.tenant_id is None
    assert scoped(tenants["a_id"]).get(AISystem, row.id) is not None
    assert scoped(tenants["b_id"]).get(AISystem, row.id) is None
    nobody = factory()
    ts.set_scope(nobody, ts.TenantScope(None))
    assert nobody.query(AISystem).count() == 0
    nobody.add(AISystem(system_key="n", name="n", created_by="t"))
    with pytest.raises(RaiException):
        nobody.flush()
    nobody.close()


def test_single_mode_never_filters(db_session, monkeypatch):
    monkeypatch.setattr(settings, "tenancy_mode", "single")
    assert ts.scope_for_tenant(db_session, uuid.uuid4()) is None
    assert ts.tenant_scopes(db_session) == [None]


def test_every_table_is_owned_or_installation_wide():
    tables = set(ts._tables())
    owned = set(ts.ownership_links())
    assert tables - owned - ts.INSTALLATION_TABLES == set()
    assert ts.INSTALLATION_TABLES <= tables


# --- agents and workers ------------------------------------------------------


def test_agent_credential_limits_the_session(
    http, tenants, factory, runtime_stack, db_session
):
    system = runtime_stack["system"]
    system.tenant_id = tenants["b_id"]
    db_session.commit()
    foreign = _create(http, tenants["a"])
    db = factory()
    try:
        RuntimeAuthorityResolver(db).resolve_from_credential(
            runtime_stack["credential_secret"]
        )
        assert ts.current_scope(db).tenant_id == tenants["b_id"]
        assert db.get(AISystem, uuid.UUID(foreign["id"])) is None
    finally:
        db.close()
    other = factory()
    ts.set_scope(other, ts.scope_for_tenant(other, tenants["a_id"]))
    with pytest.raises(AuthorityDeniedError):
        RuntimeAuthorityResolver(other).resolve_from_credential(
            runtime_stack["credential_secret"]
        )
    other.close()


def test_events_reach_only_the_webhooks_of_their_tenant(tenants, db_session):
    from rai_gateway.workers.runtime_events import process_outbox_to_webhooks

    hooks = {}
    for who in ("a", "b"):
        hooks[who] = WebhookEndpoint(
            tenant_id=tenants[f"{who}_id"],
            name=who,
            url="https://hooks.invalid/x",
            event_types=["approval.expired"],
            secret_hash="x",
            secret_prefix="x",
            created_by="t",
        )
        db_session.add(hooks[who])
    db_session.commit()
    enqueue_outbox_event(
        db_session,
        event_type="approval.expired",
        aggregate_type="approval",
        aggregate_id=uuid.uuid4(),
        payload={},
        tenant_id=tenants["b_id"],
    )
    db_session.commit()
    # Other tests leave older events in the queue.
    process_outbox_to_webhooks(db_session, limit=100_000)
    reached = {
        row.endpoint_id
        for row in db_session.query(WebhookDelivery).filter(
            WebhookDelivery.endpoint_id.in_([h.id for h in hooks.values()])
        )
    }
    assert reached == {hooks["b"].id}


def test_purge_refuses_while_the_tenant_owns_systems(http, tenants, db_session):
    _create(http, tenants["b"])
    summary = export_tenant_summary(db_session, tenants["b_id"])
    assert summary["resource_counts"]["ai_systems"] == 1
    set_tenant_status(db_session, tenants["b_id"], "OFFBOARDING")
    with pytest.raises(RaiException) as refused:
        purge_tenant_record(db_session, tenants["b_id"])
    assert "still owns" in refused.value.message
    db_session.rollback()
