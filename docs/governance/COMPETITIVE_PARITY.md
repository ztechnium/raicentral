# Competitive parity validation (RAI-WP65)

This document is a **representative free/OSS capability benchmark** across **12 named competitors**, organized by categories that map to delivered Core work packages.

**`parity_claim: false` always.** This is not a statement that RaiCentral matches or exceeds any competitor feature-for-feature. It is planning evidence: where CE modules exist, where competitors are stronger as proxies/evals/rails, and licensing notes.

## Named competitors (12)

| # | Competitor | License (representative) |
|---|---|---|
| 1 | LiteLLM | MIT (Enterprise directory separate) |
| 2 | Portkey | MIT gateway; hosted control plane commercial |
| 3 | Helicone | Apache-2.0 / cloud free tier |
| 4 | Langfuse | MIT core; cloud add-ons |
| 5 | OpenRouter | Hosted service |
| 6 | Bifrost | Apache-2.0 (some features paid) |
| 7 | NVIDIA NeMo Guardrails | Apache-2.0 |
| 8 | Guardrails AI | Apache-2.0 |
| 9 | Promptfoo | MIT |
| 10 | Arize Phoenix | Elastic License 2.0 (verify distribution) |
| 11 | Cloudflare AI Gateway | Hosted free tier |
| 12 | Kong AI Gateway | Apache-2.0 core; enterprise plugins |

## Categories (mapped WPs)

| Category | WP |
|---|---|
| Routing and fallback | RAI-WP19 |
| Response caching | RAI-WP21 |
| Programmable guardrails | RAI-WP23 |
| MCP gateway | RAI-WP24 |
| FinOps cost attribution | RAI-WP25 |
| Framework integrations | RAI-WP26 |
| Evaluation dimensions | RAI-WP31 |
| Compliance reports | RAI-WP37 |
| Runtime sandbox and peer trust | RAI-WP64 |

## Status vocabulary

- `PRESENT` — clearly available on free/OSS (or CE) surface for that category
- `PARTIAL` — limited, paid-gated, or adjacent
- `GAP` — not a product focus
- `NOT_APPLICABLE` — wrong product class (e.g. rails library vs gateway)

## Machine-readable catalog

- Module: `src/rai_gateway/governance/competitive_parity.py`
- API: `GET /v1/competitive-parity`
- Validator rejects forbidden claim phrases (e.g. “full feature parity”)

## Documented gaps (summary)

- CE is a **runtime governance control plane**, not a pure multi-provider proxy clone (LiteLLM/Portkey/Bifrost remain stronger as proxies).
- Observability/eval tools do not replace identity-bound pre-execution enforcement.
- Guardrails libraries do not provide CE registry/policy/approvals/FinOps.
- Hosted routers are not self-hosted CE replacements.
- Compliance mappings are illustrative (`certification_claim: false`).

Review competitor cells periodically; upstream products change.
