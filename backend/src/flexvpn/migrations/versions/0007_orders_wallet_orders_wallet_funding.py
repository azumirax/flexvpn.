"""orders wallet funding"""

import sqlalchemy as sa
from alembic import op

revision = "0007_orders_wallet"
down_revision = "0006_core_reliability"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "wallet_accounts",
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("revision", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("source IN ('cash','promotional')", name="ck_wallet_source"),
        sa.CheckConstraint("revision >= 0", name="ck_wallet_revision"),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["ledger_accounts.id"],
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("account_id"),
        sa.UniqueConstraint("user_id", "source", name="uq_wallet_user_source"),
    )
    op.create_table(
        "service_orders",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("purchaser_user_id", sa.Uuid(), nullable=False),
        sa.Column("beneficiary_user_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("target_subscription_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=16), server_default="pending", nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("product_version_id", sa.Uuid(), nullable=False),
        sa.Column("traffic_bytes", sa.BigInteger(), nullable=False),
        sa.Column("duration_days", sa.Integer(), nullable=False),
        sa.Column("selling_price_rial", sa.BigInteger(), nullable=False),
        sa.Column("cost_per_gb_rial", sa.BigInteger(), nullable=False),
        sa.Column("service_amount_rial", sa.BigInteger(), nullable=False),
        sa.Column(
            "price_policy", sa.String(length=32), server_default="catalog_version", nullable=False
        ),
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
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(kind = 'purchase' AND target_subscription_id IS NULL) OR (kind = 'renewal' "
            "AND target_subscription_id IS NOT NULL)",
            name="ck_order_target",
        ),
        sa.CheckConstraint(
            "(status IN ('cancelled','invalidated')) = (closed_at IS NOT NULL)",
            name="ck_order_closed",
        ),
        sa.CheckConstraint("kind IN ('purchase','renewal')", name="ck_order_kind"),
        sa.CheckConstraint("price_policy = 'catalog_version'", name="ck_order_price_policy"),
        sa.CheckConstraint(
            "status IN ('pending','reserved','cancelled','invalidated')", name="ck_order_status"
        ),
        sa.CheckConstraint(
            "selling_price_rial > 0 AND service_amount_rial = selling_price_rial AND "
            "cost_per_gb_rial >= 0",
            name="ck_order_money",
        ),
        sa.CheckConstraint("traffic_bytes > 0 AND duration_days > 0", name="ck_order_entitlement"),
        sa.CheckConstraint(
            "updated_at >= created_at AND closed_at >= created_at", name="ck_order_time"
        ),
        sa.ForeignKeyConstraint(
            ["beneficiary_user_id"],
            ["users.id"],
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
        ),
        sa.ForeignKeyConstraint(
            ["product_version_id"],
            ["product_versions.id"],
        ),
        sa.ForeignKeyConstraint(
            ["purchaser_user_id"],
            ["users.id"],
        ),
        sa.ForeignKeyConstraint(
            ["target_subscription_id", "beneficiary_user_id"],
            ["subscriptions.id", "subscriptions.user_id"],
            name="fk_order_target_owner",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_order_purchaser_time",
        "service_orders",
        ["purchaser_user_id", "created_at"],
        unique=False,
    )
    op.create_table(
        "order_funding",
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("service_amount_rial", sa.BigInteger(), nullable=False),
        sa.Column("cash_contribution_rial", sa.BigInteger(), nullable=False),
        sa.Column("promotional_contribution_rial", sa.BigInteger(), nullable=False),
        sa.Column("bank_base_remainder_rial", sa.BigInteger(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("mode IN ('cash','bonus','combined')", name="ck_funding_mode"),
        sa.CheckConstraint(
            "service_amount_rial > 0 AND cash_contribution_rial >= 0 AND "
            "promotional_contribution_rial >= 0 AND bank_base_remainder_rial >= 0",
            name="ck_funding_amounts",
        ),
        sa.CheckConstraint(
            "service_amount_rial::numeric = cash_contribution_rial::numeric + "
            "promotional_contribution_rial::numeric + bank_base_remainder_rial::numeric",
            name="ck_funding_total",
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["service_orders.id"],
        ),
        sa.PrimaryKeyConstraint("order_id"),
    )
    op.create_table(
        "wallet_holds",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("amount_rial", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="active", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("consumed_entry_id", sa.Uuid(), nullable=True),
        sa.CheckConstraint("(status = 'active') = (closed_at IS NULL)", name="ck_hold_closed"),
        sa.CheckConstraint(
            "(status = 'consumed') = (consumed_entry_id IS NOT NULL)", name="ck_hold_consumed"
        ),
        sa.CheckConstraint("status IN ('active','released','consumed')", name="ck_hold_status"),
        sa.CheckConstraint("amount_rial > 0", name="ck_hold_amount"),
        sa.CheckConstraint("closed_at >= created_at", name="ck_hold_time"),
        sa.ForeignKeyConstraint(
            ["consumed_entry_id"],
            ["journal_entries.id"],
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["service_orders.id"],
        ),
        sa.ForeignKeyConstraint(
            ["user_id", "source"],
            ["wallet_accounts.user_id", "wallet_accounts.source"],
            name="fk_hold_wallet",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("consumed_entry_id", "user_id", "source", name="uq_hold_consumption"),
        sa.UniqueConstraint("order_id", "source", name="uq_hold_order_source"),
    )
    op.create_index(
        "ix_hold_wallet_active",
        "wallet_holds",
        ["user_id", "source"],
        unique=False,
        postgresql_where=sa.text("status = 'active'"),
    )
    # Keep customer attribution on maintenance downgrade, just as prior migrations
    # retain newer audit codes. Re-upgrade must also accept that retained column.
    op.execute(
        "ALTER TABLE admin_audit_logs ADD COLUMN IF NOT EXISTS actor_user_id uuid "
        "REFERENCES users(id)"
    )
    op.alter_column("admin_audit_logs", "actor_admin_id", nullable=True)
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_audit_user_time "
        "ON admin_audit_logs (actor_user_id, created_at)"
    )
    _audit_checks(upgrading=True)
    _guards()


def downgrade() -> None:
    op.execute("DROP TRIGGER check_wallet_posting ON journal_entries")
    op.execute("DROP FUNCTION check_wallet_posting()")
    _audit_checks(upgrading=False)
    op.drop_index(
        "ix_hold_wallet_active",
        table_name="wallet_holds",
        postgresql_where=sa.text("status = 'active'"),
    )
    op.drop_table("wallet_holds")
    op.drop_table("order_funding")
    op.drop_index("ix_order_purchaser_time", table_name="service_orders")
    op.drop_table("service_orders")
    op.drop_table("wallet_accounts")
    op.execute("DROP FUNCTION check_order_funding()")
    op.execute("DROP FUNCTION protect_wallet_hold()")
    op.execute("DROP FUNCTION protect_service_order()")
    op.execute("DROP FUNCTION protect_wallet_account()")
    op.execute("DROP FUNCTION wallet_available_rial(uuid)")


def _audit_checks(*, upgrading: bool) -> None:
    op.execute("ALTER TABLE admin_audit_logs DROP CONSTRAINT IF EXISTS ck_admin_audit_action")
    expression = (
        "action IN ('owner.initialized', 'admin.created', 'admin.updated', "
        "'admin.roles_changed', 'role.created', 'role.permissions_changed', "
        "'user.updated', 'session.created', 'session.logged_out', 'session.revoked', "
        "'category.created', 'category.updated', 'product.created', "
        "'product.updated', 'version.published', 'version.selected', "
        "'provider.created', 'provider.updated', 'group.created', 'group.updated', "
        "'mapping.created', 'mapping.updated', 'trial_policy.created', "
        "'trial_policy.updated', 'trial.issued', 'subscription.disable_requested', "
        "'order.created', 'order.funded', 'order.cancelled', 'order.invalidated')"
        if upgrading
        else (
            "action IN ('owner.initialized', 'admin.created', 'admin.updated', "
            "'admin.roles_changed', 'role.created', 'role.permissions_changed', "
            "'user.updated', 'session.created', 'session.logged_out', 'session.revoked', "
            "'category.created', 'category.updated', 'product.created', "
            "'product.updated', 'version.published', 'version.selected', "
            "'provider.created', 'provider.updated', 'group.created', 'group.updated', "
            "'mapping.created', 'mapping.updated', 'trial_policy.created', "
            "'trial_policy.updated', 'trial.issued', 'subscription.disable_requested')"
        )
    )
    op.execute(
        f"ALTER TABLE admin_audit_logs ADD CONSTRAINT ck_admin_audit_action CHECK ({expression})"
        + ("" if upgrading else " NOT VALID")
    )
    op.execute("ALTER TABLE admin_audit_logs DROP CONSTRAINT IF EXISTS ck_admin_audit_target")
    expression = (
        "target_type IN ('user', 'admin', 'role', 'admin_session', 'category', "
        "'product', 'product_version', 'provider', 'provider_group', "
        "'provider_mapping', 'trial_policy', 'trial_grant', 'subscription', 'order')"
        if upgrading
        else (
            "target_type IN ('user', 'admin', 'role', 'admin_session', 'category', "
            "'product', 'product_version', 'provider', 'provider_group', "
            "'provider_mapping', 'trial_policy', 'trial_grant', 'subscription')"
        )
    )
    op.execute(
        f"ALTER TABLE admin_audit_logs ADD CONSTRAINT ck_admin_audit_target CHECK ({expression})"
        + ("" if upgrading else " NOT VALID")
    )
    op.execute("ALTER TABLE admin_audit_logs DROP CONSTRAINT IF EXISTS ck_audit_actor")
    expression = (
        "(actor_admin_id IS NOT NULL AND actor_user_id IS NULL) OR (actor_admin_id IS"
        " NULL AND actor_user_id IS NOT NULL AND action IN "
        "('order.created','order.funded','order.cancelled','order.invalidated') AND "
        "target_type = 'order')"
        if upgrading
        else "actor_admin_id IS NOT NULL AND actor_user_id IS NULL"
    )
    op.execute(
        f"ALTER TABLE admin_audit_logs ADD CONSTRAINT ck_audit_actor CHECK ({expression})"
        + ("" if upgrading else " NOT VALID")
    )


def _guards() -> None:
    op.execute("""
CREATE FUNCTION wallet_available_rial(wallet_id uuid) RETURNS numeric
LANGUAGE sql VOLATILE AS $$
    SELECT coalesce((SELECT sum(CASE l.side WHEN 'credit' THEN l.amount_rials::numeric
                                          ELSE -l.amount_rials::numeric END)
                     FROM journal_lines l JOIN journal_entries e ON e.id=l.entry_id
                     WHERE l.account_id=wallet_id AND e.status='posted'), 0)
         - coalesce((SELECT sum(h.amount_rial::numeric) FROM wallet_holds h
                     JOIN wallet_accounts w ON w.user_id=h.user_id AND w.source=h.source
                     WHERE w.account_id=wallet_id AND h.status='active'), 0)
$$;

CREATE FUNCTION protect_wallet_account() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'Wallet history cannot be deleted'; END IF;
    IF TG_OP = 'INSERT' THEN
        PERFORM 1 FROM ledger_accounts WHERE id=NEW.account_id
            AND classification='liability' FOR UPDATE;
        IF NOT FOUND OR EXISTS (SELECT 1 FROM journal_lines WHERE account_id=NEW.account_id) THEN
            RAISE EXCEPTION 'Wallet requires a fresh liability account';
        END IF;
    ELSIF (to_jsonb(NEW) - 'revision') IS DISTINCT FROM (to_jsonb(OLD) - 'revision')
          OR NEW.revision != OLD.revision + 1 THEN
        RAISE EXCEPTION 'Wallet identity is immutable';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER protect_wallet_accounts BEFORE INSERT OR UPDATE OR DELETE ON wallet_accounts
FOR EACH ROW EXECUTE FUNCTION protect_wallet_account();

CREATE FUNCTION check_wallet_posting() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE wallet_id uuid;
BEGIN
    IF OLD.status = 'draft' AND NEW.status = 'posted' THEN
        -- Same ascending fence order used by reservation. A write also aborts stale
        -- repeatable-read snapshots. The original ledger balance guard remains intact.
        FOR wallet_id IN SELECT w.account_id FROM wallet_accounts w
            WHERE w.account_id IN (SELECT account_id FROM journal_lines WHERE entry_id=NEW.id)
            ORDER BY w.account_id LOOP
            UPDATE wallet_accounts SET revision=revision+1 WHERE account_id=wallet_id;
        END LOOP;
        FOR wallet_id IN SELECT w.account_id FROM wallet_accounts w
            WHERE w.account_id IN (SELECT account_id FROM journal_lines WHERE entry_id=NEW.id)
            ORDER BY w.account_id LOOP
            IF wallet_available_rial(wallet_id) < 0 THEN
                RAISE EXCEPTION 'Posting would spend reserved or unavailable wallet funds';
            END IF;
        END LOOP;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER check_wallet_posting AFTER UPDATE ON journal_entries
FOR EACH ROW EXECUTE FUNCTION check_wallet_posting();

CREATE FUNCTION protect_service_order() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'Order history cannot be deleted'; END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status != 'pending' THEN RAISE EXCEPTION 'Orders start pending'; END IF;
        IF NOT EXISTS (SELECT 1 FROM users u JOIN telegram_identities t ON t.user_id=u.id
                       WHERE u.id=NEW.beneficiary_user_id AND u.is_active) OR
           NOT EXISTS (SELECT 1 FROM users u JOIN telegram_identities t ON t.user_id=u.id
                       WHERE u.id=NEW.purchaser_user_id AND u.is_active) THEN
            RAISE EXCEPTION 'Orders require verified active users';
        END IF;
        IF NOT EXISTS (SELECT 1 FROM product_versions v WHERE v.id=NEW.product_version_id
            AND v.product_id=NEW.product_id AND v.traffic_bytes=NEW.traffic_bytes
            AND v.duration_days=NEW.duration_days AND v.selling_price_rials=NEW.selling_price_rial
            AND v.cost_per_gb_rials=NEW.cost_per_gb_rial) THEN
            RAISE EXCEPTION 'Quote must match the selected immutable catalog terms';
        END IF;
    ELSE
        IF (to_jsonb(NEW) - ARRAY['status','updated_at','closed_at']) IS DISTINCT FROM
           (to_jsonb(OLD) - ARRAY['status','updated_at','closed_at']) THEN
            RAISE EXCEPTION 'Order identity and quote are immutable';
        END IF;
        IF NOT ((OLD.status='pending' AND NEW.status IN ('reserved','cancelled','invalidated')) OR
                (OLD.status='reserved' AND NEW.status IN ('cancelled','invalidated'))) THEN
            RAISE EXCEPTION 'Invalid unpaid order transition';
        END IF;
        NEW.updated_at := clock_timestamp();
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER protect_service_orders BEFORE INSERT OR UPDATE OR DELETE ON service_orders
FOR EACH ROW EXECUTE FUNCTION protect_service_order();
CREATE TRIGGER protect_order_funding BEFORE UPDATE OR DELETE ON order_funding
FOR EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation();

CREATE FUNCTION protect_wallet_hold() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE purchaser uuid; order_status text; wallet_id uuid;
BEGIN
    IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'Hold history cannot be deleted'; END IF;
    SELECT purchaser_user_id, status INTO purchaser, order_status FROM service_orders
        WHERE id=NEW.order_id FOR UPDATE;
    IF purchaser IS DISTINCT FROM NEW.user_id THEN
        RAISE EXCEPTION 'Hold must use the purchaser wallet';
    END IF;
    SELECT account_id INTO wallet_id FROM wallet_accounts
        WHERE user_id=NEW.user_id AND source=NEW.source;
    UPDATE wallet_accounts SET revision=revision+1 WHERE account_id=wallet_id;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status != 'active' OR order_status NOT IN ('pending','reserved') THEN
            RAISE EXCEPTION 'New hold requires a pending unpaid order';
        END IF;
        IF NOT EXISTS (SELECT 1 FROM ledger_accounts WHERE id=wallet_id AND enabled) OR
           wallet_available_rial(wallet_id) < NEW.amount_rial THEN
            RAISE EXCEPTION 'Insufficient available wallet funds';
        END IF;
    ELSE
        IF (to_jsonb(NEW) - ARRAY['status','closed_at','consumed_entry_id']) IS DISTINCT FROM
           (to_jsonb(OLD) - ARRAY['status','closed_at','consumed_entry_id']) OR
           OLD.status != 'active' OR NEW.status != 'released' OR
           order_status NOT IN ('cancelled','invalidated') THEN
            RAISE EXCEPTION 'Only unpaid cancellation can release a hold; settlement is deferred';
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER protect_wallet_holds BEFORE INSERT OR UPDATE OR DELETE ON wallet_holds
FOR EACH ROW EXECUTE FUNCTION protect_wallet_hold();

CREATE FUNCTION check_order_funding() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE oid uuid; ord service_orders; funding order_funding; cash numeric; promo numeric;
BEGIN
    IF TG_TABLE_NAME='service_orders' THEN oid:=NEW.id; ELSE oid:=NEW.order_id; END IF;
    SELECT * INTO ord FROM service_orders WHERE id=oid;
    SELECT * INTO funding FROM order_funding WHERE order_id=oid;
    IF funding.order_id IS NULL THEN
        IF ord.status='reserved' OR EXISTS (SELECT 1 FROM wallet_holds WHERE order_id=oid) THEN
            RAISE EXCEPTION 'Reserved order/holds require a funding plan';
        END IF;
        RETURN NULL;
    END IF;
    IF ord.status='pending' OR funding.service_amount_rial != ord.service_amount_rial THEN
        RAISE EXCEPTION 'Funding must match the frozen order';
    END IF;
    SELECT coalesce(sum(amount_rial::numeric) FILTER (WHERE source='cash'), 0),
           coalesce(sum(amount_rial::numeric) FILTER (WHERE source='promotional'), 0)
        INTO cash, promo FROM wallet_holds WHERE order_id=oid;
    IF cash != funding.cash_contribution_rial OR promo != funding.promotional_contribution_rial
       OR EXISTS (SELECT 1 FROM wallet_holds WHERE order_id=oid AND
           status != CASE WHEN ord.status='reserved' THEN 'active' ELSE 'released' END) THEN
        RAISE EXCEPTION 'Funding and hold amounts/lifecycle must agree';
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER coherent_order_funding AFTER INSERT OR UPDATE ON service_orders
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_order_funding();
CREATE CONSTRAINT TRIGGER coherent_funding_holds AFTER INSERT ON order_funding
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_order_funding();
CREATE CONSTRAINT TRIGGER coherent_hold_funding AFTER INSERT OR UPDATE ON wallet_holds
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_order_funding();
    """)
