#!/usr/bin/env python3
"""Validate a RaiCentral backup inventory and optional restored database.

Never prints secret values. Exit codes:
  0 — checks passed
  1 — negative / failed checks
  2 — usage error
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Allow running as a standalone script without installing the package.
_ROOT = Path(__file__).resolve().parents[2]
_SRC = _ROOT / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from rai_gateway.operations.disaster_recovery import (  # noqa: E402
    CRITICAL_TABLES,
    check_secrets_inventory,
)


def load_inventory(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("inventory must be a JSON object")
    return data


def check_database(database_url: str) -> list[str]:
    """Smoke-check that restored DB has governance-critical relations."""
    errors: list[str] = []
    try:
        from sqlalchemy import create_engine, text
    except ImportError:
        return ["sqlalchemy is required for --database-url checks"]

    engine = create_engine(database_url)
    try:
        with engine.connect() as conn:
            for table in CRITICAL_TABLES:
                row = conn.execute(
                    text(
                        "SELECT COUNT(*) FROM information_schema.tables "
                        "WHERE table_schema = 'public' AND table_name = :t"
                    ),
                    {"t": table},
                ).scalar()
                if not row:
                    errors.append(f"restored database missing table: {table}")
    except Exception as exc:  # noqa: BLE001 — operator-facing CLI
        errors.append(f"database check failed: {exc}")
    finally:
        engine.dispose()
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--inventory",
        type=Path,
        help="Path to secrets-inventory.json from backup.sh",
    )
    parser.add_argument(
        "--require-env",
        action="store_true",
        help="Fail if required secrets are not present in the current environment",
    )
    parser.add_argument(
        "--database-url",
        default="",
        help="Optional DATABASE_URL for post-restore table presence checks",
    )
    args = parser.parse_args(argv)

    if not args.inventory and not args.database_url:
        parser.error("provide --inventory and/or --database-url")

    errors: list[str] = []
    if args.inventory:
        if not args.inventory.is_file():
            print(f"inventory not found: {args.inventory}", file=sys.stderr)
            return 2
        try:
            inventory = load_inventory(args.inventory)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"invalid inventory: {exc}", file=sys.stderr)
            return 2
        errors.extend(
            check_secrets_inventory(inventory, require_env=args.require_env)
        )

    if args.database_url:
        errors.extend(check_database(args.database_url))

    if errors:
        for err in errors:
            print(f"FAIL: {err}", file=sys.stderr)
        return 1

    print("OK: restore verification passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
