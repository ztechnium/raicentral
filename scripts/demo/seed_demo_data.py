"""Seed a COMPLETE SYNTHETIC demo data set in one command (client demos only).

Runs, in order, against one database:
  1. scripts/e2e/seed_role_dashboards.py     demo accounts for all 7 roles, 4 systems,
                                             spend, incidents, findings, controls
  2. scripts/e2e/seed_dashboard_enrichment.py every dashboard component populated
  3. scripts/e2e/seed_security_controls.py   security-category controls

Safety:
  * Refuses to run unless ALLOW_SYNTHETIC_SEED=1 is set.
  * Demo accounts get ONE generated password (or DEMO_SEED_PASSWORD if you set it).
    It is written to the credentials file, never printed.
  * Additive and one-shot: re-running stops with "already seeded".
  * Needs a database that has been migrated (the gateway does this at startup).

    ALLOW_SYNTHETIC_SEED=1 DATABASE_URL=postgresql://user:***@host:5432/db \\
        python scripts/demo/seed_demo_data.py --out demo-credentials.json
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
E2E = ROOT / "scripts" / "e2e"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--database-url", default=os.environ.get("DATABASE_URL"))
    ap.add_argument(
        "--out",
        default="demo-credentials.json",
        help="where to write the demo logins (keep it out of git)",
    )
    args = ap.parse_args()

    if os.environ.get("ALLOW_SYNTHETIC_SEED") != "1":
        sys.exit(
            "Refusing to seed: this writes SYNTHETIC data and demo accounts. "
            "Set ALLOW_SYNTHETIC_SEED=1 to confirm the target is a demo database."
        )
    if not args.database_url:
        sys.exit("Give --database-url or set DATABASE_URL.")

    password = os.environ.get("DEMO_SEED_PASSWORD") or (
        "Demo-" + secrets.token_urlsafe(12) + "!1"
    )
    env = {**os.environ, "SEED_PASSWORD": password, "ALLOW_SYNTHETIC_SEED": "1"}
    out = Path(args.out).resolve()

    steps = [
        ("demo accounts and base data", "seed_role_dashboards.py", ["--out", str(out)]),
        ("dashboard enrichment", "seed_dashboard_enrichment.py", []),
        ("security controls", "seed_security_controls.py", []),
    ]
    for label, script, extra in steps:
        print(f"-> {label}")
        cmd = [
            sys.executable,
            str(E2E / script),
            "--existing-db",
            args.database_url,
            *extra,
        ]
        done = subprocess.run(cmd, env=env, cwd=ROOT, capture_output=True, text=True)
        if done.returncode != 0:
            tail = (done.stdout + done.stderr).strip().splitlines()[-3:]
            sys.exit(
                f"Step failed: {label}\n"
                + "\n".join(tail)
                + "\nEarlier steps may already have been applied."
            )

    creds = json.loads(out.read_text(encoding="utf-8"))
    creds.pop("schema", None)
    out.write_text(json.dumps(creds, indent=2), encoding="utf-8")
    print(f"Done. Demo logins written to {out} (password is inside; keep it private).")
    print("Roles: " + ", ".join(sorted(creds["accounts"])))


if __name__ == "__main__":
    main()
