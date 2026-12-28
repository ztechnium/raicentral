"""Migration d4b7e1c0a9f3: float -> NUMERIC(38,12) and ledger opening balances."""

from __future__ import annotations

import uuid
from decimal import Decimal
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

from rai_gateway.core.config import settings

PREV = "d4e5f6a8b9c0"  # before currency + decimal + ledger migrations
HEAD = "d4b7e1c0a9f3"


@pytest.fixture()
def scratch():
    import os

    base = os.environ.get("TEST_DATABASE_URL", settings.database_url).split("?")[0]
    schema = f"mig_{uuid.uuid4().hex}"
    admin = create_engine(base)
    with admin.begin() as c:
        c.execute(text(f'CREATE SCHEMA "{schema}"'))
    url = f"{base}?options=-csearch_path%3D{schema}"
    cfg = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    prev = os.environ.get("TEST_DATABASE_URL")
    os.environ["TEST_DATABASE_URL"] = url
    try:
        yield cfg, create_engine(url)
    finally:
        if prev is None:
            os.environ.pop("TEST_DATABASE_URL", None)
        else:
            os.environ["TEST_DATABASE_URL"] = prev
        with admin.begin() as c:
            c.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))


def test_float_balances_become_exact_and_ledger_opens_balanced(scratch):
    cfg, engine = scratch
    command.upgrade(cfg, PREV)
    bid, wid, wid_empty = (str(uuid.uuid4()) for _ in range(3))
    with engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO runtime_budgets (id,name,scope_type,metric,limit_value,"
                "window_seconds,warning_threshold,effect_on_exceed,enforcement_mode,enabled) "
                "VALUES (:id,'legacy','ORGANIZATION','COST',100.1,3600,0.8,'DENY','BEST_EFFORT',true)"
            ),
            {"id": bid},
        )
        for w, usage, reserved in ((wid, 0.1 + 0.2, 1.5), (wid_empty, 0.0, 0.0)):
            c.execute(
                text(
                    "INSERT INTO runtime_budget_windows (id,budget_id,scope_type,scope_id,"
                    "window_start,window_end,usage_value,reserved_value,status) VALUES "
                    "(:id,:b,'ORGANIZATION',:s,now(),now(),:u,:r,'OK')"
                ),
                {"id": w, "b": bid, "u": usage, "r": reserved, "s": f"scope-{w}"},
            )

    command.upgrade(cfg, HEAD)
    with engine.begin() as c:
        limit, usage, reserved = c.execute(
            text(
                "SELECT b.limit_value, w.usage_value, w.reserved_value FROM runtime_budgets b "
                "JOIN runtime_budget_windows w ON w.budget_id=b.id WHERE w.id=:w"
            ),
            {"w": wid},
        ).one()
        assert limit == Decimal("100.1")
        assert usage == Decimal("0.3")  # 0.30000000000000004 rounded at 12 places
        assert reserved == Decimal("1.5")
        ledger = c.execute(
            text("SELECT budget_window_id, entry_type, usage_delta, reserved_delta, "
                 "currency_code FROM runtime_budget_ledger_entries")
        ).all()
        # One labelled opening balance for the non-empty window only; none invented.
        assert len(ledger) == 1
        assert ledger[0][1] == "OPENING_BALANCE" and str(ledger[0][0]) == wid
        assert (ledger[0][2], ledger[0][3]) == (usage, reserved)
        assert ledger[0][4] is None  # no currency guessed
        state = c.execute(
            text("SELECT currency_state FROM runtime_budgets WHERE id=:b"), {"b": bid}
        ).scalar_one()
        assert state == "LEGACY_UNSPECIFIED"

    command.downgrade(cfg, PREV)
    with engine.begin() as c:
        usage = c.execute(
            text("SELECT usage_value FROM runtime_budget_windows WHERE id=:w"), {"w": wid}
        ).scalar_one()
        assert usage == pytest.approx(0.3)
        assert (
            c.execute(
                text("SELECT to_regclass('runtime_budget_ledger_entries')")
            ).scalar_one()
            is None
        )


def test_window_migration_stamps_legacy_rules_fixed_and_guards_downgrade(scratch):
    cfg, engine = scratch
    command.upgrade(cfg, "d4b7e1c0a9f3")
    bid = str(uuid.uuid4())
    with engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO runtime_budgets (id,name,scope_type,metric,limit_value,"
                "window_seconds,warning_threshold,effect_on_exceed,enforcement_mode,enabled) "
                "VALUES (:id,'legacy','ORGANIZATION','ACTION_COUNT',5,86400,0.8,'DENY','BEST_EFFORT',true)"
            ),
            {"id": bid},
        )
    command.upgrade(cfg, "e5a1c3b7d9f2")
    with engine.begin() as c:
        row = c.execute(
            text("SELECT window_type, calendar_unit, timezone, warning_thresholds, "
                 "window_seconds FROM runtime_budgets WHERE id=:b"),
            {"b": bid},
        ).one()
        # Same semantics as before: epoch-aligned fixed 24h, thresholds derived.
        assert tuple(row) == ("FIXED", None, None, None, 86400)
        c.execute(
            text("UPDATE runtime_budgets SET window_type='LIFETIME', window_seconds=0 WHERE id=:b"),
            {"b": bid},
        )
    with pytest.raises(Exception, match="Cannot downgrade"):
        command.downgrade(cfg, "d4b7e1c0a9f3")
    with engine.begin() as c:
        c.execute(
            text("UPDATE runtime_budgets SET window_type='FIXED', window_seconds=86400 WHERE id=:b"),
            {"b": bid},
        )
    command.downgrade(cfg, "d4b7e1c0a9f3")  # allowed once nothing depends on the new types
