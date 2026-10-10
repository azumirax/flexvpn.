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


def test_phase4b_schema_permissions_triggers_and_roundtrip(engine):
    assert engine.url.database and engine.url.database.startswith("flexvpn_migration_")
    assert migration_heads() == frozenset({"0018_notify_support_lifecycle"})
    command.downgrade(config(), "0017_telegram_core_commerce")
    tables = set(inspect(engine).get_table_names())
    assert "support_tickets" not in tables and "notification_deliveries" not in tables
    command.upgrade(config(), "head")
    tables = set(inspect(engine).get_table_names())
    assert {
        "notification_deliveries",
        "support_tickets",
        "support_ticket_messages",
        "support_ticket_events",
        "service_revocations",
        "link_rotations",
    } <= tables
    with Session(engine) as session:
        for code in (PermissionCode.SUPPORT_TICKETS_READ, PermissionCode.SUPPORT_TICKETS_MANAGE):
            assert session.get(Permission, code.value) is not None
        triggers = set(
            session.scalars(
                text(
                    "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal AND tgname IN "
                    "('retain_support_history', 'retain_service_revocation', "
                    "'retain_link_rotation')"
                )
            )
        )
        assert triggers == {
            "retain_support_history",
            "retain_service_revocation",
            "retain_link_rotation",
        }
    command.check(config())


def test_downgrade_refuses_to_discard_phase4b_history(engine):
    from flexvpn.identity import link_telegram_identity
    from flexvpn.models import SupportTicket

    with Session(engine) as session, session.begin():
        user = link_telegram_identity(session, telegram_id=4242).user_id
        session.add(SupportTicket(user_id=user, category="other"))
    with pytest.raises(DBAPIError, match="Phase 4-B history exists"):
        command.downgrade(config(), "0017_telegram_core_commerce")
    with engine.connect() as connection:
        assert (
            connection.scalar(text("SELECT version_num FROM alembic_version"))
            == "0018_notify_support_lifecycle"
        )
