"""Create an isolated Postgres schema, migrate it to head and seed SYNTHETIC data.

Used to exercise the role dashboards with real accounts against a real backend
(no mocked responses). Nothing here touches the ``public`` schema.

    python scripts/e2e/seed_role_dashboards.py --schema e2e_dash --out creds.json [--bulk 120]

Prints the schema database URL (for the backend) on stdout's last line and
writes the synthetic credentials to ``--out``.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

import rai_gateway.main  # noqa: E402,F401  (registers every model on the metadata)

# Synthetic. Demo seeding supplies its own generated value through SEED_PASSWORD.
PASSWORD = os.environ.get("SEED_PASSWORD") or "Dash!Test-2026-Synthetic"


def require_seed_opt_in() -> None:
    """Synthetic seeds create accounts and fake records: never run them by accident."""
    if os.environ.get("ALLOW_SYNTHETIC_SEED") != "1":
        sys.exit(
            "Refusing to seed: this writes SYNTHETIC data and demo accounts. "
            "Set ALLOW_SYNTHETIC_SEED=1 to confirm the target is a demo/dev database."
        )


def schema_url(base_url: str, schema: str) -> str:
    return f"{base_url.split('?')[0]}?options=-csearch_path%3D{quote(schema)}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--schema", default="e2e_dash")
    ap.add_argument("--out", required=True)
    ap.add_argument(
        "--existing-db",
        help="Seed ADDITIVELY into this database URL (no schema drop, no migration). "
        "Refuses to run twice.",
    )
    ap.add_argument(
        "--bulk", type=int, default=0, help="extra systems for the perf test"
    )
    args = ap.parse_args()
    if args.existing_db:
        require_seed_opt_in()

    from rai_gateway.core.config import settings

    if args.existing_db:
        url = args.existing_db
    else:
        base = os.environ.get("DATABASE_URL", settings.database_url).split("?")[0]
        admin_engine = create_engine(base)
        with admin_engine.connect() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{args.schema}" CASCADE'))
            conn.execute(text(f'CREATE SCHEMA "{args.schema}"'))
            conn.commit()
        url = schema_url(base, args.schema)

        cfg = Config(str(ROOT / "alembic.ini"))
        cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
        os.environ["TEST_DATABASE_URL"] = url
        command.upgrade(cfg, "head")

    engine = create_engine(url)
    db = sessionmaker(bind=engine)()

    if args.existing_db:
        with engine.connect() as probe:
            if probe.execute(
                text("select 1 from users where user_id = 'e2e-org-admin'")
            ).first():
                sys.exit(
                    "Already seeded (user e2e-org-admin exists); not seeding twice."
                )

    from rai_gateway.core.auth import hash_password
    from rai_gateway.governance.domain import GovernanceRole as R
    from rai_gateway.governance.service import GovernanceService
    from rai_gateway.models.database import AdminCredential, UserAccount
    from rai_gateway.models.governance import (
        ControlAssessment,
        ControlFramework,
        ControlObjective,
        ControlRequirement,
    )
    from rai_gateway.models.metering import RuntimeMeteringSpan
    from rai_gateway.registry.service import RegistryService
    from rai_gateway.services.admin_console import _ensure_default_rbac_seed

    _ensure_default_rbac_seed(db)
    gov, reg = GovernanceService(db), RegistryService(db)
    now = datetime.now(timezone.utc)
    pw_hash = hash_password(PASSWORD)

    accounts: dict[str, dict] = {}

    def person(key: str, role: R, name: str) -> dict:
        user_id = f"e2e-{key}"
        email = f"{key}@dash.example.test"
        db.add(
            UserAccount(
                user_id=user_id,
                email=email,
                name=name,
                status="active",
                email_verified_at=now,
            )
        )
        db.flush()
        db.add(
            AdminCredential(
                email=email, user_id=user_id, password_hash=pw_hash, is_active=True
            )
        )
        db.commit()
        m = gov.create_membership(user_id=user_id, role=role.value, created_by="seed")
        accounts[key] = {"email": email, "password": PASSWORD, "role": role.value}
        return m

    admin = person("org-admin", R.ORGANIZATION_ADMIN, "Olivia Admin")
    person("rai-officer", R.RAI_OFFICER, "Rafael Officer")
    person("financial", R.FINANCIAL_OFFICER, "Fiona Finance")
    person("security", R.INFORMATION_SECURITY_OFFICER, "Sasha Security")
    person("compliance", R.COMPLIANCE_OFFICER, "Cora Compliance")
    bo = person("business-owner", R.BUSINESS_OWNER, "Bruno Owner")
    aso = person("ai-owner", R.AI_SYSTEM_OWNER, "Aiko Systems")
    person("business-owner-none", R.BUSINESS_OWNER, "Zed NoAssignments")

    def system(name: str):
        k = uuid.uuid4().hex[:8]
        return reg.create_ai_system(
            system_key=f"{name}-{k}", name=name, created_by="seed"
        )

    names = ["Claims triage", "Support copilot", "Fraud scoring", "Contract reviewer"]
    systems = [system(n) for n in names]
    s_claims, s_support, s_fraud, s_contract = systems
    gov.upsert_accountability(
        s_claims.id,
        created_by="seed",
        business_owner_membership_id=uuid.UUID(bo["id"]),
        ai_system_owner_membership_id=uuid.UUID(aso["id"]),
    )
    gov.upsert_accountability(
        s_support.id,
        created_by="seed",
        business_owner_membership_id=uuid.UUID(bo["id"]),
    )

    # Spend (two currencies, mixed states) and incidents. Spans are stamped with the
    # tenant, as the gateway does, because FinOps reporting is tenant-scoped.
    from rai_gateway.tenancy.service import ensure_default_tenant

    tenant_id = ensure_default_tenant(db).id

    def span(sys_, state, cur="USD", traj=None, **amt):
        db.add(
            RuntimeMeteringSpan(
                tenant_id=tenant_id,
                trajectory_id=traj or uuid.uuid4(),
                ai_system_id=sys_.id,
                cost_state=state,
                currency=cur,
                model="synthetic-model",
                provider="synthetic",
                started_at=now - timedelta(hours=random.randint(1, 72)),
                input_tokens=1000,
                output_tokens=200,
                total_tokens=1200,
                **amt,
            )
        )

    random.seed(7)
    for s, base_cost in (
        (s_claims, 12),
        (s_support, 7),
        (s_fraud, 21),
        (s_contract, 4),
    ):
        for i in range(6):
            span(s, "BILLED", billed_cost=base_cost / 6)
        span(s, "METERED", metered_cost=1.5)
        span(s, "ESTIMATED", estimated_cost=0.8)
    span(s_fraud, "BILLED", cur="EUR", billed_cost=9.0)
    db.commit()

    gov.create_incident(
        s_claims.id,
        reported_by="seed",
        title="Prompt injection attempt",
        severity="HIGH",
        category="SECURITY",
    )
    gov.create_incident(
        s_fraud.id,
        reported_by="seed",
        title="Credential exposure in tool output",
        severity="CRITICAL",
        category="DATA_EXPOSURE",
    )
    gov.create_incident(
        s_support.id,
        reported_by="seed",
        title="Wrong refund amount",
        severity="MEDIUM",
        category="FINANCIAL",
    )
    for s in systems:
        gov.create_review(s.id, requested_by="seed", review_type="PERIODIC")
    gov.request_exception(
        s_fraud.id,
        requester="seed",
        business_justification="Legacy model pending retirement",
    )

    # Runtime risk findings (the records behind the risk report and the dashboards).
    from rai_gateway.models.risk_intelligence import RuntimeRiskFinding

    for sys_, sev, n in (
        (s_claims, "CRITICAL", 1),
        (s_claims, "HIGH", 2),
        (s_fraud, "HIGH", 1),
        (s_fraud, "MEDIUM", 2),
        (s_support, "LOW", 1),
    ):
        for k in range(n):
            db.add(
                RuntimeRiskFinding(
                    ai_system_id=sys_.id,
                    finding_type="SYNTHETIC",
                    title=f"Synthetic {sev.lower()} finding {k}",
                    severity=sev,
                    status="OPEN",
                    created_at=now - timedelta(days=2),
                )
            )
    db.commit()

    # Compliance posture.
    fw = ControlFramework(
        framework_key="internal-e2e", name="Internal controls", created_by="seed"
    )
    db.add(fw)
    db.flush()
    obj = ControlObjective(
        framework_id=fw.id, code="O1", title="Oversight", category="Governance"
    )
    db.add(obj)
    db.flush()
    statuses = [
        "SATISFIED",
        "SATISFIED",
        "SATISFIED",
        "NOT_ASSESSED",
        "PARTIALLY_SATISFIED",
    ]
    for k, status in enumerate(statuses):
        r = ControlRequirement(
            objective_id=obj.id, requirement_key=f"R{k}", statement="Synthetic"
        )
        db.add(r)
        db.flush()
        db.add(
            ControlAssessment(
                ai_system_id=s_claims.id,
                control_requirement_id=r.id,
                applicability="REQUIRED",
                status=status,
                evidence_refs=[{"type": "document", "ref": f"synthetic-{k}"}]
                if status == "SATISFIED" and k < 2
                else [],
            )
        )
    db.commit()

    # Assurance: one VALID system of the four registered (plus bulk systems later).
    from rai_gateway.models.evaluations import AssuranceRecord
    from rai_gateway.models.network_bypass import ObservedConnectionEvent

    agent = reg.create_agent(
        s_claims.id, agent_key="claims-agent", name="Claims agent", created_by="seed"
    )
    version = reg.create_agent_version(agent.id, created_by="seed")
    db.add(
        AssuranceRecord(
            ai_system_id=s_claims.id,
            agent_version_id=version.id,
            environment="prod",
            status="VALID",
            created_by="seed",
        )
    )
    # Observed AI egress: 3 of 4 connections went through the gateway.
    for i, used in enumerate((True, True, True, False)):
        db.add(
            ObservedConnectionEvent(
                observed_at=now - timedelta(hours=i + 1),
                destination_hostname=f"synthetic-{i}.example.test",
                gateway_used=used,
                provider_guess="OPENAI",
                classifier_version="seed",
                dedup_key=f"seed-{i}",
            )
        )
    db.commit()

    if args.bulk:
        bulk_bo = person("bulk-owner", R.BUSINESS_OWNER, "Bea Bulk")
        for i in range(args.bulk):
            s = system(f"Bulk system {i:03d}")
            gov.upsert_accountability(
                s.id,
                created_by="seed",
                business_owner_membership_id=uuid.UUID(bulk_bo["id"]),
            )
            for _ in range(3):
                span(s, "BILLED", billed_cost=round(random.random() * 3, 4))
            if i % 4 == 0:
                gov.create_incident(
                    s.id, reported_by="seed", title=f"Bulk incident {i}", severity="LOW"
                )
        db.commit()

    Path(args.out).write_text(
        json.dumps(
            {
                "schema": args.schema,
                "accounts": accounts,
                "systems": {n: str(s.id) for n, s in zip(names, systems)},
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(url)


if __name__ == "__main__":
    main()
