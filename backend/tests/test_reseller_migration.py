# ruff: noqa: F811
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_orders_wallet import data  # noqa: F401

from flexvpn.models import Admin, Installation, OrderResellerQuote, Reseller, ServiceOrder
from flexvpn.schema import migration_heads

pytestmark = pytest.mark.integration
PREVIOUS = "0020_admin_core_scope"


def config():
    return Config(str(Path(__file__).parents[1] / "alembic.ini"))


def test_roundtrip_head_and_drift(engine):
    assert engine.url.database.startswith("flexvpn_migration_")
    command.downgrade(config(), PREVIOUS)
    names = set(inspect(engine).get_table_names())
    assert not {"resellers", "reseller_prices", "order_reseller_quotes"} & names
    with engine.connect() as connection:
        keys = set(connection.scalars(text("SELECT key FROM permissions")))
    assert not {"orders.read", "resellers.read", "resellers.manage"} & keys
    command.upgrade(config(), "head")
    command.check(config())
    assert migration_heads() == frozenset({"0037_chat_retention_settings"})


def test_existing_orders_and_grants_are_preserved(engine, data, phase2_owner):
    from paid_fixtures import create_order

    from flexvpn import orders

    with Session(engine) as s, s.begin():
        order = create_order(
            s,
            data.actor,
            key=str(uuid4()),
            data=orders.OrderInput(
                product_id=data.product_id, beneficiary_user_id=data.actor.user_id
            ),
        )
        before = {
            c: v for c, v in vars(s.get(ServiceOrder, order.id)).items() if not c.startswith("_")
        }
    command.downgrade(config(), PREVIOUS)
    with engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT selling_price_rial, service_amount_rial, price_policy "
                "FROM service_orders WHERE id = :id"
            ),
            {"id": order.id},
        ).one()
    assert tuple(row) == (
        before["selling_price_rial"],
        before["service_amount_rial"],
        "catalog_version",
    )
    command.upgrade(config(), "head")
    with Session(engine) as s:
        after = s.get(ServiceOrder, order.id)
        assert after.price_policy == "catalog_version"
        assert s.get(OrderResellerQuote, order.id) is None
        assert after.service_amount_rial == before["service_amount_rial"]
        owner = s.scalar(select(Installation.owner_admin_id))
        assert s.get(Admin, owner) is not None


def test_downgrade_refuses_to_discard_reseller_history(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        s.add(
            Reseller(
                user_id=data.actor.user_id,
                active=True,
                revision=1,
                changed_by_admin_id=phase2_owner.principal.admin_id,
            )
        )
    with pytest.raises(DBAPIError, match="forward recovery"):
        command.downgrade(config(), PREVIOUS)
    with engine.connect() as connection:
        version = connection.scalar(text("SELECT version_num FROM alembic_version"))
    assert version == "0037_chat_retention_settings"
