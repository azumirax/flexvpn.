from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from flexvpn.bot_appearance import DEFAULT_EMOJIS
from flexvpn.identity import link_telegram_identity
from flexvpn.models import SemanticEmoji, TelegramPresentationPreference
from flexvpn.schema import migration_heads

NEW_KEYS = list(DEFAULT_EMOJIS)[25:42]  # the keys revision 0025 seeds


def config() -> Config:
    return Config(str(Path(__file__).parents[1] / "alembic.ini"))


def _keys(engine) -> dict[str, SemanticEmoji]:
    with Session(engine) as session:
        return {row.semantic_key: row for row in session.scalars(select(SemanticEmoji))}


def test_presentation_preferences_and_new_emoji_roundtrip(engine):
    assert engine.url.database and engine.url.database.startswith("flexvpn_migration_")
    assert migration_heads() == frozenset({"0050_service_end_safety"})
    assert len(NEW_KEYS) == 17
    command.downgrade(config(), "0024_phase6_customer_wallet")
    assert "telegram_presentation_preferences" not in inspect(engine).get_table_names()
    with Session(engine) as session, session.begin():
        # An existing customization of a key this revision also seeds is never overwritten.
        session.add(SemanticEmoji(semantic_key="link", unicode_fallback="⛓", display_order=3))
        session.add(SemanticEmoji(semantic_key="wallet", unicode_fallback="💰", display_order=0))
    command.upgrade(config(), "head")
    keys = _keys(engine)
    assert set(NEW_KEYS) <= set(keys)
    assert keys["link"].unicode_fallback == "⛓" and keys["link"].display_order == 3
    assert keys["calendar"].unicode_fallback == DEFAULT_EMOJIS["calendar"][0]
    with Session(engine) as session, session.begin():
        user_id = link_telegram_identity(session, telegram_id=990001).user_id
        session.add(TelegramPresentationPreference(user_id=user_id, rich_messages=True))
    with Session(engine) as session:
        stored = session.get(TelegramPresentationPreference, user_id)
        assert stored is not None and stored.rich_messages and stored.updated_at is not None
    command.check(config())
    # An Admin customises one seeded key; another seeded key stays untouched.
    with Session(engine) as session, session.begin():
        row = session.scalar(select(SemanticEmoji).where(SemanticEmoji.semantic_key == "stats"))
        assert row is not None
        row.custom_emoji_id = "5368324170671202286"
    # Downgrade removes only rows 0025 inserted that nobody changed; nothing else is lost.
    command.downgrade(config(), "0024_phase6_customer_wallet")
    assert "telegram_presentation_preferences" not in inspect(engine).get_table_names()
    remaining = _keys(engine)
    assert remaining["link"].unicode_fallback == "⛓"  # pre-existing row kept
    assert remaining["stats"].custom_emoji_id == "5368324170671202286"  # customisation kept
    assert "wallet" in remaining and "calendar" not in remaining  # untouched seed removed
    assert set(remaining) & set(NEW_KEYS) == {"link", "stats"}
    command.upgrade(config(), "head")
    keys = _keys(engine)
    assert set(NEW_KEYS) <= set(keys) and keys["stats"].custom_emoji_id == "5368324170671202286"
    command.check(config())
