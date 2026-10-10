from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import func, inspect, select, text
from sqlalchemy.orm import Session

from flexvpn.access import PermissionCode
from flexvpn.models import BotAppearanceSetting, Permission, SemanticEmoji
from flexvpn.schema import migration_heads


def config() -> Config:
    return Config(str(Path(__file__).parents[1] / "alembic.ini"))


def test_telegram_schema_registry_permission_and_roundtrip(engine):
    assert engine.url.database and engine.url.database.startswith("flexvpn_migration_")
    assert migration_heads() == frozenset({"0018_notify_support_lifecycle"})
    command.downgrade(config(), "0016_paid_fulfillment")
    command.upgrade(config(), "0017_telegram_core_commerce")
    tables = set(inspect(engine).get_table_names())
    assert {
        "customer_payment_sessions",
        "telegram_customer_states",
        "service_presentations",
        "service_label_proposals",
        "bot_appearance_settings",
        "semantic_emojis",
        "bot_appearance_events",
    } <= tables
    with Session(engine) as session:
        setting = session.get(BotAppearanceSetting, 1)
        assert setting is not None and not setting.premium_enabled
        assert session.scalar(select(func.count()).select_from(SemanticEmoji)) == 25
        assert session.get(Permission, PermissionCode.BOT_APPEARANCE_MANAGE) is not None
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM pg_trigger "
                    "WHERE tgname='retain_bot_appearance_event' AND NOT tgisinternal"
                )
            )
            == 1
        )
    command.upgrade(config(), "head")
    command.check(config())
    command.downgrade(config(), "0016_paid_fulfillment")
    assert "semantic_emojis" not in inspect(engine).get_table_names()
    command.upgrade(config(), "head")
    command.check(config())
