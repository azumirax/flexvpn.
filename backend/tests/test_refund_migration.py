# ruff: noqa: F811
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_orders_wallet import data  # noqa: F401
from test_refunds import wallet_order

from flexvpn import refunds
from flexvpn.models import RefundEffect
from flexvpn.schema import migration_heads


def config():
    return Config(str(Path(__file__).parents[1] / "alembic.ini"))


def test_refund_disposable_roundtrip_and_metadata(engine):
    command.downgrade(config(), "base")
    command.upgrade(config(), "0010_promotions_controls")
    assert "refund_cases" not in inspect(engine).get_table_names()
    command.upgrade(config(), "head")
    command.check(config())
    assert migration_heads() == frozenset({"0011_refunds_reversals"})
    command.downgrade(config(), "0010_promotions_controls")
    command.upgrade(config(), "head")
    command.check(config())


def test_refund_history_cannot_downgrade_or_mutate(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        oid = wallet_order(s, data)
        refunds.request_refund(
            s, phase2_owner.principal, oid, key="refund", category="SERVICE_NOT_DELIVERED"
        )
    with pytest.raises(DBAPIError, match="history requires"):
        command.downgrade(config(), "0010_promotions_controls")
    for statement in [
        "DELETE FROM refund_cases",
        "UPDATE refund_cases SET state='PENDING_REVIEW'",
        "DELETE FROM refund_effects",
        "UPDATE refund_effects SET amount_rial=1",
        "DELETE FROM order_settlements",
        "UPDATE journal_entries SET status='draft' WHERE status='posted'",
    ]:
        with pytest.raises(DBAPIError), engine.begin() as c:
            c.execute(text(statement))
    with Session(engine) as s:
        assert len(list(s.scalars(select(RefundEffect)))) == 1
