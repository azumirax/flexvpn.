"""Stage 5.5 (Issue #86): native bot UX refresh — Rich first-login preview and referral notices.

Additive only; no existing row changes meaning.
- `telegram_presentation_preferences`: the one-time Rich first-login preview (claimed once,
  never reset), its two message ids for clean-up after the decision, and the decision itself.
  Existing rows keep their `rich_messages` value; customers without a row stay classic.
- `referral_notices`: one edited Telegram message per referrer and kind (`invite`,
  `commission`) with its fixed 60-minute window, count and credited commission total (rial).
- `referral_notice_items`: each counted outbox intent, at most once (primary key).
- semantic emoji `more` («امکانات بیشتر») with the deterministic ID scheme of 0017/0025.
Downgrade drops the two notice tables and the preview columns (presentation history only) and
removes the emoji row only if nobody changed it.
"""

import importlib
from uuid import uuid5

import sqlalchemy as sa
from alembic import op

revision = "0043_stage55_bot_ux"
down_revision = "0042_provider_compatibility"
branch_labels = None
depends_on = None

EMOJI_NAMESPACE = importlib.import_module(
    "flexvpn.migrations.versions.0017_telegram_core_commerce"
).EMOJI_NAMESPACE
# Continue 0025's display order (42 keys before this revision).
MORE = ("more", "🧩", "امکانات بیشتر", 42)
PREVIEW_COLUMNS = (
    ("rich_preview_sent_at", sa.DateTime(timezone=True)),
    ("rich_preview_chat_id", sa.BigInteger()),
    ("rich_preview_message_id", sa.BigInteger()),
    ("rich_question_message_id", sa.BigInteger()),
    ("rich_preview_choice", sa.String(16)),
    ("rich_preview_answered_at", sa.DateTime(timezone=True)),
)


def upgrade() -> None:
    for name, kind in PREVIEW_COLUMNS:
        op.add_column("telegram_presentation_preferences", sa.Column(name, kind, nullable=True))
    op.create_check_constraint(
        "ck_presentation_preview_choice",
        "telegram_presentation_preferences",
        "rich_preview_choice IS NULL OR rich_preview_choice IN ('confirmed','classic','rejected')",
    )
    op.create_check_constraint(
        "ck_presentation_preview_answer",
        "telegram_presentation_preferences",
        "(rich_preview_choice IS NULL) = (rich_preview_answered_at IS NULL)",
    )
    op.create_check_constraint(
        "ck_presentation_preview_order",
        "telegram_presentation_preferences",
        "rich_preview_answered_at IS NULL OR rich_preview_sent_at IS NOT NULL",
    )
    op.create_table(
        "referral_notices",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("referrer_user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("window_started_at", sa.DateTime(timezone=True)),
        sa.Column("window_ends_at", sa.DateTime(timezone=True)),
        sa.Column("item_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_rial", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(16), nullable=False, server_default="idle"),
        sa.Column("chat_id", sa.BigInteger()),
        sa.Column("telegram_message_id", sa.BigInteger()),
        sa.Column("claim_token", sa.Uuid()),
        sa.Column("claim_until", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("clock_timestamp()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("clock_timestamp()"),
        ),
        sa.UniqueConstraint("referrer_user_id", "kind", name="uq_referral_notice"),
        sa.CheckConstraint("kind IN ('invite','commission')", name="ck_referral_notice_kind"),
        sa.CheckConstraint("status IN ('idle','sending','sent')", name="ck_referral_notice_status"),
        sa.CheckConstraint(
            "(status = 'sending') = (claim_until IS NOT NULL AND claim_token IS NOT NULL)",
            name="ck_referral_notice_claim",
        ),
        sa.CheckConstraint(
            "status <> 'sent' OR (telegram_message_id IS NOT NULL AND chat_id IS NOT NULL)",
            name="ck_referral_notice_message",
        ),
        sa.CheckConstraint(
            "item_count >= 0 AND total_rial >= 0 AND (kind = 'commission' OR total_rial = 0)",
            name="ck_referral_notice_totals",
        ),
        sa.CheckConstraint(
            "(window_started_at IS NULL) = (window_ends_at IS NULL) "
            "AND (window_ends_at IS NULL OR window_ends_at > window_started_at)",
            name="ck_referral_notice_window",
        ),
    )
    op.create_table(
        "referral_notice_items",
        sa.Column("event_id", sa.Uuid(), sa.ForeignKey("outbox_events.id"), primary_key=True),
        sa.Column("notice_id", sa.Uuid(), sa.ForeignKey("referral_notices.id"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("window_started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("amount_rial", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column(
            "counted_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("clock_timestamp()"),
        ),
        sa.CheckConstraint("kind IN ('invite','commission')", name="ck_referral_item_kind"),
        sa.CheckConstraint(
            "amount_rial >= 0 AND (kind = 'commission' OR amount_rial = 0)",
            name="ck_referral_item_amount",
        ),
    )
    op.create_index("ix_referral_notice_items_notice_id", "referral_notice_items", ["notice_id"])
    key, fallback, description, order = MORE
    op.get_bind().execute(
        sa.text(
            "INSERT INTO semantic_emojis "
            "(id, semantic_key, unicode_fallback, description, display_order) "
            "VALUES (:id, :key, :fallback, :description, :order) "
            "ON CONFLICT (semantic_key) DO NOTHING"
        ),
        {
            "id": uuid5(EMOJI_NAMESPACE, key),
            "key": key,
            "fallback": fallback,
            "description": description,
            "order": order,
        },
    )


def downgrade() -> None:
    key, fallback, description, order = MORE
    op.get_bind().execute(
        sa.text(
            "DELETE FROM semantic_emojis WHERE semantic_key = :key AND id = :id "
            "AND unicode_fallback = :fallback AND description = :description "
            "AND display_order = :order AND custom_emoji_id IS NULL "
            "AND enabled AND message_available AND button_available "
            "AND updated_by_admin_id IS NULL"
        ),
        {
            "key": key,
            "id": uuid5(EMOJI_NAMESPACE, key),
            "fallback": fallback,
            "description": description,
            "order": order,
        },
    )
    op.drop_index("ix_referral_notice_items_notice_id", table_name="referral_notice_items")
    op.drop_table("referral_notice_items")
    op.drop_table("referral_notices")
    for name in (
        "ck_presentation_preview_order",
        "ck_presentation_preview_answer",
        "ck_presentation_preview_choice",
    ):
        op.drop_constraint(name, "telegram_presentation_preferences", type_="check")
    for name, _ in reversed(PREVIEW_COLUMNS):
        op.drop_column("telegram_presentation_preferences", name)
