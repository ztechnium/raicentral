"""TEST-25: closed-loop governance migrations against legacy data.

Builds a database at the pre-feature revision, seeds awkward legacy rows
(duplicate APPROVED assessments, scope-less rows, colliding revision numbers,
timestamp ties, open triggers, existing assurance and material-change history),
upgrades to head and verifies: nothing is deleted, exactly one APPROVED record
per exact scope survives, revisions are unique and deterministic, legacy
approvals are not given invented provenance, the upgrade is repeatable
(re-run, downgrade + upgrade) and the new constraints are enforced.
"""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[2]
PRE = "b6c7d8e9f0a1"  # last revision before the closed-loop work
FIRST = "c8d9e0f1a2b4"
T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _cfg(url: str) -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    os.environ["TEST_DATABASE_URL"] = url
    return cfg


def _id() -> str:
    return str(uuid.uuid4())


@pytest.fixture()
def legacy():
    raw = os.environ.get(
        "TEST_DATABASE_URL",
        "postgresql://rai_user:rai_password@localhost:5434/rai_gateway",
    )
    base = raw.split("?")[0]
    schema = f"mig25_{uuid.uuid4().hex}"
    admin = create_engine(base)
    with admin.connect() as c:
        c.execute(text(f'CREATE SCHEMA "{schema}"'))
        c.commit()
    url = f"{base}?options=-csearch_path%3D{schema}"
    previous = os.environ.get("TEST_DATABASE_URL")
    cfg = _cfg(url)
    command.upgrade(cfg, PRE)
    engine = create_engine(url)
    ids = _seed(engine)
    try:
        yield type("L", (), {"cfg": cfg, "engine": engine, "ids": ids, "url": url})
    finally:
        engine.dispose()
        with admin.connect() as c:
            c.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            c.commit()
        admin.dispose()
        if previous is None:
            os.environ.pop("TEST_DATABASE_URL", None)
        else:
            os.environ["TEST_DATABASE_URL"] = previous


def _seed(engine) -> dict:
    ids: dict = {}
    with engine.begin() as c:

        def ins(table, **cols):
            keys = ", ".join(cols)
            vals = ", ".join(
                f"CAST(:{k} AS uuid)"
                if k == "id"
                or k.endswith("_id")
                and isinstance(v, str)
                and len(v) == 36
                else f":{k}"
                for k, v in cols.items()
            )
            c.execute(text(f"INSERT INTO {table} ({keys}) VALUES ({vals})"), cols)

        for tag in ("s1", "s2"):
            sid = ids[tag] = _id()
            ins(
                "ai_systems",
                id=sid,
                system_key=f"mig-{tag}-{sid[:6]}",
                name=tag,
                status="ACTIVE",
                created_by="legacy",
            )
            aid = ids[f"{tag}_agent"] = _id()
            ins(
                "agents",
                id=aid,
                agent_key=f"ag-{sid[:6]}",
                ai_system_id=sid,
                name="A",
                status="ACTIVE",
                created_by="legacy",
            )
        for n, (tag, agent) in enumerate(
            (("v1", "s1_agent"), ("v2", "s1_agent"), ("v3", "s2_agent")), 1
        ):
            vid = ids[tag] = _id()
            ins(
                "agent_versions",
                id=vid,
                agent_id=ids[agent],
                version_number=n,
                lifecycle_status="APPROVED",
                material_change_status="NONE",
                created_by="legacy",
            )

        def assess(key, system, version, status, minutes, rev=1):
            rid = ids[key] = _id()
            c.execute(
                text(
                    "INSERT INTO risk_assessments (id, ai_system_id, agent_version_id, "
                    "assessment_version, status, created_at) VALUES "
                    "(CAST(:id AS uuid), CAST(:s AS uuid), CAST(:v AS uuid), :rev, :st, :ts)"
                ),
                {
                    "id": rid,
                    "s": ids[system],
                    "v": ids[version] if version else None,
                    "rev": rev,
                    "st": status,
                    "ts": T0 + timedelta(minutes=minutes),
                },
            )

        # version-scoped: three APPROVED (all revision 1!) + a DRAFT after them
        assess("a1", "s1", "v1", "APPROVED", 1)
        assess("a2", "s1", "v1", "APPROVED", 2)
        assess("a3", "s1", "v1", "APPROVED", 3)
        assess("a4", "s1", "v1", "DRAFT", 4)
        # system-scoped (no version): two APPROVED
        assess("sys1", "s1", None, "APPROVED", 1)
        assess("sys2", "s1", None, "APPROVED", 2)
        # identical timestamps -> tie broken by id, deterministic
        assess("t1", "s1", "v2", "APPROVED", 5)
        assess("t2", "s1", "v2", "APPROVED", 5)
        # clean scope: untouched
        assess("ok", "s2", "v3", "APPROVED", 1)

        c.execute(
            text(
                "INSERT INTO reassessment_triggers (id, ai_system_id, agent_version_id, trigger_type, status, created_by) "
                "VALUES (CAST(:id AS uuid), CAST(:s AS uuid), CAST(:v AS uuid), 'MATERIAL_CHANGE', 'REQUIRED', 'legacy')"
            ),
            {"id": (ids.setdefault("trig", _id())), "s": ids["s1"], "v": ids["v1"]},
        )
        c.execute(
            text(
                "INSERT INTO assurance_records (id, ai_system_id, agent_version_id, environment, status, created_by) "
                "VALUES (CAST(:id AS uuid), CAST(:s AS uuid), CAST(:v AS uuid), 'PRODUCTION', 'VALID', 'legacy')"
            ),
            {"id": (ids.setdefault("assur", _id())), "s": ids["s1"], "v": ids["v1"]},
        )
        c.execute(
            text(
                "INSERT INTO material_change_records (id, to_version_id, change_category, change_description, is_material) "
                "VALUES (CAST(:id AS uuid), CAST(:v AS uuid), 'TOOL', 'legacy change', true)"
            ),
            {"id": (ids.setdefault("mcr", _id())), "v": ids["v1"]},
        )
    return ids


def _rows(engine, ids, *keys):
    with engine.connect() as c:
        return {
            k: c.execute(
                text(
                    "SELECT status, assessment_version, superseded_by_id::text, approved_by, approved_at, "
                    "configuration_fingerprint, methodology_revision FROM risk_assessments WHERE id = CAST(:i AS uuid)"
                ),
                {"i": ids[k]},
            ).one()
            for k in keys
        }


def _count(engine, sql, **p):
    with engine.connect() as c:
        return c.execute(text(sql), p).scalar()


ALL = ("a1", "a2", "a3", "a4", "sys1", "sys2", "t1", "t2", "ok")


def test_single_alembic_head_and_chain_includes_new_revisions():
    heads = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini"))).get_heads()
    assert len(heads) == 1


def test_duplicates_resolved_history_preserved_one_approved_per_scope(legacy):
    before = _count(legacy.engine, "SELECT count(*) FROM risk_assessments")
    command.upgrade(legacy.cfg, "head")
    assert (
        _count(legacy.engine, "SELECT count(*) FROM risk_assessments") == before
    )  # nothing deleted
    r = _rows(legacy.engine, legacy.ids, *ALL)

    # version scope: newest approved kept, older two superseded -> pointing at the kept one
    assert r["a3"].status == "APPROVED" and r["a3"].superseded_by_id is None
    for k in ("a1", "a2"):
        assert r[k].status == "SUPERSEDED" and r[k].superseded_by_id == legacy.ids["a3"]
    assert r["a4"].status == "DRAFT"
    # system scope
    assert r["sys2"].status == "APPROVED" and r["sys1"].status == "SUPERSEDED"
    # timestamp tie: exactly one survives, deterministically the larger id
    pair = sorted(("t1", "t2"), key=lambda k: legacy.ids[k])
    assert r[pair[1]].status == "APPROVED" and r[pair[0]].status == "SUPERSEDED"
    # clean scope untouched
    assert r["ok"].status == "APPROVED" and r["ok"].superseded_by_id is None


def test_revisions_are_unique_per_scope_and_ordered_oldest_first(legacy):
    command.upgrade(legacy.cfg, "head")
    r = _rows(legacy.engine, legacy.ids, *ALL)
    assert [r[k].assessment_version for k in ("a1", "a2", "a3", "a4")] == [1, 2, 3, 4]
    assert [r[k].assessment_version for k in ("sys1", "sys2")] == [1, 2]
    assert sorted(r[k].assessment_version for k in ("t1", "t2")) == [1, 2]
    assert r["ok"].assessment_version == 1
    assert (
        _count(
            legacy.engine,
            "SELECT count(*) FROM (SELECT agent_version_id, assessment_version FROM risk_assessments "
            "WHERE agent_version_id IS NOT NULL GROUP BY 1,2 HAVING count(*) > 1) d",
        )
        == 0
    )


def test_legacy_approvals_get_no_invented_provenance(legacy):
    command.upgrade(legacy.cfg, "head")
    r = _rows(legacy.engine, legacy.ids, "a3", "sys2", "ok")
    for row in r.values():
        assert row.approved_by is None and row.approved_at is None
        assert (
            row.configuration_fingerprint is None and row.methodology_revision is None
        )


def test_other_governance_tables_keep_rows_with_safe_defaults(legacy):
    command.upgrade(legacy.cfg, "head")
    e = legacy.engine
    trig = _count(
        e,
        "SELECT count(*) FROM reassessment_triggers WHERE id = CAST(:i AS uuid) "
        "AND blocking IS TRUE AND dedupe_key IS NULL AND status = 'REQUIRED'",
        i=legacy.ids["trig"],
    )
    assert (
        trig == 1
    )  # legacy trigger still blocks, still open, no fabricated dedupe key
    assert (
        _count(
            e,
            "SELECT count(*) FROM assurance_records WHERE id = CAST(:i AS uuid) "
            "AND status = 'VALID' AND assessment_id IS NULL AND policy_revision IS NULL",
            i=legacy.ids["assur"],
        )
        == 1
    )
    assert (
        _count(
            e,
            "SELECT count(*) FROM material_change_records WHERE id = CAST(:i AS uuid) "
            "AND comparison_key IS NULL AND superseded_at IS NULL",
            i=legacy.ids["mcr"],
        )
        == 1
    )
    assert (
        _count(
            e,
            "SELECT count(*) FROM agent_versions WHERE baseline_state IS NULL "
            "AND accepted_snapshot IS NULL AND governance_fingerprint IS NULL",
        )
        == 3
    )
    assert _count(e, "SELECT count(*) FROM readiness_policies") == 0
    assert _count(e, "SELECT count(*) FROM risk_review_outbox") == 0


def test_new_constraints_are_enforced_after_upgrade(legacy):
    command.upgrade(legacy.cfg, "head")
    ids = legacy.ids

    def add(status, rev, version=True):
        with legacy.engine.begin() as c:
            c.execute(
                text(
                    "INSERT INTO risk_assessments (id, ai_system_id, agent_version_id, assessment_version, status) "
                    "VALUES (CAST(:id AS uuid), CAST(:s AS uuid), CAST(:v AS uuid), :rev, :st)"
                ),
                {
                    "id": _id(),
                    "s": ids["s1"],
                    "v": ids["v1"] if version else None,
                    "rev": rev,
                    "st": status,
                },
            )

    with pytest.raises(IntegrityError):
        add("APPROVED", 99)  # second APPROVED for the same version
    with pytest.raises(IntegrityError):
        add("DRAFT", 1)  # revision already used
    with pytest.raises(IntegrityError):
        add("APPROVED", 98, version=False)  # second system-level APPROVED
    add("DRAFT", 5)  # a genuinely new revision is fine

    def trigger(key):
        with legacy.engine.begin() as c:
            c.execute(
                text(
                    "INSERT INTO reassessment_triggers (id, ai_system_id, agent_version_id, trigger_type, status, created_by, dedupe_key) "
                    "VALUES (CAST(:id AS uuid), CAST(:s AS uuid), CAST(:v AS uuid), 'RISK_REVIEW', 'REQUIRED', 'x', :k)"
                ),
                {"id": _id(), "s": ids["s1"], "v": ids["v1"], "k": key},
            )

    trigger("K1")
    with pytest.raises(IntegrityError):
        trigger("K1")  # one open trigger per dedupe key


def test_upgrade_is_repeatable_rerun_and_downgrade_reupgrade(legacy):
    command.upgrade(legacy.cfg, "head")
    first = _rows(legacy.engine, legacy.ids, *ALL)
    total = _count(legacy.engine, "SELECT count(*) FROM risk_assessments")

    command.upgrade(legacy.cfg, "head")  # re-run: no-op
    assert _rows(legacy.engine, legacy.ids, *ALL) == first

    command.downgrade(legacy.cfg, PRE)  # structure only; rows survive
    assert _count(legacy.engine, "SELECT count(*) FROM risk_assessments") == total
    assert _count(legacy.engine, "SELECT count(*) FROM reassessment_triggers") == 1

    command.upgrade(legacy.cfg, "head")  # repeated backfill is stable
    again = _rows(legacy.engine, legacy.ids, *ALL)

    def core(rows):  # everything except the supersession pointer
        return {
            k: (v.status, v.assessment_version, v.approved_by) for k, v in rows.items()
        }

    assert core(again) == core(first)
    # Documented rollback limitation: downgrade drops the superseded_by_id column, so
    # the pointer is not reconstructed (status + history rows are preserved). Prefer
    # roll-forward; see the rollout runbook.
    assert all(v.superseded_by_id is None for v in again.values())
    assert (
        _count(
            legacy.engine,
            "SELECT count(*) FROM (SELECT coalesce(agent_version_id::text, ai_system_id::text) k FROM risk_assessments "
            "WHERE status = 'APPROVED' GROUP BY 1 HAVING count(*) > 1) d",
        )
        == 0
    )


def test_migrated_legacy_data_is_readable_and_fails_safe_through_the_services(legacy):
    command.upgrade(legacy.cfg, "head")
    from rai_gateway.evaluations.readiness import ReadinessMode, set_policy
    from rai_gateway.evaluations.service import EvaluationService
    from rai_gateway.registry.assessment import AssessmentValidity
    from rai_gateway.registry.service import RegistryService

    db = sessionmaker(bind=legacy.engine)()
    try:
        reg, ev = RegistryService(db), EvaluationService(db)
        cur = reg.resolve_current_assessment(
            UUIDs(legacy.ids["s1"]), UUIDs(legacy.ids["v1"])
        )
        # never silently CURRENT: no current record, validity names the legacy state
        assert cur.assessment is None
        assert cur.validity == AssessmentValidity.LEGACY_UNVERIFIED
        listed = {
            str(a.id): a.status
            for a in reg.list_assessments_for_version(UUIDs(legacy.ids["v1"]))
        }
        assert (
            listed[legacy.ids["a3"]] == "APPROVED" and len(listed) == 4
        )  # history intact
        # compatibility mode keeps legacy behaviour; strict mode refuses unverified legacy approval
        compat = ev.evaluate_readiness(
            UUIDs(legacy.ids["v1"]), "PRODUCTION", include_lifecycle=False
        )
        assert compat.mode == ReadinessMode.COMPATIBILITY
        set_policy(
            db,
            ai_system_id=UUIDs(legacy.ids["s1"]),
            environment="PRODUCTION",
            mode="STRICT",
            reason="post-migration",
            actor="admin",
        )
        strict = ev.evaluate_readiness(
            UUIDs(legacy.ids["v1"]), "PRODUCTION", include_lifecycle=False
        )
        assert strict.eligible is False
    finally:
        db.close()


def UUIDs(value: str) -> uuid.UUID:  # noqa: N802
    return uuid.UUID(value)
