# ruff: noqa: F811
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_gifts import confirm
from test_orders_wallet import credit, data  # noqa: F401

from flexvpn import inventory
from flexvpn.models import GiftConfirmation, JournalEntry
from flexvpn.schema import migration_heads


def config():
    return Config(str(Path(__file__).parents[1] / "alembic.ini"))


def test_disposable_empty_upgrade_roundtrip_and_drift(engine):
    assert engine.url.database.startswith("flexvpn_migration_")
    command.downgrade(config(), "base")
    command.upgrade(config(), "0012_gift_flows")
    assert "product_inventory" not in inspect(engine).get_table_names()
    command.upgrade(config(), "head")
    assert migration_heads() == frozenset({"0042_provider_compatibility"})
    command.check(config())
    command.downgrade(config(), "base")
    command.upgrade(config(), "head")
    command.check(config())


def test_upgrade_preserves_d3_financial_gift_audit_history(engine, data, legacy_inventory_schema):
    with Session(engine) as s, s.begin():
        credit(s, data, cash=500001)
        oid = confirm(s, data).order_id
    tables = [
        name
        for name in inspect(engine).get_table_names()
        if name not in {"alembic_version", "permissions"}
    ]
    with engine.connect() as c:
        before = {
            t: c.execute(text(f'SELECT to_jsonb(t) FROM "{t}" t ORDER BY to_jsonb(t)::text')).all()
            for t in tables
        }
    command.upgrade(config(), "head")
    command.check(config())
    with engine.connect() as c:
        after = {
            t: c.execute(text(f'SELECT to_jsonb(t) FROM "{t}" t ORDER BY to_jsonb(t)::text')).all()
            for t in tables
        }
    for table in ("product_versions", "service_orders"):  # P5 Part 3 adds the defaulted unit
        after[table] = [
            ({k: v for k, v in row[0].items() if k != "traffic_unit_bytes"},)
            for row in after[table]
        ]
    # Phase 5-B1 adds defaulted scope/version; 0034 (G4) adds nullable archive columns.
    added = {"scope", "version", "archived_at", "archived_by_admin_id"}
    for table in ("roles", "role_permissions"):
        after[table] = [
            ({k: v for k, v in row[0].items() if k not in added},) for row in after[table]
        ]
    # 0040 (R11) adds the nullable `admins.removed_at`; no earlier admin is removed.
    assert all(row[0].get("removed_at") is None for row in after["admins"])
    after["admins"] = [
        ({k: v for k, v in row[0].items() if k != "removed_at"},) for row in after["admins"]
    ]
    assert before == after
    with Session(engine) as s:
        assert s.get(GiftConfirmation, oid)
        assert s.scalar(select(JournalEntry).where(JournalEntry.status == "posted"))


def test_d4_history_retained_and_downgrade_refused(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        inventory.configure(
            s,
            phase2_owner.principal,
            data.product_id,
            key="stock",
            data=inventory.InventoryInput(enabled=True, add_units=1),
        )
    with pytest.raises(DBAPIError, match="D.4 history"):
        command.downgrade(config(), "0012_gift_flows")
    with pytest.raises(DBAPIError), engine.begin() as c:
        c.execute(text("DELETE FROM inventory_events"))
