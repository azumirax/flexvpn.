"""Catalog hierarchy and immutable published rial/byte pricing snapshots."""

import sqlalchemy as sa
from alembic import op

revision = "0004_catalog_pricing"
down_revision = "0003_admin_sessions"
branch_labels = None
depends_on = None

OLD_ACTIONS = (
    "'owner.initialized', 'admin.created', 'admin.updated', 'admin.roles_changed', "
    "'role.created', 'role.permissions_changed', 'user.updated', "
    "'session.created', 'session.logged_out', 'session.revoked'"
)
OLD_TARGETS = "'user', 'admin', 'role', 'admin_session'"


def upgrade() -> None:
    op.create_table(
        "product_categories",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.String(length=2000), nullable=True),
        sa.Column("state", sa.String(length=16), server_default="available", nullable=False),
        sa.Column("display_order", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "state IN ('available', 'disabled', 'archived')", name="ck_category_state"
        ),
        sa.CheckConstraint("display_order >= 0", name="ck_category_order"),
        sa.CheckConstraint("length(trim(name)) > 0", name="ck_category_name"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_category_state_order",
        "product_categories",
        ["state", "display_order", "id"],
        unique=False,
    )
    op.create_table(
        "products",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("category_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("state", sa.String(length=16), server_default="available", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "state IN ('available', 'disabled', 'archived')", name="ck_product_state"
        ),
        sa.CheckConstraint("length(trim(name)) > 0", name="ck_product_name"),
        sa.ForeignKeyConstraint(
            ["category_id"],
            ["product_categories.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_product_category_state", "products", ["category_id", "state", "id"], unique=False
    )
    op.create_table(
        "product_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("duration_days", sa.Integer(), nullable=False),
        sa.Column("traffic_bytes", sa.BigInteger(), nullable=False),
        sa.Column("selling_price_rials", sa.BigInteger(), nullable=False),
        sa.Column("cost_per_gb_rials", sa.BigInteger(), nullable=False),
        sa.Column("availability", sa.String(length=16), nullable=False),
        sa.Column("is_current", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "NOT is_current OR availability = 'available'", name="ck_version_selection"
        ),
        sa.CheckConstraint(
            "availability IN ('available', 'disabled', 'archived')", name="ck_version_availability"
        ),
        sa.CheckConstraint("cost_per_gb_rials >= 0", name="ck_version_cost"),
        sa.CheckConstraint("duration_days > 0", name="ck_version_duration"),
        sa.CheckConstraint("selling_price_rials > 0", name="ck_version_price"),
        sa.CheckConstraint("traffic_bytes > 0", name="ck_version_traffic"),
        sa.CheckConstraint("version_number > 0", name="ck_version_number"),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("product_id", "version_number", name="uq_product_version_number"),
    )
    op.create_index(
        "uq_product_current_version",
        "product_versions",
        ["product_id"],
        unique=True,
        postgresql_where=sa.text("is_current"),
    )
    op.execute(
        "INSERT INTO permissions (key) VALUES ('catalog.read'), ('catalog.manage'), "
        "('pricing.read'), ('pricing.manage') ON CONFLICT (key) DO NOTHING"
    )
    op.drop_constraint("ck_admin_audit_action", "admin_audit_logs")
    op.drop_constraint("ck_admin_audit_target", "admin_audit_logs")
    op.create_check_constraint(
        "ck_admin_audit_action",
        "admin_audit_logs",
        f"action IN ({OLD_ACTIONS}, 'category.created', 'category.updated', "
        "'product.created', 'product.updated', 'version.published', 'version.selected')",
    )
    op.create_check_constraint(
        "ck_admin_audit_target",
        "admin_audit_logs",
        f"target_type IN ({OLD_TARGETS}, 'category', 'product', 'product_version')",
    )
    op.execute("""
        CREATE FUNCTION protect_catalog_record() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'Catalog records must be retained';
            END IF;
            IF TG_TABLE_NAME = 'product_versions' THEN
                IF (to_jsonb(NEW) - 'is_current') IS DISTINCT FROM
                   (to_jsonb(OLD) - 'is_current') THEN
                    RAISE EXCEPTION 'Published product version is immutable';
                END IF;
            ELSE
                IF NEW.id IS DISTINCT FROM OLD.id OR
                   NEW.created_at IS DISTINCT FROM OLD.created_at OR
                   (OLD.state = 'archived' AND NEW IS DISTINCT FROM OLD) THEN
                    RAISE EXCEPTION 'Catalog identity and archived records are immutable';
                END IF;
                IF TG_TABLE_NAME = 'products' THEN
                    IF NEW.category_id IS DISTINCT FROM OLD.category_id THEN
                        RAISE EXCEPTION 'Product category is immutable';
                    END IF;
                END IF;
                NEW.updated_at = statement_timestamp();
            END IF;
            RETURN NEW;
        END $$
    """)
    for table in ("product_categories", "products", "product_versions"):
        op.execute(
            f"CREATE TRIGGER protect_{table} BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION protect_catalog_record()"
        )


def downgrade() -> None:
    # Maintenance only: catalog tables are destroyed; append-only audit history survives.
    for table in ("product_versions", "products", "product_categories"):
        op.drop_table(table)
    op.execute("DROP FUNCTION protect_catalog_record()")
    # Preserve permission grants just as earlier migrations do; re-upgrade is idempotent.
    op.drop_constraint("ck_admin_audit_action", "admin_audit_logs")
    op.drop_constraint("ck_admin_audit_target", "admin_audit_logs")
    op.execute(
        "ALTER TABLE admin_audit_logs ADD CONSTRAINT ck_admin_audit_action "
        f"CHECK (action IN ({OLD_ACTIONS})) NOT VALID"
    )
    op.execute(
        "ALTER TABLE admin_audit_logs ADD CONSTRAINT ck_admin_audit_target "
        f"CHECK (target_type IN ({OLD_TARGETS})) NOT VALID"
    )
