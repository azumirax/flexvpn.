"""X-UI next to PasarGuard (Issue #101 stage B, spec §6.6).

- `provider_connections.provider_type` allows `xui`; one connection of EACH type takes new
  services (`uq_new_services_per_type` replaces the PasarGuard-only `uq_pasarguard_new_services`),
  so one PasarGuard and one X-UI panel sell at the same time and switching one never touches the
  other.
- `test_offers.product_id`: the optional product a test belongs to (one test per product, set
  once at creation and never changed, so recreating or editing never resets a customer's grant).
- `xui_pending_identities`: the client key and subscription id of an X-UI create or link change,
  stored BEFORE the first write and deleted as soon as the operation is settled; a retry uses
  exactly these values (docs/XUI_CONTRACT.md).
Downgrade refuses while X-UI connections, product-linked tests or pending identities exist.
"""

import sqlalchemy as sa
from alembic import op

revision = "0048_xui_integration"
down_revision = "0047_business_report_settings"
branch_labels = None
depends_on = None

PRODUCT_GUARD = """
CREATE FUNCTION guard_test_offer_product() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.product_id IS NOT NULL AND NEW.product_id IS DISTINCT FROM OLD.product_id THEN
        RAISE EXCEPTION 'A test offer keeps its product';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER guard_test_offer_product BEFORE UPDATE ON test_offers
FOR EACH ROW EXECUTE FUNCTION guard_test_offer_product();
"""


def upgrade() -> None:
    op.drop_constraint("ck_provider_type", "provider_connections", type_="check")
    op.create_check_constraint(
        "ck_provider_type", "provider_connections", "provider_type IN ('pasarguard', 'xui')"
    )
    op.drop_index("uq_pasarguard_new_services", table_name="provider_connections")
    op.create_index(
        "uq_new_services_per_type",
        "provider_connections",
        ["provider_type"],
        unique=True,
        postgresql_where=sa.text("new_services"),
    )
    op.add_column(
        "test_offers",
        sa.Column("product_id", sa.Uuid(), sa.ForeignKey("products.id"), nullable=True),
    )
    op.create_unique_constraint("uq_test_offer_product", "test_offers", ["product_id"])
    op.execute(PRODUCT_GUARD)
    op.create_table(
        "xui_pending_identities",
        sa.Column(
            "operation_id",
            sa.Uuid(),
            sa.ForeignKey("provider_operations.id"),
            primary_key=True,
        ),
        sa.Column("client_key", sa.String(64), nullable=False),
        sa.Column("sub_id", sa.String(16), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.clock_timestamp(),
            nullable=False,
        ),
        sa.CheckConstraint("client_key ~ '^[A-Za-z0-9+/]{22,44}={0,2}$'", name="ck_xui_key"),
        sa.CheckConstraint("sub_id ~ '^[a-z0-9]{16}$'", name="ck_xui_sub_id"),
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS(SELECT 1 FROM provider_connections WHERE provider_type <> 'pasarguard')
               OR EXISTS(SELECT 1 FROM test_offers WHERE product_id IS NOT NULL)
               OR EXISTS(SELECT 1 FROM xui_pending_identities) THEN
                RAISE EXCEPTION 'X-UI data is recorded; use forward recovery';
            END IF;
        END $$;
        """
    )
    op.drop_table("xui_pending_identities")
    op.execute("DROP TRIGGER guard_test_offer_product ON test_offers")
    op.execute("DROP FUNCTION guard_test_offer_product()")
    op.drop_constraint("uq_test_offer_product", "test_offers", type_="unique")
    op.drop_column("test_offers", "product_id")
    op.drop_index("uq_new_services_per_type", table_name="provider_connections")
    op.create_index(
        "uq_pasarguard_new_services",
        "provider_connections",
        ["provider_type"],
        unique=True,
        postgresql_where=sa.text("new_services AND provider_type = 'pasarguard'"),
    )
    op.drop_constraint("ck_provider_type", "provider_connections", type_="check")
    op.create_check_constraint(
        "ck_provider_type", "provider_connections", "provider_type = 'pasarguard'"
    )
