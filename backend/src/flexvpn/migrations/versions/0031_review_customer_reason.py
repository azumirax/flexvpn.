"""Customer-visible rejection reason, separate from the internal review note (Stage 1B).

Additive: nullable `payment_reviews.customer_reason` and `ck_review_customer_reason` (only a
REJECT decision carries one, and it is never blank). Existing rows are not backfilled: a
rejected review without a customer reason predates this column and keeps showing its note, as
it did before (`PaymentReview.customer_visible_reason`). Older code ignores the column.

Downgrade refuses while any review's customer reason differs from its note: dropping the
column would then lose the customer text and make old code show the internal note instead.
A customer reason equal to the note loses nothing, so it does not block.
"""

import sqlalchemy as sa
from alembic import op

revision = "0031_review_customer_reason"
down_revision = "0030_payment_sms_reliability"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("payment_reviews", sa.Column("customer_reason", sa.String(length=2000)))
    op.create_check_constraint(
        "ck_review_customer_reason",
        "payment_reviews",
        "customer_reason IS NULL OR "
        "(coalesce(decision, '') = 'REJECT' AND length(btrim(customer_reason)) > 0)",
    )


def downgrade() -> None:
    op.execute(
        """DO $$ BEGIN
        IF EXISTS(SELECT 1 FROM payment_reviews
                  WHERE customer_reason IS NOT NULL AND customer_reason IS DISTINCT FROM note)
        THEN RAISE EXCEPTION 'Customer rejection reasons exist; use forward recovery';
        END IF; END $$"""
    )
    op.drop_constraint("ck_review_customer_reason", "payment_reviews", type_="check")
    op.drop_column("payment_reviews", "customer_reason")
