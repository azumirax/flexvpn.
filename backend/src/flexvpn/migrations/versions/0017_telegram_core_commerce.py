"""Native Telegram customer state, presentation labels and semantic emoji registry."""

from uuid import UUID, uuid5

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0017_telegram_core_commerce"
down_revision = "0016_paid_fulfillment"
branch_labels = None
depends_on = None

EMOJI_NAMESPACE = UUID("8a644465-b47b-49a8-9388-d93829fc2ee3")
EMOJIS = (
    ("wallet", "💰", "کیف پول"),
    ("service", "🛡️", "سرویس"),
    ("buy", "🛒", "خرید"),
    ("renew", "🔄", "تمدید"),
    ("traffic", "📦", "حجم"),
    ("time", "⏳", "زمان"),
    ("support", "🎧", "پشتیبانی"),
    ("refund", "↩️", "بازپرداخت"),
    ("success", "✅", "موفق"),
    ("warning", "⚠️", "هشدار"),
    ("error", "❌", "خطا"),
    ("gift", "🎁", "هدیه"),
    ("referral", "👥", "زیرمجموعه"),
    ("download", "📥", "دانلود"),
    ("payment", "💳", "پرداخت"),
    ("receipt", "🧾", "رسید"),
    ("guide", "📚", "راهنما"),
    ("account", "👤", "حساب"),
    ("home", "🏠", "خانه"),
    ("back", "◀️", "بازگشت"),
    ("copy", "📋", "کپی"),
    ("security", "🔐", "امنیت"),
    ("bank", "🏦", "بانک"),
    ("channel", "📢", "کانال"),
    ("test", "🧪", "تست"),
)


def upgrade() -> None:
    op.create_unique_constraint("uq_attempt_order", "payment_attempts", ["id", "order_id"])
    op.create_table(
        "customer_payment_sessions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("order_id", sa.Uuid(), sa.ForeignKey("service_orders.id"), nullable=False),
        sa.Column("attempt_id", sa.Uuid(), nullable=False),
        sa.Column("credential_digest", sa.String(64), nullable=False, unique=True),
        sa.Column("init_data_digest", sa.String(64), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(
            ["attempt_id", "order_id"],
            ["payment_attempts.id", "payment_attempts.order_id"],
            name="fk_customer_payment_session_attempt_order",
        ),
        sa.CheckConstraint(
            "credential_digest ~ '^[0-9a-f]{64}$'",
            name="ck_customer_payment_session_credential",
        ),
        sa.CheckConstraint(
            "init_data_digest ~ '^[0-9a-f]{64}$'",
            name="ck_customer_payment_session_init_data",
        ),
        sa.CheckConstraint("expires_at > created_at", name="ck_customer_payment_session_expiry"),
        sa.CheckConstraint(
            "revoked_at IS NULL OR revoked_at >= created_at",
            name="ck_customer_payment_session_revocation",
        ),
    )
    op.create_index(
        "ix_customer_payment_session_user_expiry",
        "customer_payment_sessions",
        ["user_id", "expires_at"],
    )
    op.create_index(
        "ix_customer_payment_session_expiry",
        "customer_payment_sessions",
        ["expires_at"],
    )
    op.create_table(
        "telegram_customer_states",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column(
            "welcomed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.clock_timestamp(),
        ),
    )
    op.create_table(
        "service_presentations",
        sa.Column("subscription_id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("label", sa.String(96), nullable=False),
        sa.Column("normalized_label", sa.String(96), nullable=False),
        sa.Column("released_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.clock_timestamp(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.clock_timestamp(),
        ),
        sa.ForeignKeyConstraint(
            ["subscription_id", "user_id"],
            ["subscriptions.id", "subscriptions.user_id"],
            name="fk_service_presentation_owner",
        ),
        sa.CheckConstraint("length(trim(label)) BETWEEN 1 AND 24", name="ck_service_label_length"),
        sa.CheckConstraint(
            "length(trim(normalized_label)) BETWEEN 1 AND 96",
            name="ck_service_label_normalized",
        ),
    )
    op.create_index(
        "uq_service_label_customer_live",
        "service_presentations",
        ["user_id", "normalized_label"],
        unique=True,
        postgresql_where=sa.text("released_at IS NULL"),
    )
    op.create_table(
        "service_label_proposals",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("subscription_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("requested_label", sa.String(96), nullable=False),
        sa.Column("proposed_label", sa.String(96), nullable=False),
        sa.Column("normalized_label", sa.String(96), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.clock_timestamp(),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(
            ["subscription_id", "user_id"],
            ["subscriptions.id", "subscriptions.user_id"],
            name="fk_service_label_proposal_owner",
        ),
        sa.CheckConstraint("expires_at > created_at", name="ck_service_label_proposal_expiry"),
    )
    op.create_index(
        "ix_service_label_proposal_user_time",
        "service_label_proposals",
        ["user_id", "created_at"],
    )
    op.create_table(
        "bot_appearance_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("premium_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("updated_by_admin_id", sa.Uuid(), sa.ForeignKey("admins.id")),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.clock_timestamp(),
        ),
        sa.CheckConstraint("id = 1", name="ck_bot_appearance_singleton"),
    )
    op.create_table(
        "semantic_emojis",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("semantic_key", sa.String(64), nullable=False, unique=True),
        sa.Column("unicode_fallback", sa.String(32), nullable=False),
        sa.Column("custom_emoji_id", sa.String(64)),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("message_available", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("button_available", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("description", sa.String(300)),
        sa.Column("display_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_by_admin_id", sa.Uuid(), sa.ForeignKey("admins.id")),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.clock_timestamp(),
        ),
        sa.CheckConstraint("semantic_key ~ '^[a-z][a-z0-9_]{0,63}$'", name="ck_semantic_emoji_key"),
        sa.CheckConstraint("length(trim(unicode_fallback)) > 0", name="ck_semantic_emoji_fallback"),
        sa.CheckConstraint("display_order >= 0", name="ck_semantic_emoji_order"),
    )
    op.create_table(
        "bot_appearance_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("actor_admin_id", sa.Uuid(), sa.ForeignKey("admins.id"), nullable=False),
        sa.Column("semantic_key", sa.String(64)),
        sa.Column("action", sa.String(24), nullable=False),
        sa.Column("details", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.clock_timestamp(),
        ),
        sa.CheckConstraint(
            "action IN ('master_changed','mapping_changed','mapping_removed','mapping_reset')",
            name="ck_bot_appearance_event_action",
        ),
    )
    op.create_index("ix_bot_appearance_event_time", "bot_appearance_events", ["created_at"])
    op.execute(
        """
CREATE FUNCTION retain_bot_appearance_event() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Bot appearance audit events are immutable';
END;
$$;
CREATE TRIGGER retain_bot_appearance_event
BEFORE UPDATE OR DELETE ON bot_appearance_events
FOR EACH ROW EXECUTE FUNCTION retain_bot_appearance_event();
"""
    )
    op.execute("INSERT INTO bot_appearance_settings (id, premium_enabled) VALUES (1, false)")
    table = sa.table(
        "semantic_emojis",
        sa.column("id", sa.Uuid()),
        sa.column("semantic_key", sa.String()),
        sa.column("unicode_fallback", sa.String()),
        sa.column("description", sa.String()),
        sa.column("display_order", sa.Integer()),
    )
    op.bulk_insert(
        table,
        [
            {
                "id": uuid5(EMOJI_NAMESPACE, key),
                "semantic_key": key,
                "unicode_fallback": fallback,
                "description": description,
                "display_order": order,
            }
            for order, (key, fallback, description) in enumerate(EMOJIS)
        ],
    )
    op.execute(
        "INSERT INTO permissions(key) VALUES ('bot_appearance.manage') ON CONFLICT DO NOTHING"
    )


def downgrade() -> None:
    op.execute("DELETE FROM role_permissions WHERE permission_key='bot_appearance.manage'")
    op.execute("DELETE FROM permissions WHERE key='bot_appearance.manage'")
    op.drop_index("ix_bot_appearance_event_time", table_name="bot_appearance_events")
    op.drop_table("bot_appearance_events")
    op.execute("DROP FUNCTION retain_bot_appearance_event()")
    op.drop_table("semantic_emojis")
    op.drop_table("bot_appearance_settings")
    op.drop_index("ix_service_label_proposal_user_time", table_name="service_label_proposals")
    op.drop_table("service_label_proposals")
    op.drop_index("uq_service_label_customer_live", table_name="service_presentations")
    op.drop_table("service_presentations")
    op.drop_table("telegram_customer_states")
    op.drop_index("ix_customer_payment_session_expiry", table_name="customer_payment_sessions")
    op.drop_index(
        "ix_customer_payment_session_user_expiry",
        table_name="customer_payment_sessions",
    )
    op.drop_table("customer_payment_sessions")
    op.drop_constraint("uq_attempt_order", "payment_attempts", type_="unique")
