# ruff: noqa: F811
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.orm import Session
from test_payments import attempt, data, setup, submit  # noqa: F401

from flexvpn.schema import migration_heads


def test_phase3b_checkpoint_roundtrip_retains_order_storage_and_audit(
    engine, setup, data, legacy_inventory_schema
):
    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    with Session(engine) as session, session.begin():
        _, view = attempt(session, data)
    submit(engine, setup, data, view)

    def snapshot():
        with engine.connect() as connection:
            return {
                table: sorted(
                    connection.scalars(
                        text(
                            f"SELECT (to_jsonb(t) - ARRAY['discount_amount_rial', "
                            "'discount_snapshot_id', 'cash_real_money_rial', "
                            "'username_verified_at', 'traffic_unit_bytes', "
                            # 0040 (R11) adds the nullable `admins.removed_at`.
                            "'removed_at'])::text "
                            f"FROM {table} t"
                        )
                    )
                )
                for table in (
                    "users",
                    "telegram_identities",
                    "admins",
                    "admin_audit_logs",
                    "stored_files",
                    "service_orders",
                    "order_funding",
                    "wallet_holds",
                    "journal_entries",
                )
            }

    before = snapshot()
    new_tables = {
        "banks",
        "bank_destinations",
        "payment_policy_versions",
        "payment_attempts",
        "amount_reservations",
        "payment_receipts",
        "late_payment_claims",
    }
    try:
        command.downgrade(config, "0007_orders_wallet")
        assert not new_tables & set(inspect(engine).get_table_names())
        assert snapshot() == before
        command.upgrade(config, "head")
        command.upgrade(config, "head")
        command.check(config)
        assert snapshot() == before
        assert migration_heads() == frozenset({"0042_provider_compatibility"})
        for table in new_tables:
            for column in inspect(engine).get_columns(table):
                if column["name"].endswith("_rial"):
                    assert str(column["type"]) == "BIGINT"
        with engine.connect() as connection:
            assert {f"protect_{table}" for table in new_tables} <= set(
                connection.scalars(text("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal"))
            )
            definition = connection.scalar(
                text(
                    "SELECT pg_get_indexdef(indexrelid) FROM pg_index "
                    "WHERE indexrelid='uq_reservation_held_amount'::regclass"
                )
            )
            assert "destination_id, exact_amount_rial" in definition
            assert "held" in definition and "now()" not in definition
    finally:
        command.upgrade(config, "head")
