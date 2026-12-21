"""Organization reset wipes org data but keeps the acting admin."""

from __future__ import annotations

from rai_gateway.governance.domain import GovernanceRole
from rai_gateway.governance.reset import reset_organization
from rai_gateway.governance.service import GovernanceService
from rai_gateway.models.database import RoleDefinition
from rai_gateway.models.governance import OrganizationMembership


def test_reset_clears_org_data_and_keeps_actor_admin(db_session, test_organization):
    svc = GovernanceService(db_session)
    svc.create_membership(
        user_id="other-user",
        role=GovernanceRole.RAI_OFFICER.value,
        created_by="tester",
    )
    tenant_id = db_session.query(OrganizationMembership).first().tenant_id

    summary = reset_organization(
        db_session, actor_user_id="admin-user", tenant_id=tenant_id
    )

    assert summary["status"] == "RESET"
    rows = db_session.query(OrganizationMembership).all()
    assert [(m.user_id, m.role) for m in rows] == [
        ("admin-user", GovernanceRole.ORGANIZATION_ADMIN.value)
    ]
    assert svc.get_governance_profile()["name"] == "Organization"
    assert db_session.query(RoleDefinition).count() > 0
