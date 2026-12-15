"""RAI-WP53: OIDC/Entra/Okta federation helpers, claim maps, fail-closed paths."""

from __future__ import annotations

import pytest

from rai_gateway.auth import service as auth_service
from rai_gateway.core.errors import ErrorCode, RaiException
from rai_gateway.governance.domain import GovernanceRole
from rai_gateway.identity.federation import (
    extract_group_claims,
    federation_capabilities,
    map_groups_to_roles,
    parse_claim_role_map,
    resolve_provider_preset,
)


def test_entra_and_okta_presets():
    entra = resolve_provider_preset("entra", tenant_id="contoso-tid")
    assert entra["issuer"].endswith("/contoso-tid/v2.0")
    assert "contoso-tid" in entra["jwks"]
    assert entra["protocol"] == "OIDC"
    assert "SAML" in entra["saml_via"] or "saml" in entra["saml_via"].lower()

    okta = resolve_provider_preset("okta", okta_domain="example.okta.com")
    assert okta["issuer"] == "https://example.okta.com/oauth2/default"
    assert okta["jwks"].endswith("/v1/keys")


def test_preset_requires_ids_negative():
    with pytest.raises(ValueError):
        resolve_provider_preset("entra")
    with pytest.raises(ValueError):
        resolve_provider_preset("okta")
    with pytest.raises(ValueError):
        resolve_provider_preset("unknown-idp")


def test_claim_role_map_and_unknown_group_ignored():
    role_map = parse_claim_role_map(
        '{"rai-officers":"RAI_OFFICER","auditors":"AUDITOR"}'
    )
    mapped = map_groups_to_roles(
        ["rai-officers", "unknown-group", "auditors"], role_map=role_map
    )
    assert mapped == [
        GovernanceRole.RAI_OFFICER.value,
        GovernanceRole.AUDITOR.value,
    ]


def test_invalid_role_in_map_fails_closed():
    with pytest.raises(ValueError):
        parse_claim_role_map('{"g1":"NOT_A_REAL_ROLE"}')


def test_extract_groups_from_claims():
    assert extract_group_claims({"groups": ["a", "b"]}) == ["a", "b"]
    assert extract_group_claims({"roles": ["x"]}, groups_claim="missing") == ["x"]
    assert extract_group_claims({}) == []


def test_federation_capabilities_no_native_saml_sp():
    caps = federation_capabilities()
    assert caps["protocols"]["oidc"] is True
    assert caps["protocols"]["saml_native_sp"] is False
    assert caps["protocols"]["saml_via_oidc_federation"] is True
    assert caps["features"]["auto_provision_users"] is False
    assert len(caps["providers"]) == 2


def test_oidc_login_unknown_user_denied(db_session, monkeypatch):
    class FakeClaims:
        email = "nobody@example.com"
        subject = "sub-1"
        issuer = "https://issuer.example"
        authentication_assurance = "oidc"
        acr = None
        amr = ("oidc",)

    class FakeVerifier:
        def verify_id_token(self, id_token: str):
            return FakeClaims()

    monkeypatch.setattr("rai_gateway.core.admin_oidc.AdminOidcVerifier", FakeVerifier)
    monkeypatch.setattr(
        "jwt.decode",
        lambda *args, **kwargs: {"email": "nobody@example.com", "groups": []},
    )
    with pytest.raises(RaiException) as exc:
        auth_service.login_with_oidc(db_session, id_token="header.payload.sig")
    assert exc.value.error_code == ErrorCode.UNAUTHENTICATED
