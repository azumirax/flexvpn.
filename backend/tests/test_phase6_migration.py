from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from flexvpn.access import PermissionCode
from flexvpn.models import Permission
from flexvpn.schema import migration_heads


def config() -> Config:
    return Config(str(Path(__file__).parents[1] / "alembic.ini"))


def _definition(engine, name: str) -> str:
    with engine.connect() as connection:
        return connection.scalar(text(f"SELECT pg_get_functiondef('{name}'::regproc)"))


def test_phase6_schema_guards_and_exact_roundtrip(engine):
    assert engine.url.database and engine.url.database.startswith("flexvpn_migration_")
    assert migration_heads() == frozenset({"0024_phase6_customer_wallet"})
    command.downgrade(config(), "0023_phase5_b3_management")
    tables = set(inspect(engine).get_table_names())
    assert not {"wallet_topups", "wallet_transfers", "payment_acknowledgements"} & tables
    previous = {
        name: _definition(engine, name)
        for name in ("validate_payment_insert", "check_payment_settlement")
    }
    assert "wallet_topups" not in previous["check_payment_settlement"]
    columns = {c["name"]: c for c in inspect(engine).get_columns("payment_attempts")}
    assert "topup_id" not in columns and columns["order_id"]["nullable"] is False
    command.upgrade(config(), "head")
    tables = set(inspect(engine).get_table_names())
    assert {
        "wallet_topups",
        "wallet_transfers",
        "payment_acknowledgements",
        "payment_support_handoffs",
    } <= tables
    assert "wallet_topups" in _definition(engine, "check_payment_settlement")
    with Session(engine) as session:
        assert session.get(Permission, PermissionCode.WALLET_SETTINGS_MANAGE.value) is not None
        triggers = set(
            session.scalars(
                text(
                    "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal AND tgname IN "
                    "('protect_wallet_topups','financial_wallet_topups','protect_wallet_transfers',"
                    "'coherent_wallet_transfers','protect_payment_acknowledgements',"
                    "'protect_payment_support_handoffs')"
                )
            )
        )
        assert len(triggers) == 6
    command.check(config())
    # A second downgrade restores the exact previous guard definitions.
    command.downgrade(config(), "0023_phase5_b3_management")
    for name, body in previous.items():
        assert _definition(engine, name) == body
    command.upgrade(config(), "head")


def test_downgrade_refuses_to_discard_phase6_history(engine):
    from flexvpn.identity import link_telegram_identity
    from flexvpn.models import Admin, CustomerConfiguration

    with Session(engine) as session, session.begin():
        admin = Admin(user_id=link_telegram_identity(session, telegram_id=4243).user_id)
        session.add(admin)
        session.flush()
        session.add(CustomerConfiguration(kind="wallet", settings={}, actor_admin_id=admin.id))
    with pytest.raises(DBAPIError, match="Phase 6 wallet history exists"):
        command.downgrade(config(), "0023_phase5_b3_management")
    with engine.connect() as connection:
        assert (
            connection.scalar(text("SELECT version_num FROM alembic_version"))
            == "0024_phase6_customer_wallet"
        )
