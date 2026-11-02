# ruff: noqa: F811
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_gifts import confirm
from test_orders_wallet import data  # noqa: F401

from flexvpn.models import GiftConfirmation
from flexvpn.schema import migration_heads


def config():
    return Config(str(Path(__file__).parents[1] / "alembic.ini"))


def test_gift_disposable_roundtrip_and_drift(engine, monkeypatch):
    name = "flexvpn_gifts_migration_test"
    admin = create_engine(engine.url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.exec_driver_sql(f"CREATE DATABASE {name}")
    migration = create_engine(engine.url.set(database=name))
    monkeypatch.setenv("FLEXVPN_DATABASE_URL", migration.url.render_as_string(hide_password=False))
    try:
        command.upgrade(config(), "0011_refunds_reversals")
        assert "gift_confirmations" not in inspect(migration).get_table_names()
        command.upgrade(config(), "head")
        assert migration_heads() == frozenset({"0037_chat_retention_settings"})
        command.check(config())
        command.downgrade(config(), "0011_refunds_reversals")
        command.upgrade(config(), "head")
        command.check(config())
        command.downgrade(config(), "base")
        command.upgrade(config(), "head")
        command.check(config())
    finally:
        migration.dispose()
        with admin.connect() as c:
            c.exec_driver_sql(f"DROP DATABASE {name} WITH (FORCE)")
        admin.dispose()


def test_gift_history_retained(engine, data, legacy_inventory_schema):
    with Session(engine) as s, s.begin():
        oid = confirm(s, data).order_id
    command.upgrade(config(), "head")
    with pytest.raises(DBAPIError, match="history requires"):
        command.downgrade(config(), "0011_refunds_reversals")
    for query in [
        "DELETE FROM gift_confirmations",
        "UPDATE gift_confirmations SET recipient_username='tampered'",
        "DELETE FROM service_orders",
    ]:
        with pytest.raises(DBAPIError), engine.begin() as c:
            c.execute(text(query))
    with Session(engine) as s:
        assert s.get(GiftConfirmation, oid).recipient_telegram_id == 222


def test_sql_gift_funding_guard(engine, data):
    from paid_fixtures import prepare_version

    with Session(engine) as s, s.begin():
        prepare_version(s, data.version_id)
        oid = confirm(s, data).order_id
    with pytest.raises(DBAPIError, match="promotional"), engine.begin() as c:
        c.execute(
            text("""INSERT INTO order_funding(order_id, mode, service_amount_rial,
            cash_contribution_rial,promotional_contribution_rial,bank_base_remainder_rial)
            VALUES (:oid,'combined',500001,0,500001,0)"""),
            {"oid": oid},
        )


def test_sql_raw_gift_order_requires_confirmation(engine, data):
    with pytest.raises(DBAPIError, match="confirmation required"), engine.begin() as c:
        c.execute(
            text("""INSERT INTO service_orders(id,purchaser_user_id,beneficiary_user_id,kind,
            product_id,product_version_id,traffic_bytes,duration_days,selling_price_rial,
            cost_per_gb_rial,service_amount_rial) VALUES (:id,:buyer,:recipient,'purchase',
            :product,:version,10000000001,30,500001,15000,500001)"""),
            {
                "id": uuid4(),
                "buyer": data.actor.user_id,
                "recipient": data.recipient.user_id,
                "product": data.product_id,
                "version": data.version_id,
            },
        )


def test_legacy_financial_history_is_not_rewritten(engine, data, phase2_owner, historical_scopes):
    from test_promotions_controls import grant

    from flexvpn.models import OrderFunding, ServiceOrder, WalletHold
    from flexvpn.promotions import allocate_promotional

    command.downgrade(config(), "0011_refunds_reversals")
    with Session(engine) as s, s.begin():
        grant(s, phase2_owner, data.actor.user_id, 500001)
        order = ServiceOrder(
            purchaser_user_id=data.actor.user_id,
            beneficiary_user_id=data.recipient.user_id,
            kind="purchase",
            product_id=data.product_id,
            product_version_id=data.version_id,
            traffic_bytes=10000000001,
            duration_days=30,
            selling_price_rial=500001,
            cost_per_gb_rial=15000,
            service_amount_rial=500001,
        )
        s.add(order)
        s.flush()
        oid = order.id
        s.add(
            OrderFunding(
                order_id=oid,
                mode="bonus",
                service_amount_rial=500001,
                cash_contribution_rial=0,
                promotional_contribution_rial=500001,
                bank_base_remainder_rial=0,
            )
        )
        hold = WalletHold(
            order_id=oid, user_id=data.actor.user_id, source="promotional", amount_rial=500001
        )
        s.add(hold)
        s.flush()
        allocate_promotional(s, hold)
        order.status = "reserved"
    command.upgrade(config(), "head")
    command.check(config())
    with Session(engine) as s:
        assert s.get(OrderFunding, oid).promotional_contribution_rial == 500001
        assert s.get(ServiceOrder, oid).status == "reserved"
        assert s.get(GiftConfirmation, oid) is None
