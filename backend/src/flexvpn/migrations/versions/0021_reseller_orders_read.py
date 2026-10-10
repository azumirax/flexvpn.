"""Reseller eligibility, per-version reseller prices, reseller order price policy, orders.read."""

import importlib

import sqlalchemy as sa
from alembic import op

revision = "0021_reseller_orders_read"
down_revision = "0020_admin_core_scope"
branch_labels = None
depends_on = None

_previous = importlib.import_module("flexvpn.migrations.versions.0020_admin_core_scope")
_support = importlib.import_module("flexvpn.migrations.versions.0018_notify_support_lifecycle")
_promotions = importlib.import_module(
    "flexvpn.migrations.versions.0010_promotions_controls_promotions_referrals_controls"
)

ACTIONS = [*_previous.BASE_ACTIONS, "customer.assigned"]
NEW_ACTIONS = ["reseller.changed", "reseller_price.set"]
TARGETS = [*_support.TARGETS, "ticket"]
NEW_TARGETS = ["reseller", "reseller_price"]
# No backfill: order views never existed on a released build, so no role loses access.
PERMISSIONS = ("orders.read", "resellers.read", "resellers.manage")

OLD_PRICE_POLICY = "price_policy = 'catalog_version'"
PRICE_POLICY = (
    "price_policy = 'catalog_version' OR (price_policy = 'reseller_price' AND "
    "discount_amount_rial = 0 AND discount_snapshot_id IS NULL)"
)

# Same guard as 0010 except the INSERT quote check: a reseller-priced order needs an active
# reseller purchaser now; `order_reseller_quotes` then binds it to the exact current revision.
ORDER_GUARD = """
CREATE OR REPLACE FUNCTION protect_service_order() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'Order history cannot be deleted'; END IF;
    IF TG_OP = 'INSERT' THEN
        IF EXISTS(SELECT 1 FROM customer_blocks WHERE user_id=NEW.purchaser_user_id AND blocked)
THEN RAISE EXCEPTION 'Customer access unavailable'; END IF;
        IF NEW.status != 'pending' THEN RAISE EXCEPTION 'Orders start pending'; END IF;
        IF NOT EXISTS (SELECT 1 FROM users u JOIN telegram_identities t ON t.user_id=u.id
                       WHERE u.id=NEW.beneficiary_user_id AND u.is_active) OR
           NOT EXISTS (SELECT 1 FROM users u JOIN telegram_identities t ON t.user_id=u.id
                       WHERE u.id=NEW.purchaser_user_id AND u.is_active) THEN
            RAISE EXCEPTION 'Orders require verified active users';
        END IF;
        IF NOT EXISTS (SELECT 1 FROM product_versions v WHERE v.id=NEW.product_version_id
            AND v.product_id=NEW.product_id AND v.traffic_bytes=NEW.traffic_bytes
            AND v.duration_days=NEW.duration_days AND v.cost_per_gb_rials=NEW.cost_per_gb_rial
            AND ((NEW.price_policy='catalog_version'
                  AND v.selling_price_rials=NEW.selling_price_rial)
              OR (NEW.price_policy='reseller_price'
                  AND NEW.selling_price_rial <= v.selling_price_rials
                  AND EXISTS (SELECT 1 FROM resellers r
                      WHERE r.user_id=NEW.purchaser_user_id AND r.active)))) THEN
            RAISE EXCEPTION 'Quote must match the selected immutable catalog terms';
        END IF;
    ELSE
        IF (to_jsonb(NEW) -
ARRAY['status','updated_at','closed_at','discount_amount_rial','discount_snapshot_id','service_amount_rial'])
IS DISTINCT FROM
           (to_jsonb(OLD) -
ARRAY['status','updated_at','closed_at','discount_amount_rial','discount_snapshot_id','service_amount_rial'])
THEN
            RAISE EXCEPTION 'Order identity and quote are immutable';
        END IF;
        IF OLD.status!='pending' AND (NEW.discount_snapshot_id IS DISTINCT FROM
OLD.discount_snapshot_id OR NEW.discount_amount_rial!=OLD.discount_amount_rial OR
NEW.service_amount_rial!=OLD.service_amount_rial) THEN RAISE EXCEPTION 'Funded quote is
immutable'; END IF;
        IF NOT ((OLD.status='pending' AND NEW.status IN
('pending','reserved','cancelled','invalidated')) OR
                (OLD.status='reserved' AND NEW.status IN ('cancelled','invalidated','paid'))) THEN
            RAISE EXCEPTION 'Invalid unpaid order transition';
        END IF;
        NEW.updated_at := clock_timestamp();
    END IF;
    RETURN NEW;
END $$;
"""

PRICE_GUARD = """
CREATE FUNCTION protect_reseller_price() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'Reseller price history cannot be deleted'; END IF;
    IF TG_OP = 'INSERT' THEN
        IF NOT NEW.is_current OR NOT EXISTS (SELECT 1 FROM product_versions v
            WHERE v.id=NEW.product_version_id AND v.selling_price_rials=NEW.list_price_rial) THEN
            RAISE EXCEPTION 'Reseller price must be current and checked against its version';
        END IF;
    ELSIF (to_jsonb(NEW) - 'is_current') IS DISTINCT FROM (to_jsonb(OLD) - 'is_current')
        OR NOT OLD.is_current OR NEW.is_current THEN
        RAISE EXCEPTION 'Reseller price revisions are immutable';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER protect_reseller_prices BEFORE INSERT OR UPDATE OR DELETE ON reseller_prices
FOR EACH ROW EXECUTE FUNCTION protect_reseller_price();

CREATE FUNCTION protect_reseller() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'Reseller history cannot be deleted'; END IF;
    IF NOT EXISTS (SELECT 1 FROM users u JOIN telegram_identities t ON t.user_id=u.id
                   WHERE u.id=NEW.user_id AND u.is_active) AND NEW.active THEN
        RAISE EXCEPTION 'Resellers must be verified active customers';
    END IF;
    IF TG_OP = 'UPDATE' THEN
        IF NEW.user_id != OLD.user_id OR NEW.created_at != OLD.created_at
            OR NEW.revision != OLD.revision + 1 THEN
            RAISE EXCEPTION 'Reseller changes must advance the revision';
        END IF;
        NEW.updated_at := clock_timestamp();
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER protect_resellers BEFORE INSERT OR UPDATE OR DELETE ON resellers
FOR EACH ROW EXECUTE FUNCTION protect_reseller();

CREATE FUNCTION protect_order_reseller_quote() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP != 'INSERT' THEN RAISE EXCEPTION 'Order quotes are immutable'; END IF;
    IF NOT EXISTS (SELECT 1 FROM service_orders o
        JOIN reseller_prices p ON p.id=NEW.reseller_price_id
        JOIN resellers r ON r.user_id=o.purchaser_user_id AND r.active
        WHERE o.id=NEW.order_id AND o.status='pending' AND o.price_policy='reseller_price'
        AND p.is_current AND p.product_version_id=o.product_version_id
        AND p.price_rial=o.selling_price_rial) THEN
        RAISE EXCEPTION 'Quote must match the current reseller price';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER protect_order_reseller_quotes
BEFORE INSERT OR UPDATE OR DELETE ON order_reseller_quotes
FOR EACH ROW EXECUTE FUNCTION protect_order_reseller_quote();

CREATE FUNCTION check_order_reseller_quote() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (SELECT price_policy FROM service_orders WHERE id=NEW.id)='reseller_price'
        AND NOT EXISTS (SELECT 1 FROM order_reseller_quotes WHERE order_id=NEW.id) THEN
        RAISE EXCEPTION 'Reseller-priced order requires its quoted price revision';
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER coherent_reseller_order AFTER INSERT ON service_orders
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_order_reseller_quote();
"""


def _in(column: str, values: list[str]) -> str:
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


def _replace_check(name: str, table: str, definition: str) -> None:
    op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, definition)


def upgrade() -> None:
    _replace_check(
        "ck_admin_audit_action", "admin_audit_logs", _in("action", ACTIONS + NEW_ACTIONS)
    )
    _replace_check(
        "ck_admin_audit_target", "admin_audit_logs", _in("target_type", TARGETS + NEW_TARGETS)
    )
    for key in PERMISSIONS:
        op.execute(f"INSERT INTO permissions(key) VALUES ('{key}') ON CONFLICT DO NOTHING")
    op.create_table(
        "resellers",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("changed_by_admin_id", sa.Uuid(), sa.ForeignKey("admins.id"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint("revision > 0", name="ck_reseller_revision"),
    )
    op.create_table(
        "reseller_prices",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "product_version_id", sa.Uuid(), sa.ForeignKey("product_versions.id"), nullable=False
        ),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("price_rial", sa.BigInteger(), nullable=True),
        sa.Column("list_price_rial", sa.BigInteger(), nullable=False),
        sa.Column("is_current", sa.Boolean(), nullable=False),
        sa.Column("created_by_admin_id", sa.Uuid(), sa.ForeignKey("admins.id"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.UniqueConstraint("product_version_id", "revision", name="uq_reseller_price_revision"),
        sa.CheckConstraint("revision > 0", name="ck_reseller_price_revision"),
        sa.CheckConstraint(
            "list_price_rial > 0 AND (price_rial IS NULL OR "
            "(price_rial > 0 AND price_rial <= list_price_rial))",
            name="ck_reseller_price_amount",
        ),
    )
    op.create_index(
        "uq_reseller_price_current",
        "reseller_prices",
        ["product_version_id"],
        unique=True,
        postgresql_where=sa.text("is_current"),
    )
    op.create_table(
        "order_reseller_quotes",
        sa.Column("order_id", sa.Uuid(), sa.ForeignKey("service_orders.id"), primary_key=True),
        sa.Column(
            "reseller_price_id", sa.Uuid(), sa.ForeignKey("reseller_prices.id"), nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
    )
    op.execute(PRICE_GUARD)
    # Every existing order is catalog-priced and keeps its row unchanged.
    _replace_check("ck_order_price_policy", "service_orders", PRICE_POLICY)
    op.execute(ORDER_GUARD)


def downgrade() -> None:
    # Reseller orders, prices, eligibility and grants are financial/access history.
    op.execute(
        """DO $$ BEGIN
        IF EXISTS(SELECT 1 FROM service_orders WHERE price_policy != 'catalog_version')
        OR EXISTS(SELECT 1 FROM reseller_prices) OR EXISTS(SELECT 1 FROM resellers)
        OR EXISTS(SELECT 1 FROM role_permissions WHERE permission_key IN
            ('orders.read', 'resellers.read', 'resellers.manage'))
        OR EXISTS(SELECT 1 FROM admin_audit_logs WHERE action IN
            ('reseller.changed', 'reseller_price.set'))
        THEN RAISE EXCEPTION 'Reseller or orders.read history exists; use forward recovery';
        END IF; END $$"""
    )
    op.execute(_promotions.ORDER_GUARD)
    _replace_check("ck_order_price_policy", "service_orders", OLD_PRICE_POLICY)
    op.execute("DROP TRIGGER coherent_reseller_order ON service_orders")
    op.execute("DROP FUNCTION check_order_reseller_quote()")
    op.execute("DROP TRIGGER protect_order_reseller_quotes ON order_reseller_quotes")
    op.execute("DROP FUNCTION protect_order_reseller_quote()")
    op.drop_table("order_reseller_quotes")
    op.execute("DROP TRIGGER protect_reseller_prices ON reseller_prices")
    op.execute("DROP FUNCTION protect_reseller_price()")
    op.execute("DROP TRIGGER protect_resellers ON resellers")
    op.execute("DROP FUNCTION protect_reseller()")
    op.drop_index("uq_reseller_price_current", table_name="reseller_prices")
    op.drop_table("reseller_prices")
    op.drop_table("resellers")
    for key in PERMISSIONS:
        op.execute(f"DELETE FROM permissions WHERE key='{key}'")
    _replace_check("ck_admin_audit_target", "admin_audit_logs", _in("target_type", TARGETS))
    _replace_check("ck_admin_audit_action", "admin_audit_logs", _in("action", ACTIONS))
