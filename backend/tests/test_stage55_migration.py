"""Stage 5.5 (Issue #86): upgrade 0042 → 0043 on a disposable database, with existing data.

Existing presentation choices survive unchanged, the new columns start empty (no customer is
treated as having seen the preview), the new tables accept the notice workflow, the downgrade
keeps the preferences and removes only what 0043 added, and the upgrade is repeatable.
"""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, select, text
from sqlalchemy.orm import Session

from flexvpn.identity import link_telegram_identity
from flexvpn.models import SemanticEmoji
from flexvpn.schema import migration_heads

BEFORE = "0042_provider_compatibility"
HEAD = "0050_service_end_safety"  # the repository head (0043 is checked below)


def config() -> Config:
    return Config(str(Path(__file__).parents[1] / "alembic.ini"))


def _version(engine) -> str:
    with engine.connect() as connection:
        return connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()


def _columns(engine) -> set[str]:
    return {c["name"] for c in inspect(engine).get_columns("telegram_presentation_preferences")}


def test_upgrade_from_0042_keeps_existing_choices_and_round_trips(engine):
    assert engine.url.database and engine.url.database.startswith("flexvpn_migration_")
    assert migration_heads() == frozenset({HEAD})
    command.downgrade(config(), BEFORE)
    assert _version(engine) == BEFORE
    assert not {"referral_notices", "referral_notice_items"} & set(
        inspect(engine).get_table_names()
    )
    assert "rich_preview_sent_at" not in _columns(engine)
    # Data as it exists in production before 0043: one Rich and one classic customer.
    with Session(engine) as s, s.begin():
        rich_user = link_telegram_identity(s, telegram_id=940001).user_id
        classic_user = link_telegram_identity(s, telegram_id=940002).user_id
    with engine.begin() as connection:
        for user_id, rich in ((rich_user, True), (classic_user, False)):
            connection.execute(
                text(
                    "INSERT INTO telegram_presentation_preferences (user_id, rich_messages) "
                    "VALUES (:user_id, :rich)"
                ),
                {"user_id": user_id, "rich": rich},
            )

    command.upgrade(config(), "head")
    assert _version(engine) == HEAD
    with engine.connect() as connection:
        rows = dict(
            connection.execute(
                text(
                    "SELECT user_id, rich_messages FROM telegram_presentation_preferences "
                    "WHERE rich_preview_sent_at IS NULL AND rich_preview_choice IS NULL "
                    "AND rich_preview_message_id IS NULL"
                )
            ).all()
        )
    assert rows == {rich_user: True, classic_user: False}
    with Session(engine) as s:
        more = s.scalar(select(SemanticEmoji).where(SemanticEmoji.semantic_key == "more"))
        assert more is not None and more.unicode_fallback == "🧩"
    # The constraints hold: a decision needs its time, a window its end.
    with engine.connect() as connection:
        for statement in (
            "UPDATE telegram_presentation_preferences SET rich_preview_choice = 'classic'",
            "INSERT INTO referral_notices (id, referrer_user_id, kind, window_started_at) "
            f"VALUES (gen_random_uuid(), '{rich_user}', 'invite', now())",
            "INSERT INTO referral_notices (id, referrer_user_id, kind, total_rial) "
            f"VALUES (gen_random_uuid(), '{rich_user}', 'invite', 10)",
        ):
            transaction = connection.begin()
            try:
                connection.execute(text(statement))
                raise AssertionError(f"accepted: {statement}")
            except Exception as error:  # noqa: BLE001 - IntegrityError expected
                assert "violates check constraint" in str(error), error
            finally:
                transaction.rollback()
    command.check(config())

    command.downgrade(config(), BEFORE)
    assert "rich_preview_sent_at" not in _columns(engine)
    with engine.connect() as connection:
        kept = dict(
            connection.execute(
                text("SELECT user_id, rich_messages FROM telegram_presentation_preferences")
            ).all()
        )
    assert kept == {rich_user: True, classic_user: False}
    with Session(engine) as s:
        assert s.scalar(select(SemanticEmoji).where(SemanticEmoji.semantic_key == "more")) is None
    command.upgrade(config(), "head")
    assert _version(engine) == HEAD and "rich_preview_choice" in _columns(engine)
