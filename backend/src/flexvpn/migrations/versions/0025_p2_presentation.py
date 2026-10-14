"""P2 native Telegram presentation: per-customer Rich Message opt-in and new semantic emoji.

Additive only. Customers without a preference row keep classic HTML (the default). New
semantic emoji rows use the same deterministic IDs as 0017 and never overwrite an existing
key. Downgrade drops the preference table and removes only the emoji rows this revision
inserted and nobody changed since; pre-existing or Admin-customised rows stay (older code
ignores keys it does not know).
"""

import importlib
from uuid import uuid5

import sqlalchemy as sa
from alembic import op

revision = "0025_p2_presentation"
down_revision = "0024_phase6_customer_wallet"
branch_labels = None
depends_on = None

EMOJI_NAMESPACE = importlib.import_module(
    "flexvpn.migrations.versions.0017_telegram_core_commerce"
).EMOJI_NAMESPACE
# Continue 0017's display order (25 original keys).
NEW_EMOJIS = (
    ("id", "🆔", "شناسه"),
    ("calendar", "📅", "تاریخ"),
    ("stats", "📊", "آمار"),
    ("link", "🔗", "لینک اتصال"),
    ("qr", "🔳", "کد QR"),
    ("info", "💡", "راهنمایی"),
    ("settings", "⚙️", "تنظیمات"),
    ("star", "✨", "ویژه"),
    ("notify", "🔔", "اعلان"),
    ("plan", "💎", "پلن"),
    ("trash", "🗑️", "حذف"),
    ("edit", "✏️", "ویرایش"),
    ("history", "🕘", "تاریخچه"),
    ("admin", "🛠️", "مدیریت"),
    ("device", "📱", "دستگاه"),
    ("auto", "♻️", "تمدید خودکار"),
    ("transfer", "🔁", "انتقال"),
)


def upgrade() -> None:
    op.create_table(
        "telegram_presentation_preferences",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("rich_messages", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("clock_timestamp()"),
        ),
    )
    connection = op.get_bind()
    for order, (key, fallback, description) in enumerate(NEW_EMOJIS, start=25):
        connection.execute(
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
    connection = op.get_bind()
    for order, (key, fallback, description) in enumerate(NEW_EMOJIS, start=25):
        connection.execute(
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
    op.drop_table("telegram_presentation_preferences")
