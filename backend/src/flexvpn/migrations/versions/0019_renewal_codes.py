"""One-time gift-renewal codes (digest only) bound to one service and, once used, one order."""

import sqlalchemy as sa
from alembic import op

revision = "0019_renewal_codes"
down_revision = "0018_notify_support_lifecycle"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "renewal_codes",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("subscription_id", sa.Uuid(), nullable=False),
        sa.Column("beneficiary_user_id", sa.Uuid(), nullable=False),
        sa.Column("code_digest", sa.String(64), nullable=False, unique=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("bound_order_id", sa.Uuid(), sa.ForeignKey("service_orders.id"), unique=True),
        sa.Column("purchaser_user_id", sa.Uuid(), sa.ForeignKey("users.id")),
        sa.Column("bound_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(
            ["subscription_id", "beneficiary_user_id"],
            ["subscriptions.id", "subscriptions.user_id"],
            name="fk_renewal_code_owner",
        ),
        sa.CheckConstraint("length(code_digest) = 64", name="ck_renewal_code_digest"),
        sa.CheckConstraint("expires_at > created_at", name="ck_renewal_code_expiry"),
        sa.CheckConstraint(
            "(bound_order_id IS NULL) = (purchaser_user_id IS NULL) "
            "AND (bound_order_id IS NULL) = (bound_at IS NULL)",
            name="ck_renewal_code_binding",
        ),
        sa.CheckConstraint(
            "NOT (revoked_at IS NOT NULL AND bound_order_id IS NOT NULL)",
            name="ck_renewal_code_terminal",
        ),
    )
    op.create_index(
        "uq_renewal_code_active_service",
        "renewal_codes",
        ["subscription_id"],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL AND bound_order_id IS NULL"),
    )


def downgrade() -> None:
    op.execute(
        """DO $$ BEGIN IF EXISTS(SELECT 1 FROM renewal_codes WHERE bound_order_id IS NOT NULL)
        THEN RAISE EXCEPTION 'Redeemed renewal codes exist; use forward recovery'; END IF;
        END $$"""
    )
    op.drop_index("uq_renewal_code_active_service", table_name="renewal_codes")
    op.drop_table("renewal_codes")
