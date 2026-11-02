"""Server-side checkout offer snapshots for the shorter checkout (Stage 4A, #51).

Additive: a new `checkout_offers` table only. A rendered checkout screen stores the price,
plan version and wallet balances it showed; its buttons carry the offer id and a funding
choice, and accepting re-validates every amount before any hold. Rows are short-lived and
never financial evidence. Older code ignores the table. Downgrade drops it: open checkout
screens then simply answer "expired, choose again".
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0032_checkout_offers"
down_revision = "0031_review_customer_reason"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "checkout_offers",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False
        ),
        sa.Column("order_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("service_orders.id")),
        sa.Column("product_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("products.id")),
        sa.Column(
            "product_version_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("product_versions.id"),
        ),
        sa.Column(
            "target_subscription_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("subscriptions.id"),
        ),
        sa.Column("gift", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("price_rial", sa.BigInteger(), nullable=False),
        sa.Column("cash_rial", sa.BigInteger(), nullable=False),
        sa.Column("promotional_rial", sa.BigInteger(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.clock_timestamp(),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "price_rial > 0 AND cash_rial >= 0 AND promotional_rial >= 0",
            name="ck_checkout_offer_amounts",
        ),
        sa.CheckConstraint(
            "order_id IS NOT NULL OR (product_id IS NOT NULL AND product_version_id IS NOT NULL)",
            name="ck_checkout_offer_target",
        ),
        sa.CheckConstraint("expires_at > created_at", name="ck_checkout_offer_expiry"),
    )
    op.create_index("ix_checkout_offer_user_expiry", "checkout_offers", ["user_id", "expires_at"])


def downgrade() -> None:
    op.drop_index("ix_checkout_offer_user_expiry", table_name="checkout_offers")
    op.drop_table("checkout_offers")
