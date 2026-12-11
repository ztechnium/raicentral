# Bypass prevention (RAI-WP04)

How RaiCentral **protects the resource / network boundary**, **proves direct access**,
and **fails closed** when governance cannot be verified.

## Guarantees

| Guarantee | Behavior |
|-----------|----------|
| **Network / resource boundary** | In `ENFORCE`, reference NetworkPolicy, nftables, and cloud firewall artifacts allow workload egress only to the RaiCentral gateway (plus DNS). Direct catalog-provider HTTPS is denied at the infrastructure layer. |
| **Direct access proof** | Observed connections to catalog AI hostnames with `gateway_used=false` are classified as bypass events (SHADOW_AI incidents + runtime attestation). Gateway-mediated traffic is not flagged. |
| **Fail-closed negatives** | When policy, authority, receipts, or provider credentials are unavailable in ENFORCE, the gateway **denies/fails** (see fail-closed matrix). Invalid rollout modes default to `ENFORCE`. SDK/runtime integrations with `fail_closed=true` refuse consequential side effects when RAI is unavailable. |

## Operator checklist

1. Deploy gateway credentials **only** on gateway pods — never on AI workloads.
2. Progress `OBSERVE` → `WARN` → `ENFORCE` per `deploy/network-enforcement/DEPLOYMENT_MODES.md`.
3. Apply workload NetworkPolicy / cloud firewall / nftables from `deploy/network-enforcement/`.
4. Confirm direct `curl https://api.openai.com` from a labeled workload **fails** while gateway health succeeds (`ACCEPTANCE_TESTS.md`).
5. Ingest or simulate a direct-egress observation and confirm a bypass incident / `BYPASS_DETECTED` attestation.
6. Keep `FAIL_CLOSED_ON_RAI_UNAVAILABLE=true` in production.

## Automated verification

```bash
export DATABASE_URL=postgresql://rai_user:rai_password@127.0.0.1:5434/rai_gateway
export TEST_DATABASE_URL="$DATABASE_URL"
uv run pytest tests/network_enforcement/test_bypass_prevention_wp04.py -q
uv run pytest tests/network_enforcement tests/runtime_enforcement/test_fail_closed_chaos.py -q
```

Static helpers live in `rai_gateway.network_enforcement.boundary_proof`.

## Related

- Network enforcement references: `deploy/network-enforcement/README.md`
- Bypass detection design: `docs/network-rai/07-bypass-detection-and-runtime-attestation.md`
- Fail-closed product note: `docs/public/operations/fail-closed.md`
- Enforcement correctness: RAI-WP01
- Runtime reliability: RAI-WP03
