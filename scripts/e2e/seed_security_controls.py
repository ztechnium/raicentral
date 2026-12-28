"""Add SYNTHETIC security-category controls so the Security dashboard has control gaps.

Run once against the dev DB after ``seed_dashboard_enrichment.py``. Refuses to repeat.
Objective category "Security" matches ``SECURITY_CONTROL_CATEGORIES`` (default SECURITY).

    python scripts/e2e/seed_security_controls.py --existing-db <database url>
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

import rai_gateway.main  # noqa: E402,F401


def require_seed_opt_in() -> None:
    """Synthetic seeds create accounts and fake records: never run them by accident."""
    if os.environ.get("ALLOW_SYNTHETIC_SEED") != "1":
        sys.exit(
            "Refusing to seed: this writes SYNTHETIC data and demo accounts. "
            "Set ALLOW_SYNTHETIC_SEED=1 to confirm the target is a demo/dev database."
        )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--existing-db", required=True)
    args = ap.parse_args()
    require_seed_opt_in()
    from rai_gateway.models.governance import (
        ControlAssessment,
        ControlFramework,
        ControlObjective,
        ControlRequirement,
    )
    from rai_gateway.models.registry import AISystem

    db = sessionmaker(bind=create_engine(args.existing_db))()
    if (
        db.query(ControlFramework)
        .filter_by(framework_key="security-baseline-e2e")
        .first()
    ):
        sys.exit("Security controls already seeded.")
    fw = ControlFramework(
        framework_key="security-baseline-e2e",
        name="Security baseline",
        created_by="seed",
    )
    db.add(fw)
    db.flush()
    obj = ControlObjective(
        framework_id=fw.id, code="SEC", title="AI security", category="Security"
    )
    db.add(obj)
    db.flush()
    names = [
        "Claims triage",
        "Support copilot",
        "Fraud scoring",
        "Contract reviewer",
        "HR screening assistant",
        "Marketing content generator",
    ]
    systems = {
        s.name: s for s in db.query(AISystem).filter(AISystem.name.in_(names)).all()
    }
    reqs = []
    for key in (
        "SEC-1 Prompt injection defence",
        "SEC-2 Secret handling",
        "SEC-3 Tool permission review",
        "SEC-4 Output data-loss controls",
    ):
        r = ControlRequirement(
            objective_id=obj.id, requirement_key=key.split()[0], statement="Synthetic"
        )
        db.add(r)
        db.flush()
        reqs.append(r)
    now = datetime.now(timezone.utc)
    grid = [
        "SATISFIED",
        "SATISFIED",
        "PARTIALLY_SATISFIED",
        "NOT_SATISFIED",
        "NOT_ASSESSED",
    ]
    n = 0
    for system in systems.values():
        for r in reqs:
            status = grid[n % len(grid)]
            n += 1
            db.add(
                ControlAssessment(
                    ai_system_id=system.id,
                    control_requirement_id=r.id,
                    applicability="REQUIRED",
                    status=status,
                    assessed_at=now - timedelta(days=n % 20),
                )
            )
    db.commit()
    print("Security controls seeded.")


if __name__ == "__main__":
    main()
