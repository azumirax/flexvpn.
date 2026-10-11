"""subscriptions.manual_free: dedicated permission for free manual services from Telegram."""

import sqlalchemy as sa
from alembic import op

revision = "0022_manual_free_permission"
down_revision = "0021_reseller_orders_read"
branch_labels = None
depends_on = None

# Registered only; no role is backfilled, so the permission is never granted implicitly.
PERMISSION = "subscriptions.manual_free"


def upgrade() -> None:
    op.execute(
        sa.text("INSERT INTO permissions (key) VALUES (:key) ON CONFLICT DO NOTHING").bindparams(
            key=PERMISSION
        )
    )


def downgrade() -> None:
    # Grants are access history; refuse rather than silently revoke them.
    op.execute(
        """DO $$ BEGIN
        IF EXISTS(SELECT 1 FROM role_permissions WHERE permission_key = 'subscriptions.manual_free')
        THEN RAISE EXCEPTION 'subscriptions.manual_free grants exist; use forward recovery';
        END IF; END $$"""
    )
    op.execute(sa.text("DELETE FROM permissions WHERE key = :key").bindparams(key=PERMISSION))
