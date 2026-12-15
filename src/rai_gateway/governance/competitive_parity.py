"""Competitive parity benchmark catalog (RAI-WP65).

Representative free/OSS capability comparison against 12 named competitors.
Never asserts full product parity. ``parity_claim`` is always False.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

# Forbidden marketing / unsupported claim substrings (case-insensitive).
FORBIDDEN_CLAIM_PHRASES: tuple[str, ...] = (
    "full feature parity",
    "complete parity",
    "feature-complete vs",
    "we beat",
    "guaranteed compliance",
    "certified against",
)

CapabilityStatus = str  # PRESENT | PARTIAL | GAP | NOT_APPLICABLE

CATEGORIES: tuple[dict[str, str], ...] = (
    {
        "id": "routing_fallback",
        "name": "Routing and fallback",
        "wp": "RAI-WP19",
    },
    {
        "id": "response_caching",
        "name": "Response caching",
        "wp": "RAI-WP21",
    },
    {
        "id": "programmable_guardrails",
        "name": "Programmable guardrails",
        "wp": "RAI-WP23",
    },
    {
        "id": "mcp_gateway",
        "name": "MCP gateway",
        "wp": "RAI-WP24",
    },
    {
        "id": "finops",
        "name": "FinOps cost attribution",
        "wp": "RAI-WP25",
    },
    {
        "id": "framework_integrations",
        "name": "Framework integrations",
        "wp": "RAI-WP26",
    },
    {
        "id": "evaluation_dimensions",
        "name": "Evaluation dimensions",
        "wp": "RAI-WP31",
    },
    {
        "id": "compliance_reports",
        "name": "Compliance reports",
        "wp": "RAI-WP37",
    },
    {
        "id": "runtime_sandbox",
        "name": "Runtime sandbox and peer trust",
        "wp": "RAI-WP64",
    },
)

# Exactly 12 named competitors (canonical for RAI-WP65).
COMPETITORS: tuple[dict[str, Any], ...] = (
    {
        "id": "litellm",
        "name": "LiteLLM",
        "homepage": "https://github.com/BerriAI/litellm",
        "license": "MIT (OSS); Enterprise directory separately licensed",
        "edition_focus": "OSS self-hosted gateway",
        "notes": "Strong unified API, virtual keys, budgets, fallbacks.",
    },
    {
        "id": "portkey",
        "name": "Portkey",
        "homepage": "https://github.com/Portkey-AI/gateway",
        "license": "MIT gateway core; hosted/hybrid control plane commercial",
        "edition_focus": "OSS gateway + managed control plane",
        "notes": "Routing, caching, guardrails; control plane often hosted.",
    },
    {
        "id": "helicone",
        "name": "Helicone",
        "homepage": "https://github.com/Helicone/helicone",
        "license": "Apache-2.0 (OSS); cloud free tier available",
        "edition_focus": "OSS/cloud observability proxy",
        "notes": "Logging, caching, limited budgets on free/OSS surface.",
    },
    {
        "id": "langfuse",
        "name": "Langfuse",
        "homepage": "https://github.com/langfuse/langfuse",
        "license": "MIT core; cloud tiers + Teams add-ons commercial",
        "edition_focus": "OSS observability and evals",
        "notes": "Tracing, prompts, evals; gateway features evolving.",
    },
    {
        "id": "openrouter",
        "name": "OpenRouter",
        "homepage": "https://openrouter.ai",
        "license": "Hosted service (not self-hosted OSS product)",
        "edition_focus": "Hosted multi-provider router",
        "notes": "Free-tier usage limits; not a governance control plane.",
    },
    {
        "id": "bifrost",
        "name": "Bifrost",
        "homepage": "https://github.com/maximhq/bifrost",
        "license": "Apache-2.0 (OSS); some guardrails paid",
        "edition_focus": "OSS AI gateway",
        "notes": "Retries, fallbacks, caching, virtual keys.",
    },
    {
        "id": "nemo_guardrails",
        "name": "NVIDIA NeMo Guardrails",
        "homepage": "https://github.com/NVIDIA/NeMo-Guardrails",
        "license": "Apache-2.0",
        "edition_focus": "OSS programmable guardrails",
        "notes": "Colang rails; not a full runtime AI governance platform.",
    },
    {
        "id": "guardrails_ai",
        "name": "Guardrails AI",
        "homepage": "https://github.com/guardrails-ai/guardrails",
        "license": "Apache-2.0",
        "edition_focus": "OSS validators / rails",
        "notes": "Input/output validators; no CE-style identity/policy plane.",
    },
    {
        "id": "promptfoo",
        "name": "Promptfoo",
        "homepage": "https://github.com/promptfoo/promptfoo",
        "license": "MIT",
        "edition_focus": "OSS evals and red-team",
        "notes": "Strong eval/redteam CLI; not a runtime enforcement gateway.",
    },
    {
        "id": "arize_phoenix",
        "name": "Arize Phoenix",
        "homepage": "https://github.com/Arize-ai/phoenix",
        "license": "Elastic License 2.0 (source-available; check distribution terms)",
        "edition_focus": "OSS/source-available observability",
        "notes": "Tracing and evals; licensing differs from Apache/MIT.",
    },
    {
        "id": "cloudflare_ai_gateway",
        "name": "Cloudflare AI Gateway",
        "homepage": "https://developers.cloudflare.com/ai-gateway/",
        "license": "Hosted Cloudflare service (free tier available)",
        "edition_focus": "Hosted gateway edge",
        "notes": "Caching, rate limits, analytics; not self-hosted CE.",
    },
    {
        "id": "kong_ai_gateway",
        "name": "Kong AI Gateway",
        "homepage": "https://docs.konghq.com/gateway/latest/ai-gateway/",
        "license": "Apache-2.0 Kong Gateway core; enterprise plugins commercial",
        "edition_focus": "API gateway with AI plugins",
        "notes": "LLM traffic policies; governance depth varies by edition.",
    },
)

assert len(COMPETITORS) == 12

# RaiCentral CE evidence-backed row (modules delivered in Core).
RAICENTRAL_CAPABILITIES: dict[str, dict[str, str]] = {
    "routing_fallback": {
        "status": "PRESENT",
        "evidence": "RAI-WP19 provider gateway routing/fallback",
    },
    "response_caching": {
        "status": "PRESENT",
        "evidence": "RAI-WP21 gateway response cache",
    },
    "programmable_guardrails": {
        "status": "PRESENT",
        "evidence": "RAI-WP23 local programmable guardrails",
    },
    "mcp_gateway": {
        "status": "PRESENT",
        "evidence": "RAI-WP24 MCP gateway enhancement",
    },
    "finops": {
        "status": "PRESENT",
        "evidence": "RAI-WP25 FinOps cost attribution",
    },
    "framework_integrations": {
        "status": "PRESENT",
        "evidence": "RAI-WP26 native framework integrations + ACS",
    },
    "evaluation_dimensions": {
        "status": "PRESENT",
        "evidence": "RAI-WP31 six-dimensional evaluation",
    },
    "compliance_reports": {
        "status": "PARTIAL",
        "evidence": "RAI-WP37 illustrative mappings; certification_claim false",
    },
    "runtime_sandbox": {
        "status": "PRESENT",
        "evidence": "RAI-WP64 sandbox profiles/sessions + peer trust",
    },
}

# Representative free/OSS competitor cells (not live scraped; review periodically).
# Status meaning: PRESENT = clearly available in free/OSS surface for that category;
# PARTIAL = limited / paid-gated / adjacent; GAP = not a focus; NOT_APPLICABLE = wrong product class.
_COMPETITOR_MATRIX: dict[str, dict[str, dict[str, str]]] = {
    "litellm": {
        "routing_fallback": {
            "status": "PRESENT",
            "note": "Fallbacks/load balancing in OSS proxy",
        },
        "response_caching": {"status": "PRESENT", "note": "Response caching supported"},
        "programmable_guardrails": {
            "status": "PARTIAL",
            "note": "Some guardrail providers; advanced often Enterprise",
        },
        "mcp_gateway": {
            "status": "PARTIAL",
            "note": "Tool/MCP-adjacent; not CE MCP governance",
        },
        "finops": {"status": "PRESENT", "note": "Virtual keys and budgets in OSS"},
        "framework_integrations": {
            "status": "PARTIAL",
            "note": "SDK/proxy integration; not ACS adapters",
        },
        "evaluation_dimensions": {
            "status": "GAP",
            "note": "Not an evaluation suite product",
        },
        "compliance_reports": {
            "status": "GAP",
            "note": "No compliance framework registry",
        },
        "runtime_sandbox": {
            "status": "GAP",
            "note": "No runtime sandbox/peer trust plane",
        },
    },
    "portkey": {
        "routing_fallback": {
            "status": "PRESENT",
            "note": "Retries/fallbacks/load balancing",
        },
        "response_caching": {"status": "PRESENT", "note": "Caching in gateway"},
        "programmable_guardrails": {
            "status": "PRESENT",
            "note": "Guardrails on request path",
        },
        "mcp_gateway": {"status": "GAP", "note": "Not CE MCP governance"},
        "finops": {"status": "PARTIAL", "note": "Budgets often plan-gated"},
        "framework_integrations": {"status": "PARTIAL", "note": "SDK/gateway hooks"},
        "evaluation_dimensions": {
            "status": "GAP",
            "note": "Observability logs ≠ 6D evals",
        },
        "compliance_reports": {
            "status": "GAP",
            "note": "Audit logs ≠ framework reports",
        },
        "runtime_sandbox": {"status": "GAP", "note": "No peer-trust sandbox module"},
    },
    "helicone": {
        "routing_fallback": {
            "status": "PARTIAL",
            "note": "Proxy routing; limited governance",
        },
        "response_caching": {"status": "PRESENT", "note": "Caching features"},
        "programmable_guardrails": {"status": "GAP", "note": "Not a guardrails engine"},
        "mcp_gateway": {"status": "GAP", "note": "N/A"},
        "finops": {"status": "PARTIAL", "note": "Cost visibility; weak enforcement"},
        "framework_integrations": {
            "status": "PARTIAL",
            "note": "One-line proxy integrations",
        },
        "evaluation_dimensions": {"status": "GAP", "note": "Logging focus"},
        "compliance_reports": {"status": "GAP", "note": "No control-framework reports"},
        "runtime_sandbox": {"status": "GAP", "note": "N/A"},
    },
    "langfuse": {
        "routing_fallback": {
            "status": "PARTIAL",
            "note": "AI Gateway evolving; not full LiteLLM parity",
        },
        "response_caching": {
            "status": "GAP",
            "note": "Gateway caching generally absent",
        },
        "programmable_guardrails": {
            "status": "PARTIAL",
            "note": "Gateway guardrail patterns",
        },
        "mcp_gateway": {"status": "GAP", "note": "N/A"},
        "finops": {"status": "PARTIAL", "note": "Cost on traces; limited chargeback"},
        "framework_integrations": {
            "status": "PRESENT",
            "note": "Broad SDK/instrumentation",
        },
        "evaluation_dimensions": {"status": "PRESENT", "note": "Evals and annotation"},
        "compliance_reports": {"status": "GAP", "note": "Not a compliance registry"},
        "runtime_sandbox": {"status": "GAP", "note": "N/A"},
    },
    "openrouter": {
        "routing_fallback": {"status": "PRESENT", "note": "Hosted provider failover"},
        "response_caching": {
            "status": "PARTIAL",
            "note": "Hosted caching options vary",
        },
        "programmable_guardrails": {"status": "GAP", "note": "Not a rails product"},
        "mcp_gateway": {"status": "GAP", "note": "N/A"},
        "finops": {"status": "PARTIAL", "note": "Spend by key; hosted metering"},
        "framework_integrations": {
            "status": "PARTIAL",
            "note": "OpenAI-compatible clients",
        },
        "evaluation_dimensions": {"status": "GAP", "note": "N/A"},
        "compliance_reports": {"status": "GAP", "note": "N/A"},
        "runtime_sandbox": {"status": "GAP", "note": "N/A"},
    },
    "bifrost": {
        "routing_fallback": {"status": "PRESENT", "note": "OSS retries/fallbacks"},
        "response_caching": {"status": "PRESENT", "note": "Caching in OSS"},
        "programmable_guardrails": {
            "status": "PARTIAL",
            "note": "Guardrails often paid",
        },
        "mcp_gateway": {"status": "GAP", "note": "N/A"},
        "finops": {"status": "PARTIAL", "note": "Virtual keys/budgets"},
        "framework_integrations": {
            "status": "PARTIAL",
            "note": "Gateway client patterns",
        },
        "evaluation_dimensions": {"status": "GAP", "note": "N/A"},
        "compliance_reports": {"status": "GAP", "note": "N/A"},
        "runtime_sandbox": {"status": "GAP", "note": "N/A"},
    },
    "nemo_guardrails": {
        "routing_fallback": {"status": "NOT_APPLICABLE", "note": "Not a gateway"},
        "response_caching": {"status": "NOT_APPLICABLE", "note": "Not a gateway"},
        "programmable_guardrails": {"status": "PRESENT", "note": "Core product"},
        "mcp_gateway": {"status": "GAP", "note": "N/A"},
        "finops": {"status": "NOT_APPLICABLE", "note": "N/A"},
        "framework_integrations": {
            "status": "PARTIAL",
            "note": "Integrates with LLM apps",
        },
        "evaluation_dimensions": {"status": "GAP", "note": "Not 6D eval suite"},
        "compliance_reports": {"status": "GAP", "note": "N/A"},
        "runtime_sandbox": {"status": "PARTIAL", "note": "Dialogue rails ≠ peer trust"},
    },
    "guardrails_ai": {
        "routing_fallback": {"status": "NOT_APPLICABLE", "note": "Not a gateway"},
        "response_caching": {"status": "NOT_APPLICABLE", "note": "Not a gateway"},
        "programmable_guardrails": {"status": "PRESENT", "note": "Validators/rails"},
        "mcp_gateway": {"status": "GAP", "note": "N/A"},
        "finops": {"status": "NOT_APPLICABLE", "note": "N/A"},
        "framework_integrations": {"status": "PARTIAL", "note": "Library integrations"},
        "evaluation_dimensions": {"status": "GAP", "note": "N/A"},
        "compliance_reports": {"status": "GAP", "note": "N/A"},
        "runtime_sandbox": {"status": "GAP", "note": "N/A"},
    },
    "promptfoo": {
        "routing_fallback": {"status": "NOT_APPLICABLE", "note": "Not a gateway"},
        "response_caching": {"status": "NOT_APPLICABLE", "note": "N/A"},
        "programmable_guardrails": {
            "status": "PARTIAL",
            "note": "Red-team/policy tests, not runtime rails",
        },
        "mcp_gateway": {"status": "GAP", "note": "N/A"},
        "finops": {"status": "NOT_APPLICABLE", "note": "N/A"},
        "framework_integrations": {
            "status": "PARTIAL",
            "note": "CLI/provider adapters",
        },
        "evaluation_dimensions": {"status": "PRESENT", "note": "Evals/redteam focus"},
        "compliance_reports": {"status": "GAP", "note": "N/A"},
        "runtime_sandbox": {"status": "GAP", "note": "N/A"},
    },
    "arize_phoenix": {
        "routing_fallback": {"status": "NOT_APPLICABLE", "note": "Not a gateway"},
        "response_caching": {"status": "NOT_APPLICABLE", "note": "N/A"},
        "programmable_guardrails": {"status": "GAP", "note": "Observability focus"},
        "mcp_gateway": {"status": "GAP", "note": "N/A"},
        "finops": {"status": "PARTIAL", "note": "Cost on traces"},
        "framework_integrations": {"status": "PRESENT", "note": "Instrumentation"},
        "evaluation_dimensions": {"status": "PRESENT", "note": "Evals/observability"},
        "compliance_reports": {"status": "GAP", "note": "N/A"},
        "runtime_sandbox": {"status": "GAP", "note": "N/A"},
    },
    "cloudflare_ai_gateway": {
        "routing_fallback": {
            "status": "PRESENT",
            "note": "Hosted fallbacks/rate limits",
        },
        "response_caching": {"status": "PRESENT", "note": "Edge caching"},
        "programmable_guardrails": {
            "status": "PARTIAL",
            "note": "Limited edge policies",
        },
        "mcp_gateway": {"status": "GAP", "note": "N/A"},
        "finops": {"status": "PARTIAL", "note": "Analytics/spend views"},
        "framework_integrations": {"status": "PARTIAL", "note": "HTTP proxy clients"},
        "evaluation_dimensions": {"status": "GAP", "note": "N/A"},
        "compliance_reports": {"status": "GAP", "note": "N/A"},
        "runtime_sandbox": {"status": "GAP", "note": "N/A"},
    },
    "kong_ai_gateway": {
        "routing_fallback": {"status": "PRESENT", "note": "Gateway load balancing"},
        "response_caching": {"status": "PARTIAL", "note": "Depends on plugins/edition"},
        "programmable_guardrails": {
            "status": "PARTIAL",
            "note": "AI plugins; depth often enterprise",
        },
        "mcp_gateway": {"status": "GAP", "note": "Not CE MCP governance"},
        "finops": {"status": "PARTIAL", "note": "API analytics; not AI FinOps CE"},
        "framework_integrations": {"status": "PARTIAL", "note": "API gateway patterns"},
        "evaluation_dimensions": {"status": "GAP", "note": "N/A"},
        "compliance_reports": {"status": "GAP", "note": "N/A"},
        "runtime_sandbox": {"status": "GAP", "note": "N/A"},
    },
}

_GAPS_SUMMARY: tuple[str, ...] = (
    "RaiCentral CE is a self-hosted runtime governance control plane; gateways like "
    "LiteLLM/Portkey/Bifrost are stronger as pure multi-provider proxies and should "
    "not be described as equivalent products.",
    "Observability/eval tools (Langfuse, Phoenix, Promptfoo) excel at traces and "
    "evals but do not replace identity-bound pre-execution enforcement.",
    "Guardrails libraries (NeMo Guardrails, Guardrails AI) provide rails/validators "
    "without CE registry, policy library, approvals, or FinOps.",
    "Hosted services (OpenRouter, Cloudflare AI Gateway) are not drop-in CE "
    "replacements for self-hosted governance.",
    "Compliance reports in CE are illustrative (certification_claim false); no "
    "competitor cell authorizes a certification or 'full parity' marketing claim.",
)


def _scan_forbidden_claims(text: str) -> list[str]:
    lowered = (text or "").lower()
    return [p for p in FORBIDDEN_CLAIM_PHRASES if p in lowered]


def validate_catalog(catalog: dict[str, Any] | None = None) -> list[str]:
    """Return validation errors (empty means OK). Includes negative claim checks."""
    data = catalog if catalog is not None else build_competitive_parity_report()
    errors: list[str] = []

    competitors = data.get("competitors") or []
    if len(competitors) != 12:
        errors.append(f"Expected 12 competitors, found {len(competitors)}")

    categories = data.get("categories") or []
    cat_ids = {c["id"] for c in categories}
    if len(cat_ids) != len(CATEGORIES):
        errors.append("Category count mismatch")

    if data.get("parity_claim") is not False:
        errors.append("parity_claim must be False")

    for c in competitors:
        if not (c.get("license") or "").strip():
            errors.append(f"Missing license for competitor {c.get('id')}")
        caps = c.get("capabilities") or {}
        missing = cat_ids - set(caps.keys())
        if missing:
            errors.append(
                f"Competitor {c.get('id')} missing categories: {sorted(missing)}"
            )
        for phrase in _scan_forbidden_claims(str(c.get("notes") or "")):
            errors.append(
                f"Forbidden claim in competitor notes ({c.get('id')}): {phrase}"
            )
        for cell in caps.values():
            for phrase in _scan_forbidden_claims(str(cell.get("note") or "")):
                errors.append(
                    f"Forbidden claim in capability note ({c.get('id')}): {phrase}"
                )

    rc = data.get("raicentral") or {}
    if rc.get("parity_claim") is not False:
        errors.append("raicentral.parity_claim must be False")
    for phrase in _scan_forbidden_claims(str(data.get("disclaimer") or "")):
        errors.append(f"Forbidden claim in disclaimer: {phrase}")
    for gap in data.get("documented_gaps") or []:
        for phrase in _scan_forbidden_claims(str(gap)):
            errors.append(f"Forbidden claim in gaps: {phrase}")

    return errors


def build_competitive_parity_report() -> dict[str, Any]:
    """Build the immutable-style competitive parity report payload."""
    competitors_out: list[dict[str, Any]] = []
    for meta in COMPETITORS:
        cid = meta["id"]
        matrix = _COMPETITOR_MATRIX[cid]
        capabilities = {
            cat["id"]: {
                "status": matrix[cat["id"]]["status"],
                "note": matrix[cat["id"]]["note"],
            }
            for cat in CATEGORIES
        }
        competitors_out.append(
            {
                **meta,
                "capabilities": capabilities,
            }
        )

    report = {
        "schema": "rai.competitive_parity.v1",
        "work_package": "RAI-WP65",
        "parity_claim": False,
        "certification_claim": False,
        "as_of": "2026-12-15",
        "disclaimer": (
            "Representative free/OSS capability snapshot for planning only. "
            "Not a product equivalence statement, certification, or full-feature "
            "comparison. Competitor features and licenses change; verify upstream."
        ),
        "categories": [dict(c) for c in CATEGORIES],
        "raicentral": {
            "id": "raicentral_ce",
            "name": "RaiCentral Community Edition",
            "license": "Apache-2.0",
            "parity_claim": False,
            "capabilities": deepcopy(RAICENTRAL_CAPABILITIES),
        },
        "competitors": competitors_out,
        "documented_gaps": list(_GAPS_SUMMARY),
        "competitor_count": len(competitors_out),
    }
    return report
