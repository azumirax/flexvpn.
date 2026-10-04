from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_subscriptions import seed
from test_test_offers import foundation  # noqa: F401

from flexvpn import subscriptions, test_offers
from flexvpn.identity import VerifiedCustomerPrincipal
from flexvpn.schema import migration_heads


def config():
    return Config(str(Path(__file__).parents[1] / "alembic.ini"))


def test_empty_disposable_roundtrip(engine):
    assert engine.url.database.startswith("flexvpn_migration_")
    assert migration_heads() == frozenset({"0014_testoffers_provider"})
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
    with Session(engine) as s, s.begin():
        data = seed(s, phase2_owner)
        subscriptions.issue_trial(
            s,
            actor=phase2_owner.principal,
            user_id=data.user,
            policy_id=data.policy,
            group_id=data.group,
            source_ref=uuid4(),
        )
    tables = [t for t in inspect(engine).get_table_names() if t != "alembic_version"]

    def snapshot():
        with engine.connect() as c:
            return {
                t: c.execute(
                    text(f'SELECT to_jsonb(t) FROM "{t}" t ORDER BY to_jsonb(t)::text')
                ).all()
                for t in tables
            }

    before = snapshot()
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
