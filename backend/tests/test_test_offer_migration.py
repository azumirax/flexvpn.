from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_test_offers import foundation  # noqa: F401

from flexvpn import test_offers
from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.schema import migration_heads


def config():
    return Config(str(Path(__file__).parents[1] / "alembic.ini"))


def test_empty_disposable_roundtrip(engine):
    assert engine.url.database.startswith("flexvpn_migration_")
    assert migration_heads() == frozenset({"0050_service_end_safety"})
    command.downgrade(config(), "base")
    command.upgrade(config(), "0013_renew_inventory_alerts")
    assert "test_grants" not in inspect(engine).get_table_names()
    command.upgrade(config(), "head")
    command.check(config())
    command.downgrade(config(), "base")
    command.upgrade(config(), "head")
    command.check(config())


def test_upgrade_preserves_legacy_trials_and_all_existing_rows(engine, phase2_owner):
    from uuid import uuid4

    command.downgrade(config(), "0013_renew_inventory_alerts")
    # Historical schema fixtures use reflected tables, never the current ORM schema.
    from datetime import UTC, datetime

    from sqlalchemy import MetaData

    metadata = MetaData()
    metadata.reflect(engine)
    ids = {
        name: uuid4()
        for name in (
            "user",
            "connection",
            "group",
            "policy",
            "sub",
            "source",
            "term",
            "op",
            "grant",
        )
    }
    with engine.begin() as c:

        def insert(table, **values):
            c.execute(metadata.tables[table].insert().values(**values))

        insert("users", id=ids["user"])
        insert(
            "provider_connections",
            id=ids["connection"],
            provider_type="pasarguard",
            name="legacy",
            endpoint="https://example.test",
            secret_ref="secret://legacy",
        )
        insert(
            "provider_groups",
            id=ids["group"],
            provider_connection_id=ids["connection"],
            external_id="9",
            name="legacy",
        )
        insert(
            "trial_policies",
            id=ids["policy"],
            name="legacy",
            traffic_bytes=1000,
            duration_days=2,
            max_per_user=1,
        )
        insert(
            "subscriptions",
            id=ids["sub"],
            user_id=ids["user"],
            kind="trial",
            state="provisioning",
            provider_connection_id=ids["connection"],
            provider_group_id=ids["group"],
        )
        insert(
            "subscription_terms",
            id=ids["term"],
            subscription_id=ids["sub"],
            grant_kind="trial",
            source_ref=ids["source"],
            traffic_bytes=1000,
            duration_days=2,
            carried_bytes=0,
            resulting_bytes=1000,
            effective_at=datetime.now(UTC),
        )
        insert(
            "provider_operations",
            id=ids["op"],
            subscription_id=ids["sub"],
            business_key=ids["source"],
            term_id=ids["term"],
            operation_type="provision",
            status="pending",
        )
        insert(
            "trial_grants",
            id=ids["grant"],
            user_id=ids["user"],
            policy_id=ids["policy"],
            policy_version=1,
            traffic_bytes=1000,
            duration_days=2,
            max_per_user=1,
            issuance_number=1,
            source_ref=ids["source"],
            subscription_id=ids["sub"],
        )
    tables = [t for t in inspect(engine).get_table_names() if t != "alembic_version"]

    def snapshot():
        with engine.connect() as c:
            result = {}
            for table in tables:
                rows = (
                    c.execute(
                        text(f'SELECT to_jsonb(t) FROM "{table}" t ORDER BY to_jsonb(t)::text')
                    )
                    .scalars()
                    .all()
                )
                for row in rows:
                    if table == "subscription_terms" and "duration_days" in row:
                        row["duration_seconds"] = row.pop("duration_days") * 86400
                    if table == "provider_groups":
                        row.pop("verified_at", None)
                        row.pop("verified_origin", None)
                        # 0042 (Issue #83), nullable; no earlier group is marked removed.
                        assert row.pop("removed_at", None) is None
                    if table == "inventory_events":
                        row.pop("manual_service_id", None)
                    if table in {"roles", "role_permissions"}:
                        row.pop("scope", None)  # Phase 5-B1 defaults
                        row.pop("version", None)
                        row.pop("archived_at", None)  # 0034 (G4), nullable
                        row.pop("archived_by_admin_id", None)
                    if table == "admins":
                        # 0040 (R11), nullable; no earlier admin is removed.
                        assert row.pop("removed_at", None) is None
                    if table == "provider_connections":
                        # 0041 (R9) backfills new_services from enabled; archived_at is nullable.
                        assert row.pop("new_services", row["enabled"]) == row["enabled"]
                        assert row.pop("archived_at", None) is None
                        # 0049 (Issue #110): no subscription addresses before it.
                        assert row.pop("subscription_bases", []) == []
                    if table == "subscriptions":
                        # 0049 (Issue #110), nullable; no earlier service was added from a panel.
                        assert row.pop("imported_at", None) is None
                result[table] = rows
            return result

    before = snapshot()
    for term in before["subscription_terms"]:
        term["validity_start"] = "first_connection"
    # Later migrations add permission keys; every pre-existing row must remain byte-for-byte stable.
    before["permissions"].extend(
        {"key": key}
        for key in (
            "bot_appearance.manage",
            "support_tickets.read",
            "support_tickets.manage",
            "orders.read",
            "resellers.read",
            "resellers.manage",
            "subscriptions.manual_free",
            "business_dashboard.read",
            "reports.export",
            "backups.read",
            "backups.manage",
            "backups.restore",
            "maintenance.manage",
            "content.manage",
            "wallet_settings.manage",
            "branding.manage",
        )
    )
    # 0050 (spec §6.7): the refund feature and its permission keys were withdrawn.
    before["permissions"] = [
        row for row in before["permissions"] if not row["key"].startswith("refunds.")
    ]
    before["permissions"].sort(key=lambda row: row["key"])
    command.upgrade(config(), "head")
    command.check(config())
    assert before == snapshot()
    with engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM trial_grants")).scalar() == 1
        assert c.execute(text("SELECT count(*) FROM test_grants")).scalar() == 0


def test_new_history_blocks_downgrade(engine, foundation):  # noqa: F811
    user, _, offers = foundation
    with Session(engine) as s, s.begin():
        from uuid import uuid4

        test_offers.claim(s, VerifiedCustomerPrincipal(user), offers[0], source_id=uuid4())
    with pytest.raises(DBAPIError, match="E.1 history"):
        command.downgrade(config(), "0013_renew_inventory_alerts")
    with engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM test_grants")).scalar() == 1
