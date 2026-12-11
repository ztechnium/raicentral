#!/usr/bin/env python3
"""Reproducible authorization performance bench (RAI-WP02).

Runs against the pytest integration fixtures programmatically when invoked via
``make perf-auth`` / ``uv run pytest`` helpers, or as a thin CLI that documents
the expected report schema.

For a full DB-backed run use:

    uv run pytest tests/runtime_enforcement/test_authorization_performance_wp02.py \\
      -q -k publish --tb=short

This module can also synthesize a hardware profile + schema validation for CI.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_SRC = _ROOT / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from rai_gateway.operations.authorization_perf import (  # noqa: E402
    AuthorizationPerfReport,
    HardwareProfile,
    measure_scenario,
)


def build_demo_report(*, iterations: int, concurrency: int) -> AuthorizationPerfReport:
    if concurrency < 1:
        raise ValueError("concurrency must be >= 1")
    allow = measure_scenario(
        "demo_allow_path",
        iterations=iterations,
        concurrency=concurrency,
        invoke=lambda i: "allow",
    )
    deny = measure_scenario(
        "demo_deny_path",
        iterations=max(1, iterations // 5),
        concurrency=concurrency,
        invoke=lambda i: "deny",
    )
    return AuthorizationPerfReport(
        hardware=HardwareProfile.capture(),
        scenarios=[allow, deny],
        notes=[
            "Demo report (no database). Use pytest WP02 module for authorize()-backed numbers.",
            f"Requested concurrency={concurrency} (demo runner is sequential).",
        ],
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int, default=50)
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument(
        "--output",
        type=Path,
        help="Write JSON report to this path",
    )
    args = parser.parse_args(argv)

    if args.concurrency < 1:
        print("FAIL: concurrency must be >= 1", file=sys.stderr)
        return 1
    if args.iterations < 1:
        print("FAIL: iterations must be >= 1", file=sys.stderr)
        return 1

    report = build_demo_report(
        iterations=args.iterations, concurrency=args.concurrency
    )
    payload = report.to_dict()
    text = json.dumps(payload, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
        print(f"Wrote {args.output}")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
