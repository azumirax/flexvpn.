# ruff: noqa: F811
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, select, text
from sqlalchemy.orm import Session
from test_payments import attempt, data, setup, submit  # noqa: F401

from flexvpn.models import PaymentReceipt
from flexvpn.schema import migration_heads


def test_phase3c_checkpoint_retains_payment_receipts_and_prior_history(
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
                            "'discount_snapshot_id', 'cash_real_money_rial', 'topup_id', "
                            "'traffic_unit_bytes'])::text "
                            f"FROM {table} t"
                        )
                    )
                )
                for table in [
                    "service_orders",
                    "order_funding",
                    "wallet_holds",
                    "payment_attempts",
                    "payment_receipts",
                    "amount_reservations",
                    "stored_files",
                    "admin_audit_logs",
                    "journal_entries",
                ]
            }

    before = snapshot()
    command.downgrade(config, "0008_payment_foundation")
    assert "sms_events" not in inspect(engine).get_table_names()
    assert snapshot() == before
    command.upgrade(config, "head")
    command.check(config)
    assert snapshot() == before
    assert migration_heads() == frozenset({"0037_chat_retention_settings"})
    with Session(engine) as session:
        assert session.scalar(select(PaymentReceipt.id))


def test_financial_schema_single_use_constraints(engine):
    indexes = inspect(engine)
    assert any(
        c["column_names"] == ["device_id", "gateway_event_id"]
        for c in indexes.get_unique_constraints("sms_events")
    )
    assert any(
        c["column_names"] == ["device_id", "message_id"]
        for c in indexes.get_unique_constraints("sms_events")
    )
    assert indexes.get_pk_constraint("sms_evidence_consumptions")["constrained_columns"] == [
        "event_id"
    ]
    assert any(
        c["column_names"] == ["checksum_sha256"]
        for c in indexes.get_unique_constraints("payment_receipt_consumptions")
    )
    assert any(
        c["column_names"] == ["attempt_id"]
        for c in indexes.get_unique_constraints("payment_reviews")
    )
    assert any(
        c["column_names"] == ["order_id"]
        for c in indexes.get_unique_constraints("payment_allocations")
    )
    assert indexes.get_pk_constraint("order_settlements")["constrained_columns"] == ["order_id"]
