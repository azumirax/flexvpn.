from pathlib import Path
from uuid import uuid4

import psycopg
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

from flexvpn.outbox import enqueue
from flexvpn.schema import migration_heads


def config() -> Config:
    return Config(str(Path(__file__).parents[1] / "alembic.ini"))


def listener(engine) -> psycopg.Connection:
    url = engine.url.set(drivername="postgresql").render_as_string(hide_password=False)
    connection = psycopg.connect(url, autocommit=True)
    connection.execute("LISTEN flexvpn_ops")
    connection.execute("LISTEN flexvpn_delivery")
    return connection


def channels(connection: psycopg.Connection) -> list[str]:
    return [n.channel for n in connection.notifies(timeout=0.3)]


def insert(engine, event_type: str, *, rollback: bool = False) -> None:
    with Session(engine) as session:
        with session.begin():
            enqueue(
                session,
                event_type=event_type,
                aggregate_type="test",
                aggregate_id=uuid4(),
                payload={},
            )
            if rollback:
                session.rollback()
                return


def test_wakeup_trigger_poll_columns_and_index_roundtrip(engine):
    assert engine.url.database and engine.url.database.startswith("flexvpn_migration_")
    assert migration_heads() == frozenset({"0030_payment_sms_reliability"})
    columns = {c["name"] for c in inspect(engine).get_columns("provider_polls")}
    assert {"refresh_requested_at", "failure_count", "last_error_code", "last_error_at"} <= columns
    assert "ix_provider_polls_due" in {
        i["name"] for i in inspect(engine).get_indexes("provider_polls")
    }
    command.check(config())
    connection = listener(engine)
    try:
        insert(engine, "provider.execute")
        insert(engine, "subscription.usage_warning")
        assert channels(connection) == ["flexvpn_ops", "flexvpn_delivery"]
        # A notification is delivered only at commit; rolled-back work wakes nobody.
        insert(engine, "provider.execute", rollback=True)
        assert channels(connection) == []
        command.downgrade(config(), "0025_p2_presentation")
        columns = {c["name"] for c in inspect(engine).get_columns("provider_polls")}
        assert "failure_count" not in columns
        insert(engine, "provider.execute")
        assert channels(connection) == []
        command.upgrade(config(), "head")
        with engine.connect() as c:
            assert c.scalar(text("SELECT to_regprocedure('flexvpn_outbox_wakeup()') IS NOT NULL"))
    finally:
        connection.close()
