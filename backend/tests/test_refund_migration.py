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
    assert migration_heads() == frozenset({"0018_notify_support_lifecycle"})
    command.downgrade(config(), "0010_promotions_controls")
    command.upgrade(config(), "head")
    command.check(config())


def test_refund_history_cannot_downgrade_or_mutate(engine, data, phase2_owner):
    with Session(engine) as s, s.begin():
        oid = wallet_order(s, data)
        refunds.request_refund(
            s, phase2_owner.principal, oid, key="refund", category="SERVICE_NOT_DELIVERED"
        )
    # A current wallet order also retains a frozen provider selection: 0016 must
    # reject the downgrade before the older refund-history guard is reached.
    with pytest.raises(DBAPIError, match="Paid provider history prevents downgrade"):
        command.downgrade(config(), "0010_promotions_controls")
    with engine.connect() as c:
        assert (
            c.scalar(text("SELECT version_num FROM alembic_version"))
            == "0018_notify_support_lifecycle"
        )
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


def test_database_rejects_reapplication_of_refunded_renewal(engine, data, phase2_owner):
    from test_refunds import deliver, observe, policy, renewal

    from flexvpn.models import SubscriptionTerm

    with Session(engine) as s, s.begin():
        policy(s, phase2_owner)
        oid = wallet_order(s, data, cash=1000002)
        sub = deliver(s, phase2_owner, data, oid)
        observe(s, sub, remaining=2000000000)
        oid, _ = renewal(s, data, sub)
        tid, expiry, sid = sub.confirmed_term_id, sub.expiry_at, sub.id
        refunds.request_refund(s, data.actor, oid, key="refund")
        assert s.get(SubscriptionTerm, tid) is not None
    with pytest.raises(DBAPIError, match="fences subscription"), engine.begin() as c:
        c.execute(
            text("UPDATE subscriptions SET confirmed_term_id=:tid,expiry_at=:expiry WHERE id=:sid"),
            {"tid": tid, "expiry": expiry, "sid": sid},
        )


def test_database_rejects_fabricated_rollback_remaining(engine, data, phase2_owner):
    from test_refunds import deliver, observe, policy, renewal

    with Session(engine) as s, s.begin():
        policy(s, phase2_owner)
        oid = wallet_order(s, data, cash=1000002)
        sub = deliver(s, phase2_owner, data, oid)
        observe(s, sub, remaining=2000000000)
        oid, _ = renewal(s, data, sub)
        refunds.request_refund(s, data.actor, oid, key="refund")
    with pytest.raises(DBAPIError, match="exact retained"), engine.begin() as c:
        c.execute(text("UPDATE subscription_restrictions SET remaining_bytes=remaining_bytes+1"))
