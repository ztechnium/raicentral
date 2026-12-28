"""Enrich the SYNTHETIC dashboard seed so every role-dashboard component has data.

Run AFTER ``seed_role_dashboards.py --existing-db``. Additive only; refuses to run
twice (marker: a policy recommendation with pattern_key ``dash-enrichment``).
It adds, for synthetic systems only:

* three more systems across every lifecycle state, with agents and versions
* a spread of assurance states (valid / conditional / failed / expired)
* findings and incidents spread over 30 days across categories and severities
* spend across 30 days, several models/providers/currencies, with budgets that
  have an active window (healthy, warning, exceeded)
* pending approvals, passing and failing deployment gates, expiring waivers
  and exceptions, policy recommendations
* runtime credentials in every state (active, expired, revoked, past expiry)
* two external framework mappings, assessments in every state, overdue and
  upcoming reviews

    python scripts/e2e/seed_dashboard_enrichment.py --existing-db <database url>
"""

from __future__ import annotations

import argparse
import os
import random
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

import rai_gateway.main  # noqa: E402,F401  (registers every model)

MARKER = "dash-enrichment"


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

    from rai_gateway.models.approval import ApprovalRequest
    from rai_gateway.models.evaluations import (
        AssuranceRecord,
        DeploymentGateEvaluation,
        EvaluationWaiver,
    )
    from rai_gateway.models.governance import (
        AIIncident,
        ControlAssessment,
        ControlFramework,
        ControlMapping,
        ControlObjective,
        ControlRequirement,
        GovernanceException,
        GovernanceReview,
    )
    from rai_gateway.models.identity import AgentRuntimeIdentity, RuntimeCredential
    from rai_gateway.models.metering import RuntimeMeteringSpan
    from rai_gateway.models.registry import AISystem
    from rai_gateway.models.risk_intelligence import (
        PolicyRecommendation,
        RuntimeBudget,
        RuntimeBudgetWindow,
        RuntimeRiskFinding,
    )
    from rai_gateway.registry.service import RegistryService
    from rai_gateway.tenancy.service import ensure_default_tenant

    db = sessionmaker(bind=create_engine(args.existing_db))()
    if (
        db.query(PolicyRecommendation)
        .filter(PolicyRecommendation.pattern_key == MARKER)
        .first()
    ):
        sys.exit("Enrichment already applied; not seeding twice.")

    reg = RegistryService(db)
    now = datetime.now(timezone.utc)
    rnd = random.Random(11)
    tenant_id = ensure_default_tenant(db).id

    def ago(days: float = 0, hours: float = 0) -> datetime:
        return now - timedelta(days=days, hours=hours)

    def ahead(days: float) -> datetime:
        return now + timedelta(days=days)

    # ------------------------------------------------------------- systems
    by_name = {s.name: s for s in db.query(AISystem).all()}
    claims, support, fraud, contract = (
        by_name["Claims triage"],
        by_name["Support copilot"],
        by_name["Fraud scoring"],
        by_name["Contract reviewer"],
    )

    def new_system(name: str):
        key = f"{name.lower().replace(' ', '-')}-{uuid.uuid4().hex[:8]}"
        return reg.create_ai_system(system_key=key, name=name, created_by="seed")

    hr = new_system("HR screening assistant")
    marketing = new_system("Marketing content generator")
    kb = new_system("Internal knowledge bot")
    new = [hr, marketing, kb]

    ver: dict[uuid.UUID, tuple] = {}  # system id -> (agent, version, identity)

    def agent_for(system, key: str):
        agent = reg.create_agent(
            system.id,
            agent_key=f"{key}-{uuid.uuid4().hex[:6]}",
            name=key.title(),
            created_by="seed",
        )
        version = reg.create_agent_version(agent.id, created_by="seed")
        identity = AgentRuntimeIdentity(
            identity_key=f"{key}-id-{uuid.uuid4().hex[:6]}",
            agent_id=agent.id,
            agent_version_id=version.id,
            name=f"{key} runtime",
            environment="prod",
            status="ACTIVE",
            created_by="seed",
        )
        db.add(identity)
        db.flush()
        ver[system.id] = (agent, version, identity)
        return ver[system.id]

    for system, key in (
        (claims, "claims-triage"),
        (support, "support-copilot"),
        (fraud, "fraud-scoring"),
        (contract, "contract-reviewer"),
        (hr, "hr-screening"),
        (marketing, "marketing-content"),
        (kb, "knowledge-bot"),
    ):
        agent_for(system, key)

    # Lifecycle: every state appears.
    for system, status in (
        (fraud, "APPROVED"),
        (support, "UNDER_REVIEW"),
        (contract, "SUSPENDED"),
        (hr, "APPROVED"),
        (marketing, "UNDER_REVIEW"),
        (kb, "RETIRED"),
    ):
        system.status = status
    kb.retired_at = ago(10)
    db.commit()

    # ------------------------------------------------------------ assurance
    for system, status, until in (
        (support, "CONDITIONAL", ahead(40)),
        (fraud, "FAILED", None),
        (contract, "VALID", ago(5)),  # stored VALID but lapsed -> EXPIRED
        (hr, "VALID", ahead(90)),
        (marketing, "CONDITIONAL", ahead(20)),
    ):
        db.add(
            AssuranceRecord(
                ai_system_id=system.id,
                agent_version_id=ver[system.id][1].id,
                environment="prod",
                status=status,
                valid_from=ago(60),
                valid_until=until,
                created_by="seed",
            )
        )

    # --------------------------------------------------------- gates + waivers
    gate_plan = (
        (claims, "PASS", 3),
        (claims, "FAIL", 1),
        (support, "PASS", 2),
        (support, "FAIL", 2),
        (fraud, "FAIL", 3),
        (fraud, "PASS", 1),
        (hr, "PASS", 4),
        (marketing, "PASS", 1),
        (marketing, "FAIL", 1),
    )
    last_eval = {}
    for system, decision, n in gate_plan:
        for _ in range(n):
            ev = DeploymentGateEvaluation(
                ai_system_id=system.id,
                agent_version_id=ver[system.id][1].id,
                environment="PRODUCTION",
                decision=decision,
                condition_results=[],
                evaluated_by="seed",
                evaluated_at=ago(rnd.uniform(0.2, 25)),
            )
            db.add(ev)
            db.flush()
            last_eval[(system.id, decision)] = ev
    for system, days_left in ((fraud, 6), (support, 11), (marketing, 25)):
        ev = last_eval.get((system.id, "FAIL"))
        db.add(
            EvaluationWaiver(
                ai_system_id=system.id,
                agent_version_id=ver[system.id][1].id,
                gate_evaluation_id=ev.id if ev else None,
                environment="PRODUCTION",
                failed_condition={"condition": "synthetic"},
                justification="Synthetic waiver",
                status="APPROVED",
                requester="seed",
                approver="seed",
                valid_until=ahead(days_left),
                decided_at=ago(3),
            )
        )

    # ------------------------------------------------------------- findings
    categories = [
        "ANOMALY",
        "PRIVACY",
        "PROMPT_INJECTION",
        "DATA_LEAKAGE",
        "POLICY_VIOLATION",
        "TOXICITY",
        None,
    ]
    sev_weights = [("CRITICAL", 1), ("HIGH", 4), ("MEDIUM", 9), ("LOW", 6)]
    sev_pool = [s for s, w in sev_weights for _ in range(w)]
    all_systems = [claims, support, fraud, contract, hr, marketing, kb]
    for i in range(70):
        system = rnd.choice(all_systems)
        agent, _, identity = ver[system.id]
        sev = rnd.choice(sev_pool)
        resolved = rnd.random() < 0.3
        db.add(
            RuntimeRiskFinding(
                ai_system_id=system.id,
                agent_id=agent.id,
                agent_version_id=ver[system.id][1].id,
                runtime_identity_id=identity.id,
                finding_type="SYNTHETIC",
                title=f"Synthetic {sev.lower()} finding E{i}",
                severity=sev,
                status="RESOLVED" if resolved else "OPEN",
                category=rnd.choice(categories),
                confidence=round(rnd.uniform(0.5, 0.99), 2),
                created_at=ago(rnd.uniform(0, 29)),
            )
        )

    # ------------------------------------------------------------ incidents
    inc_plan = (
        ("SECURITY", "HIGH", "TRIAGED", 1, support),
        ("SECURITY", "MEDIUM", "OPEN", 3, claims),
        ("DATA_EXPOSURE", "CRITICAL", "INVESTIGATING", 2, hr),
        ("DATA_EXPOSURE", "HIGH", "OPEN", 5, fraud),
        ("UNAUTHORIZED_ACTION", "CRITICAL", "OPEN", 4, marketing),
        ("UNAUTHORIZED_ACTION", "HIGH", "TRIAGED", 9, claims),
        ("TOOL_MISUSE", "MEDIUM", "OPEN", 7, contract),
        ("TOOL_MISUSE", "LOW", "OPEN", 12, support),
        ("SECURITY", "LOW", "RESOLVED", 14, fraud),
        ("SECURITY", "HIGH", "RESOLVED", 20, hr),
        ("DATA_EXPOSURE", "MEDIUM", "CLOSED", 25, marketing),
        ("FINANCIAL", "MEDIUM", "OPEN", 6, support),
    )
    for cat, sev, status, days, system in inc_plan:
        created = ago(days)
        db.add(
            AIIncident(
                ai_system_id=system.id,
                severity=sev,
                category=cat,
                status=status,
                title=f"Synthetic {cat.lower()} incident",
                reported_by="seed",
                created_at=created,
                detected_at=created,
                closed_at=created + timedelta(days=1)
                if status in ("RESOLVED", "CLOSED")
                else None,
            )
        )

    # ------------------------------------------------------ spend, 30 days
    models = [
        ("openai", "synthetic-large"),
        ("anthropic", "synthetic-reasoner"),
        ("openai", "synthetic-mini"),
        ("google", "synthetic-flash"),
    ]
    for day in range(30):
        for system in all_systems[:6]:
            for _ in range(rnd.randint(1, 3)):
                prov, model = rnd.choice(models)
                state = rnd.choices(
                    ["BILLED", "METERED", "ESTIMATED"], weights=[6, 2, 2]
                )[0]
                amt = {f"{state.lower()}_cost": round(rnd.uniform(0.2, 2.5), 4)}
                it = rnd.randint(400, 3000)
                ot = rnd.randint(80, 900)
                db.add(
                    RuntimeMeteringSpan(
                        tenant_id=tenant_id,
                        trajectory_id=uuid.uuid4(),
                        ai_system_id=system.id,
                        agent_id=ver[system.id][0].id,
                        cost_state=state,
                        currency="EUR"
                        if system is marketing and day % 5 == 0
                        else "USD",
                        provider=prov,
                        model=model,
                        started_at=ago(day, rnd.uniform(0, 20)),
                        input_tokens=it,
                        output_tokens=ot,
                        total_tokens=it + ot,
                        **amt,
                    )
                )

    # -------------------------------------------------- budgets with windows
    for system, name, limit, used, reserved, status in (
        (claims, "Claims monthly cost", 400.0, 190.0, 10.0, "OK"),
        (support, "Support monthly cost", 250.0, 215.0, 5.0, "WARNING"),
        (fraud, "Fraud monthly cost", 300.0, 312.0, 0.0, "EXCEEDED"),
        (hr, "HR token budget", 2_000_000.0, 600_000.0, 0.0, "OK"),
    ):
        metric = "TOKENS" if "token" in name else "COST"
        b = RuntimeBudget(
            ai_system_id=system.id,
            name=name,
            scope_type="AI_SYSTEM",
            scope_id=str(system.id),
            metric=metric,
            limit_value=limit,
            window_seconds=30 * 86400,
            warning_threshold=0.8,
            effect_on_exceed="DENY",
            enabled=True,
        )
        db.add(b)
        db.flush()
        db.add(
            RuntimeBudgetWindow(
                budget_id=b.id,
                ai_system_id=system.id,
                scope_type="AI_SYSTEM",
                scope_id=str(system.id),
                window_start=ago(12),
                window_end=ahead(18),
                usage_value=used,
                reserved_value=reserved,
                status=status,
            )
        )

    # ----------------------------------------------------------- approvals
    for i, system in enumerate((claims, fraud, hr, marketing)):
        agent, version, identity = ver[system.id]
        db.add(
            ApprovalRequest(
                ai_system_id=system.id,
                agent_id=agent.id,
                agent_version_id=version.id,
                runtime_identity_id=identity.id,
                integration_type="TOOL",
                canonical_action_payload={"synthetic": i},
                action_digest=uuid.uuid4().hex,
                risk_tier=["HIGH", "CRITICAL", "MEDIUM", "HIGH"][i],
                status="PENDING",
                expires_at=ahead(2),
                created_by="seed",
            )
        )

    # ---------------------------------------------------- recommendations
    for title, kind, conf in (
        ("Require approval for refunds above a threshold", "ADD_APPROVAL", 0.86),
        ("Block outbound email with account numbers", "ADD_DENY", 0.78),
        ("Lower token limit for the marketing agent", "TIGHTEN_BUDGET", 0.64),
    ):
        db.add(
            PolicyRecommendation(
                ai_system_id=fraud.id,
                recommendation_type=kind,
                title=title,
                confidence=conf,
                status="NEW",
                pattern_key=MARKER,
            )
        )

    # --------------------------------------------------------- credentials
    for system, states in (
        (claims, [("ACTIVE", ahead(60)), ("ACTIVE", ahead(5))]),
        (fraud, [("ACTIVE", ago(2)), ("EXPIRED", ago(20))]),  # first: past expiry
        (hr, [("REVOKED", ahead(30)), ("ACTIVE", ahead(90))]),
        (support, [("ACTIVE", ago(1)), ("ROTATED", ago(40))]),
    ):
        identity = ver[system.id][2]
        for status, expires in states:
            db.add(
                RuntimeCredential(
                    runtime_identity_id=identity.id,
                    credential_key=f"seed-{uuid.uuid4().hex[:10]}",
                    key_hash=uuid.uuid4().hex,
                    status=status,
                    expires_at=expires,
                    revoked_at=ago(3) if status == "REVOKED" else None,
                    created_by="seed",
                )
            )
    db.commit()

    # ----------------------------------------------------------- compliance
    frameworks = {}
    for key, name in (
        ("nist-ai-rmf", "NIST AI RMF"),
        ("iso-42001", "ISO/IEC 42001"),
    ):
        fw = ControlFramework(framework_key=f"{key}-e2e", name=name, created_by="seed")
        db.add(fw)
        db.flush()
        frameworks[key] = fw
    reqs = []
    for fw_key, fw in frameworks.items():
        obj = ControlObjective(
            framework_id=fw.id, code="G1", title="Governance", category="Governance"
        )
        db.add(obj)
        db.flush()
        for k in range(6):
            r = ControlRequirement(
                objective_id=obj.id,
                requirement_key=f"{fw_key.split('-')[0].upper()}-{k + 1}",
                statement="Synthetic requirement",
            )
            db.add(r)
            db.flush()
            db.add(
                ControlMapping(
                    internal_requirement_id=r.id,
                    external_framework="NIST AI RMF"
                    if fw_key == "nist-ai-rmf"
                    else "ISO/IEC 42001",
                    external_requirement_id=f"{fw_key}-{k + 1}",
                    external_requirement_title=f"Synthetic mapping {k + 1}",
                )
            )
            reqs.append(r)
    # Map the earlier unmapped requirements too, so none is left without a framework.
    for r in (
        db.query(ControlRequirement)
        .filter(~ControlRequirement.id.in_([x.id for x in reqs]))
        .all()
    ):
        exists = (
            db.query(ControlMapping).filter_by(internal_requirement_id=r.id).first()
        )
        if not exists:
            db.add(
                ControlMapping(
                    internal_requirement_id=r.id,
                    external_framework="NIST AI RMF",
                    external_requirement_id=f"legacy-{r.requirement_key}",
                    external_requirement_title="Synthetic mapping",
                )
            )

    statuses = (
        ["SATISFIED"] * 5
        + ["PARTIALLY_SATISFIED"] * 2
        + ["NOT_SATISFIED"] * 2
        + ["NOT_ASSESSED"] * 2
        + ["EXCEPTION_APPROVED"]
    )
    for system in (support, fraud, contract, hr, marketing):
        for k, r in enumerate(reqs):
            status = statuses[(k + len(system.name)) % len(statuses)]
            db.add(
                ControlAssessment(
                    ai_system_id=system.id,
                    control_requirement_id=r.id,
                    applicability="REQUIRED",
                    status=status,
                    assessed_at=ago(rnd.uniform(1, 30)),
                    # a few satisfied controls have lapsed
                    valid_until=ago(3)
                    if status == "SATISFIED" and k % 7 == 0
                    else None,
                    evidence_refs=[{"type": "document", "ref": f"synthetic-{k}"}]
                    if status == "SATISFIED" and k % 3 != 0
                    else [],
                )
            )

    # Reviews: overdue, due soon, later. Exceptions expiring soon / lapsed.
    for system, due in (
        (support, ago(6)),
        (fraud, ago(2)),
        (contract, ahead(3)),
        (hr, ahead(9)),
        (marketing, ahead(13)),
        (claims, ahead(45)),
    ):
        db.add(
            GovernanceReview(
                ai_system_id=system.id,
                review_type="PERIODIC",
                status="REQUESTED",
                requested_by="seed",
                due_at=due,
            )
        )
    for system, until in ((fraud, ahead(4)), (support, ahead(10)), (contract, ago(2))):
        db.add(
            GovernanceException(
                ai_system_id=system.id,
                business_justification="Synthetic exception",
                status="APPROVED",
                requester="seed",
                approver="seed",
                valid_until=until,
                decided_at=ago(8),
            )
        )
    db.commit()
    print("Enrichment applied.")


if __name__ == "__main__":
    main()
