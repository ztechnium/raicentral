# Authorization performance (RAI-WP02)

Publish reproducible **P50 / P95 / P99** latency and **throughput** for
`RuntimeEnforcementService.authorize` under a defined hardware profile,
concurrency setting, and policy load.

Absolute millisecond targets vary by host. What must stay stable is the
**method**, **scenario definitions**, and **report schema** so runs are comparable.

## Scenarios (policy load)

| Scenario | Description | Expected outcome |
|----------|-------------|------------------|
| `authorize_allow` | Registered tool, valid credential, no deny rule | `allowed=true` |
| `authorize_auth_failure` | Invalid runtime credential | deny / auth failure (negative) |
| `authorize_policy_deny` | Valid credential, DENY tool rule | deny / policy denied (negative) |

Concurrency is recorded on every scenario. The default CI microbench uses
`concurrency=1` (sequential). Parallel runs fan out workers and merge samples with
`merge_worker_samples` (throughput uses **wall-clock** elapsed time).

## Hardware profile fields

Captured automatically via `HardwareProfile.capture()`:

- `system`, `release`, `machine`, `processor`
- `python_version`
- `cpu_count`

Always record these alongside percentiles. Do not compare a laptop run to CI
without noting the profile.

## Reproduce

```bash
# CI-safe automated suite (math + live authorize microbench)
export DATABASE_URL=postgresql://rai_user:rai_password@127.0.0.1:5434/rai_gateway
export TEST_DATABASE_URL="$DATABASE_URL"
uv run pytest tests/runtime_enforcement/test_authorization_performance_wp02.py -q

# Demo CLI (no database) — validates report schema / flags
uv run python scripts/perf/authorization_bench.py --iterations 50 --concurrency 1

# Makefile helper
make perf-auth
```

For a publish-quality run, increase iterations (for example 200–1000) on dedicated
hardware, keep policy load identical to the table above, and archive the JSON
report with the hardware block intact.

## Report schema

```json
{
  "hardware": { "system": "...", "cpu_count": 8, "python_version": "..." },
  "scenarios": [
    {
      "name": "authorize_allow",
      "iterations": 200,
      "concurrency": 1,
      "p50_ms": 0.0,
      "p95_ms": 0.0,
      "p99_ms": 0.0,
      "throughput_rps": 0.0,
      "outcomes": { "allow": 200 }
    }
  ],
  "notes": ["policy_load=...", "concurrency=..."]
}
```

Checked-in example: [`perf/authorization_bench_sample.json`](perf/authorization_bench_sample.json).

## Negative paths

- Invalid `--concurrency` / `--iterations` → CLI exits non-zero.
- Empty samples / invalid percentile → helpers raise `ValueError`.
- Auth failure and policy deny scenarios must remain **deny** (fail closed); a
  “faster” bench that starts allowing those requests is a governance regression,
  not a performance win.

## Related

- Enforcement correctness: RAI-WP01
- Network gateway SLO sketch: `docs/network-rai/08-production-hardening-and-rollout.md`
