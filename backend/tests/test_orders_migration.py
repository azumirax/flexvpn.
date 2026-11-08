from pathlib import Path

from alembic import command
from alembic.config import Config
from paid_fixtures import availability
from sqlalchemy import inspect, text
from sqlalchemy.orm import Session
from test_orders_wallet import credit, data, make_order  # noqa: F401

from flexvpn import orders
from flexvpn.schema import migration_heads


def test_phase3a_roundtrip_retains_ledger_and_customer_audit(
    engine,
    data,  # noqa: F811
    legacy_inventory_schema,
):
    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    with Session(engine) as session, session.begin():
        credit(session, data, cash=500_001)
        order = make_order(session, data)
        orders.reserve_funding(
            session,
            data.actor,
            order.id,
            key="fund",
            mode="cash",
            verification=availability(session, order.id),
        )
        orders.close_order(session, data.actor, order.id, key="close")

    def snapshot():
        with engine.connect() as connection:
            return {
                table: sorted(
                    connection.scalars(
                        text(
                            # 0027's unit column exists only at head; downgrades remove it and
                            # re-upgrades restore the historic decimal default (asserted below).
                            # 0040 (R11) adds the nullable `admins.removed_at`.
                            f"SELECT (to_jsonb(t) - 'username_verified_at' - 'traffic_unit_bytes'"
                            f" - 'removed_at')::text FROM {table} t"
                        )
                    )
                )
                for table in (
                    "users",
                    "telegram_identities",
                    "admins",
                    "admin_audit_logs",
                    "product_versions",
                    "ledger_accounts",
                    "journal_entries",
                    "journal_lines",
                )
            }

    before = snapshot()
    try:
        command.downgrade(config, "0006_core_reliability")
        assert not {"service_orders", "order_funding", "wallet_accounts", "wallet_holds"} & set(
            inspect(engine).get_table_names()
        )
        assert snapshot() == before
        command.upgrade(config, "head")
        command.upgrade(config, "head")
        command.check(config)
        assert migration_heads() == frozenset({"0042_provider_compatibility"})
        assert snapshot() == before
        with engine.connect() as connection:
            assert set(
                connection.scalars(text("SELECT traffic_unit_bytes FROM product_versions"))
            ) == {1_000_000_000}
        for table in ("service_orders", "order_funding", "wallet_holds"):
            for column in inspect(engine).get_columns(table):
                if column["name"].endswith("_rial"):
                    assert str(column["type"]) == "BIGINT"
        with engine.connect() as connection:
            assert {
                "protect_wallet_accounts",
                "check_wallet_posting",
                "protect_service_orders",
                "protect_order_funding",
                "protect_wallet_holds",
                "coherent_order_funding",
                "coherent_funding_holds",
                "coherent_hold_funding",
            } <= set(
                connection.scalars(text("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal"))
            )
    finally:
        command.upgrade(config, "head")
