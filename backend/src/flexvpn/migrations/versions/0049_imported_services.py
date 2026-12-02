"""Services bought outside the bot, added by the customer from a link (Issue #110).

- `provider_connections.subscription_bases`: the subscription base addresses that recognize a
  customer's link of this connection (detection only; at most 10, normalized in code).
- `subscriptions.imported_at`: when the customer added an existing panel account. Such a service
  may be active or expired with an unknown first activation (`activation_at` NULL), never an
  invented one; it is always a renewable (`paid`) service.
- `subscription_terms.grant_kind = 'imported'`: the quota the panel showed at that moment (no
  product, order or mapping; the duration only when the account was still On Hold).
- `provider_bindings.operation_id` is NULL exactly for such an account, whose identity is the
  panel's own creation time (`ownership_marker = 'imported:<n>'`); nothing is written to the panel.
  `provider_bindings.username` holds up to 128 characters (PasarGuard's own username limit).
- `fk_subscription_confirmed_term` becomes deferrable (still checked immediately unless an
  import defers it inside its own transaction).
Downgrade refuses while subscription bases or imported services exist.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0049_imported_services"
down_revision = "0048_xui_integration"
branch_labels = None
depends_on = None

TERM_TIME_NEW = (
    "(grant_kind = 'renewal' AND usage_snapshot_id IS NOT NULL AND "
    "((validity_start = 'renewal' AND intended_expiry_at IS NOT NULL AND "
    "intended_expiry_at = effective_at + duration_seconds * interval '1 second') "
    "OR (validity_start IN ('first_connection','re_enable') AND "
    "intended_expiry_at IS NULL))) OR (grant_kind IN ('initial', 'trial', 'manual', "
    "'imported') AND validity_start='first_connection' AND usage_snapshot_id "
    "IS NULL AND carried_bytes = 0 AND intended_expiry_at IS NULL)"
)
TERM_TIME_OLD = TERM_TIME_NEW.replace(", 'imported')", ")")


def _replace(table: str, name: str, condition: str) -> None:
    op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, condition)


def upgrade() -> None:
    op.add_column(
        "provider_connections",
        sa.Column(
            "subscription_bases", JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False
        ),
    )
    op.create_check_constraint(
        "ck_provider_subscription_bases",
        "provider_connections",
        "jsonb_typeof(subscription_bases) = 'array' AND "
        "jsonb_array_length(subscription_bases) <= 10",
    )
    op.add_column(
        "subscriptions", sa.Column("imported_at", sa.DateTime(timezone=True), nullable=True)
    )
    _replace(
        "subscriptions",
        "ck_subscription_active_time",
        "state NOT IN ('active', 'expired') OR (expiry_at IS NOT NULL AND "
        "(activation_at IS NOT NULL OR imported_at IS NOT NULL))",
    )
    _replace(
        "subscriptions",
        "ck_subscription_time_pair",
        "(activation_at IS NULL) = (expiry_at IS NULL) OR "
        "(imported_at IS NOT NULL AND activation_at IS NULL)",
    )
    op.create_check_constraint(
        "ck_subscription_imported", "subscriptions", "imported_at IS NULL OR kind = 'paid'"
    )
    op.execute(
        "ALTER TABLE subscriptions ALTER CONSTRAINT fk_subscription_confirmed_term "
        "DEFERRABLE INITIALLY IMMEDIATE"
    )
    op.alter_column("subscription_terms", "duration_seconds", nullable=True)
    _replace(
        "subscription_terms",
        "ck_term_kind",
        "grant_kind IN ('initial', 'renewal', 'trial', 'manual', 'imported')",
    )
    _replace(
        "subscription_terms",
        "ck_term_grant",
        "traffic_bytes > 0 AND duration_seconds > 0 AND carried_bytes >= 0 AND "
        "(duration_seconds IS NOT NULL OR grant_kind = 'imported')",
    )
    _replace(
        "subscription_terms",
        "ck_term_source",
        "(grant_kind IN ('trial', 'imported') AND product_version_id IS NULL AND "
        "mapping_id IS NULL) OR (grant_kind = 'manual' AND product_version_id IS NOT NULL "
        ") OR (grant_kind IN ('initial', 'renewal') AND "
        "product_version_id IS NOT NULL AND mapping_id IS NOT NULL)",
    )
    _replace("subscription_terms", "ck_term_time", TERM_TIME_NEW)
    op.alter_column("provider_bindings", "operation_id", nullable=True)
    # An added PasarGuard account keeps its own username (the panel allows 3-128 characters).
    op.alter_column(
        "provider_bindings", "username", type_=sa.String(128), existing_type=sa.String(32)
    )
    op.create_check_constraint(
        "ck_binding_origin",
        "provider_bindings",
        "(operation_id IS NULL) = (ownership_marker ~ '^imported:[1-9][0-9]{0,18}$')",
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS(SELECT 1 FROM subscriptions WHERE imported_at IS NOT NULL)
               OR EXISTS(SELECT 1 FROM subscription_terms WHERE grant_kind = 'imported')
               OR EXISTS(SELECT 1 FROM provider_bindings WHERE operation_id IS NULL)
               OR EXISTS(SELECT 1 FROM provider_connections
                         WHERE subscription_bases <> '[]'::jsonb) THEN
                RAISE EXCEPTION 'Imported services are recorded; use forward recovery';
            END IF;
        END $$;
        """
    )
    op.drop_constraint("ck_binding_origin", "provider_bindings", type_="check")
    op.alter_column("provider_bindings", "operation_id", nullable=False)
    op.alter_column(
        "provider_bindings", "username", type_=sa.String(32), existing_type=sa.String(128)
    )
    _replace("subscription_terms", "ck_term_time", TERM_TIME_OLD)
    _replace(
        "subscription_terms",
        "ck_term_source",
        "(grant_kind = 'trial' AND product_version_id IS NULL AND mapping_id "
        "IS NULL) OR (grant_kind = 'manual' AND product_version_id IS NOT NULL "
        ") OR (grant_kind IN ('initial', 'renewal') AND "
        "product_version_id IS NOT NULL AND mapping_id IS NOT NULL)",
    )
    _replace(
        "subscription_terms",
        "ck_term_grant",
        "traffic_bytes > 0 AND duration_seconds > 0 AND carried_bytes >= 0",
    )
    _replace(
        "subscription_terms",
        "ck_term_kind",
        "grant_kind IN ('initial', 'renewal', 'trial', 'manual')",
    )
    op.alter_column("subscription_terms", "duration_seconds", nullable=False)
    op.execute(
        "ALTER TABLE subscriptions ALTER CONSTRAINT fk_subscription_confirmed_term NOT DEFERRABLE"
    )
    op.drop_constraint("ck_subscription_imported", "subscriptions", type_="check")
    _replace(
        "subscriptions",
        "ck_subscription_time_pair",
        "(activation_at IS NULL) = (expiry_at IS NULL)",
    )
    _replace(
        "subscriptions",
        "ck_subscription_active_time",
        "state NOT IN ('active', 'expired') OR (activation_at IS NOT NULL AND "
        "expiry_at IS NOT NULL)",
    )
    op.drop_column("subscriptions", "imported_at")
    op.drop_constraint("ck_provider_subscription_bases", "provider_connections", type_="check")
    op.drop_column("provider_connections", "subscription_bases")
