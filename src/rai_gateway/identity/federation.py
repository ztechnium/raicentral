"""Standards-based identity federation helpers (RAI-WP53).

OIDC is the primary protocol. SAML is supported *via standards* by configuring
the IdP to federate SAML apps into an OIDC application (Entra / Okta), not via
a native SAML SP in Core CE.
"""

from __future__ import annotations

import json
from typing import Any

from rai_gateway.governance.domain import GovernanceRole

# Canonical provider presets (tenant/app IDs filled by operators).
PROVIDER_PRESETS: dict[str, dict[str, Any]] = {
    "entra": {
        "id": "entra",
        "display_name": "Microsoft Entra ID",
        "protocol": "OIDC",
        "saml_via": "Federate SAML apps into an Entra OIDC app registration",
        "issuer_template": "https://login.microsoftonline.com/{tenant_id}/v2.0",
        "jwks_template": "https://login.microsoftonline.com/{tenant_id}/discovery/v2.0/keys",
        "authorization_endpoint_template": (
            "https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/authorize"
        ),
        "token_endpoint_template": (
            "https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/token"
        ),
        "default_email_claim": "preferred_username",
        "default_groups_claim": "groups",
        "notes": "Use OIDC app registration; map groups or app roles into ID token.",
    },
    "okta": {
        "id": "okta",
        "display_name": "Okta",
        "protocol": "OIDC",
        "saml_via": "Okta SAML apps can federate into an OIDC app / authorization server",
        "issuer_template": "https://{okta_domain}/oauth2/default",
        "jwks_template": "https://{okta_domain}/oauth2/default/v1/keys",
        "authorization_endpoint_template": (
            "https://{okta_domain}/oauth2/default/v1/authorize"
        ),
        "token_endpoint_template": "https://{okta_domain}/oauth2/default/v1/token",
        "default_email_claim": "email",
        "default_groups_claim": "groups",
        "notes": "Custom authorization servers use /oauth2/{authServerId} paths.",
    },
}


def list_provider_presets() -> list[dict[str, Any]]:
    return [dict(PROVIDER_PRESETS[k]) for k in sorted(PROVIDER_PRESETS)]


def resolve_provider_preset(
    provider: str, *, tenant_id: str | None = None, okta_domain: str | None = None
) -> dict[str, Any]:
    """Materialize Entra/Okta OIDC endpoints from a preset."""
    key = (provider or "").strip().lower()
    if key not in PROVIDER_PRESETS:
        raise ValueError(f"Unknown identity provider preset: {provider!r}")
    preset = dict(PROVIDER_PRESETS[key])
    if key == "entra":
        tid = (tenant_id or "").strip()
        if not tid:
            raise ValueError("tenant_id is required for Entra preset")
        for field in (
            "issuer_template",
            "jwks_template",
            "authorization_endpoint_template",
            "token_endpoint_template",
        ):
            preset[field.replace("_template", "")] = preset[field].format(tenant_id=tid)
    elif key == "okta":
        domain = (okta_domain or "").strip().rstrip("/")
        if domain.startswith("https://"):
            domain = domain[len("https://") :]
        if not domain:
            raise ValueError("okta_domain is required for Okta preset")
        for field in (
            "issuer_template",
            "jwks_template",
            "authorization_endpoint_template",
            "token_endpoint_template",
        ):
            preset[field.replace("_template", "")] = preset[field].format(
                okta_domain=domain
            )
    return preset


def extract_group_claims(
    claims: dict[str, Any], *, groups_claim: str = "groups"
) -> list[str]:
    """Extract IdP group/role identifiers from a verified token claims dict."""
    name = (groups_claim or "groups").strip() or "groups"
    raw = claims.get(name)
    if raw is None and name != "roles":
        raw = claims.get("roles")
    if raw is None:
        return []
    if isinstance(raw, str):
        return [raw] if raw.strip() else []
    if isinstance(raw, list):
        return [str(item).strip() for item in raw if str(item).strip()]
    return []


def parse_claim_role_map(raw: str | None) -> dict[str, str]:
    """Parse JSON object mapping IdP group → GovernanceRole value."""
    text = (raw or "").strip()
    if not text:
        return {}
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("OIDC claim role map must be a JSON object")
    allowed = {r.value for r in GovernanceRole}
    out: dict[str, str] = {}
    for group, role in data.items():
        g = str(group).strip()
        r = str(role).strip()
        if not g or not r:
            continue
        if r not in allowed:
            # Fail closed on invalid role targets — do not invent roles.
            raise ValueError(f"Unknown governance role in claim map: {r}")
        out[g] = r
    return out


def map_groups_to_roles(groups: list[str], *, role_map: dict[str, str]) -> list[str]:
    """Map IdP groups to governance roles; unknown groups are ignored."""
    mapped: list[str] = []
    seen: set[str] = set()
    for group in groups:
        role = role_map.get(group)
        if role and role not in seen:
            mapped.append(role)
            seen.add(role)
    return mapped


def extract_department_claim(
    claims: dict[str, Any], *, department_claim: str | None
) -> str | None:
    name = (department_claim or "").strip()
    if not name:
        return None
    value = claims.get(name)
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def federation_capabilities() -> dict[str, Any]:
    """Public description of CE federation capabilities (no secrets)."""
    return {
        "work_package": "RAI-WP53",
        "protocols": {
            "oidc": True,
            "saml_native_sp": False,
            "saml_via_oidc_federation": True,
        },
        "providers": list_provider_presets(),
        "features": {
            "roles": True,
            "departments": True,
            "custom_platform_permissions": True,
            "claim_to_role_mapping": True,
            "claim_to_department_mapping": True,
            "auto_provision_users": False,
        },
        "notes": (
            "Native SAML SP is not shipped in Core CE. Use Entra/Okta OIDC "
            "(optionally fed from SAML apps) with ADMIN_OIDC_* / product OIDC login."
        ),
    }
