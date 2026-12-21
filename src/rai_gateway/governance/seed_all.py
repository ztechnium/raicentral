"""Seed all built-in reference and example data into the organization.

Idempotent: every step upserts, so it is safe to run on a populated instance
and to run again after an organization reset. Each step is independent; one
failing step is reported and does not stop the others.
"""

from __future__ import annotations

import os
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

from sqlalchemy.orm import Session

from rai_gateway.core.observability import logger


def _control_frameworks(db: Session, actor: str) -> dict[str, Any]:
    from rai_gateway.governance.compliance import ensure_compliance_framework_registry

    result = ensure_compliance_framework_registry(db, created_by=actor)
    db.commit()
    return result if isinstance(result, dict) else {}


def _policy_library(db: Session, actor: str) -> dict[str, Any]:
    from rai_gateway.policy.seed_library import PolicyLibrarySeedService

    return PolicyLibrarySeedService(db).seed().to_dict()


def _mcp_catalog(db: Session, actor: str) -> dict[str, Any]:
    from rai_gateway.registry.seed_mcp_catalog import MCPSeedCatalogService

    result = MCPSeedCatalogService(db).seed().to_dict()
    result.pop("mcp_ids", None)
    return result


def _finops_pricing(db: Session, actor: str) -> dict[str, Any]:
    from rai_gateway.finops.service import FinOpsService

    return FinOpsService(db).seed_cursor_pricing(created_by=actor)


def _demo_templates(db: Session, actor: str) -> dict[str, Any]:
    from rai_gateway.public_product.demo_seed import seed_demo_template
    from rai_gateway.public_product.demo_templates import list_template_summaries

    keys = [t["key"] for t in list_template_summaries()]
    for key in keys:
        seed_demo_template(db, template_key=key, actor=actor)
    return {"templates": keys}


class StepSkipped(Exception):
    """A step that does not apply here; reported as SKIPPED, not FAILED."""


def _synthetic_dashboard_data(db: Session, actor: str) -> dict[str, Any]:
    """Run the synthetic demo seed (accounts, systems, spend, incidents, controls).

    Mirrors the script guard: the server must opt in with ALLOW_SYNTHETIC_SEED=1,
    so a production instance never fabricates records from a button press. The
    demo accounts get a random password that is discarded, so they cannot sign in.
    """
    from sqlalchemy import text

    from rai_gateway.core.config import settings

    if os.environ.get("ALLOW_SYNTHETIC_SEED") != "1":
        raise StepSkipped(
            "Synthetic dashboard data is disabled. Start the gateway with "
            "ALLOW_SYNTHETIC_SEED=1 on a demo/dev instance to enable it."
        )
    root = Path(__file__).resolve().parents[3]
    script = root / "scripts" / "demo" / "seed_demo_data.py"
    if not script.is_file():
        raise StepSkipped("Demo seed scripts are not available in this deployment.")
    if db.execute(
        text("select 1 from users where user_id = 'e2e-org-admin'")
    ).first():
        raise StepSkipped("Synthetic dashboard data is already present.")

    env = {
        **os.environ,
        "ALLOW_SYNTHETIC_SEED": "1",
        "DEMO_SEED_PASSWORD": "Demo-" + secrets.token_urlsafe(24) + "!1",
        "DATABASE_URL": settings.database_url,
    }
    with tempfile.TemporaryDirectory() as tmp:
        done = subprocess.run(
            [sys.executable, str(script), "--out", str(Path(tmp) / "creds.json")],
            env=env,
            cwd=root,
            capture_output=True,
            text=True,
            timeout=600,
        )
    if done.returncode != 0:
        tail = (done.stdout + done.stderr).strip().splitlines()[-3:]
        raise RuntimeError(" | ".join(tail))
    return {"seeded": "role dashboards, enrichment, security controls"}


def _synthetic_trajectories(db: Session, actor: str) -> dict[str, Any]:
    """Create synthetic conversations and trajectories (same opt-in as above)."""
    from sqlalchemy import text

    from rai_gateway.core.config import settings

    if os.environ.get("ALLOW_SYNTHETIC_SEED") != "1":
        raise StepSkipped("Synthetic trajectories need ALLOW_SYNTHETIC_SEED=1.")
    root = Path(__file__).resolve().parents[3]
    script = root / "scripts" / "seed_runtime_scale_fixture.py"
    if not script.is_file():
        raise StepSkipped("Fixture script is not available in this deployment.")
    if db.execute(
        text(
            "select 1 from runtime_conversations "
            "where external_conversation_id like 'scale-conv-%' limit 1"
        )
    ).first():
        raise StepSkipped("Synthetic trajectories are already present.")
    done = subprocess.run(
        [sys.executable, str(script), "--conversations", "25", "--turns", "3"],
        env={**os.environ, "DATABASE_URL": settings.database_url},
        cwd=root,
        capture_output=True,
        text=True,
        timeout=600,
    )
    if done.returncode != 0:
        tail = (done.stdout + done.stderr).strip().splitlines()[-3:]
        raise RuntimeError(" | ".join(tail))
    return {"conversations": 25, "turns": 3}


_STEPS: tuple[tuple[str, Callable[[Session, str], dict[str, Any]]], ...] = (
    ("control_frameworks", _control_frameworks),
    ("policy_library", _policy_library),
    ("mcp_catalog", _mcp_catalog),
    ("finops_pricing", _finops_pricing),
    ("demo_systems", _demo_templates),
    ("synthetic_dashboard_data", _synthetic_dashboard_data),
    ("synthetic_trajectories", _synthetic_trajectories),
)


def seed_all_data(db: Session, *, actor: str) -> dict[str, Any]:
    steps: dict[str, Any] = {}
    failed = 0
    for name, fn in _STEPS:
        try:
            steps[name] = {"status": "OK", "detail": fn(db, actor)}
        except StepSkipped as exc:
            db.rollback()
            steps[name] = {"status": "SKIPPED", "reason": str(exc)}
        except Exception as exc:
            db.rollback()
            failed += 1
            logger.warning("seed_all_step_failed", step=name, error=str(exc))
            steps[name] = {"status": "FAILED", "error": str(exc)[:300]}
    return {
        "status": "OK" if not failed else "PARTIAL",
        "steps": steps,
    }
