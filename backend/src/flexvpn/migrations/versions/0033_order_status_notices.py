"""One edited status message per order and recipient (Stage 4B, #50B).

Additive: a new `order_status_notices` table that anchors the Telegram message of an order's
status for one recipient (message id, stage, one replacement, claim, first send and completion
times). Only identifiers and stages, never content. Existing notification ledger rows are
untouched; orders paid before the release simply have no anchor and keep their old messages.
Older code ignores the table. Downgrade drops it: later notices are then sent as new messages,
as before.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0033_order_status_notices"
down_revision = "0032_checkout_offers"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "order_status_notices",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "order_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("service_orders.id"),
            nullable=False,
        ),
        sa.Column(
            "recipient_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id"),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=16), server_default="idle", nullable=False),
        sa.Column("stage", sa.Integer(), server_default="0", nullable=False),
        sa.Column("chat_id", sa.BigInteger()),
        sa.Column("telegram_message_id", sa.BigInteger()),
        sa.Column("replacements", sa.Integer(), server_default="0", nullable=False),
        sa.Column("claim_token", postgresql.UUID(as_uuid=True)),
        sa.Column("claim_until", sa.DateTime(timezone=True)),
        sa.Column("first_sent_at", sa.DateTime(timezone=True)),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.clock_timestamp(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.clock_timestamp(),
            nullable=False,
        ),
        sa.UniqueConstraint("order_id", "recipient_user_id", name="uq_order_status_notice"),
        sa.CheckConstraint("status IN ('idle','sending','sent')", name="ck_order_notice_status"),
        sa.CheckConstraint(
            "(status = 'sending') = (claim_until IS NOT NULL AND claim_token IS NOT NULL)",
            name="ck_order_notice_claim",
        ),
        sa.CheckConstraint(
            "status <> 'sent' OR (telegram_message_id IS NOT NULL AND chat_id IS NOT NULL "
            "AND first_sent_at IS NOT NULL)",
            name="ck_order_notice_message",
        ),
        sa.CheckConstraint(
            "stage BETWEEN 0 AND 3 AND replacements BETWEEN 0 AND 1",
            name="ck_order_notice_counters",
        ),
    )


def downgrade() -> None:
    op.drop_table("order_status_notices")
