"""promotions_referrals_controls"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0010_promotions_controls"
down_revision = "0009_sms_settlement"
branch_labels = None
depends_on = None


def upgrade() -> None:

    op.create_table(
        "discount_codes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("revision", sa.BigInteger(), server_default="0", nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code"),
    )
    op.create_table(
        "referral_invites",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("token", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("user_id"),
        sa.UniqueConstraint("token"),
    )
    op.create_table(
        "referral_relationships",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("referrer_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint("user_id != referrer_id", name="ck_referral_not_self"),
        sa.ForeignKeyConstraint(
            ["referrer_id"],
            ["users.id"],
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("user_id"),
    )
    op.create_index(
        op.f("ix_referral_relationships_referrer_id"),
        "referral_relationships",
        ["referrer_id"],
        unique=False,
    )
    op.create_table(
        "broadcast_jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("actor_admin_id", sa.Uuid(), nullable=False),
        sa.Column("audience", sa.String(length=16), nullable=False),
        sa.Column("message", sa.String(length=4096), nullable=False),
        sa.Column("cursor", sa.Uuid(), nullable=True),
        sa.Column("complete", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint("audience IN ('all','buyers')", name="ck_broadcast_audience"),
        sa.ForeignKeyConstraint(
            ["actor_admin_id"],
            ["admins.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "customer_configurations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("settings", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("actor_admin_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "kind IN ('channels','guides','support')", name="ck_customer_config_kind"
        ),
        sa.ForeignKeyConstraint(
            ["actor_admin_id"],
            ["admins.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_customer_configurations_kind"), "customer_configurations", ["kind"], unique=False
    )
    op.create_table(
        "customer_control_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("actor_admin_id", sa.Uuid(), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.String(length=1000), nullable=False),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["actor_admin_id"],
            ["admins.id"],
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_control_target_time", "customer_control_events", ["user_id", "created_at"], unique=False
    )
    op.create_table(
        "discount_policies",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("code_id", sa.Uuid(), nullable=False),
        sa.Column("settings", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("actor_admin_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["actor_admin_id"],
            ["admins.id"],
        ),
        sa.ForeignKeyConstraint(
            ["code_id"],
            ["discount_codes.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_discount_policies_code_id"), "discount_policies", ["code_id"], unique=False
    )
    op.create_table(
        "promotional_grants",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("amount_rial", sa.BigInteger(), nullable=False),
        sa.Column("source", sa.String(length=24), nullable=False),
        sa.Column("reason", sa.String(length=1000), nullable=False),
        sa.Column("actor_admin_id", sa.Uuid(), nullable=True),
        sa.Column("journal_entry_id", sa.Uuid(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "source IN ('manual','campaign','compensation','ledger','legacy')",
            name="ck_promo_source",
        ),
        sa.CheckConstraint("amount_rial > 0", name="ck_promo_grant_amount"),
        sa.ForeignKeyConstraint(
            ["actor_admin_id"],
            ["admins.id"],
        ),
        sa.ForeignKeyConstraint(
            ["journal_entry_id"],
            ["journal_entries.id"],
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_promo_user_expiry",
        "promotional_grants",
        ["user_id", "expires_at", "created_at"],
        unique=False,
    )
    op.create_table(
        "referral_policies",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("rate_bps", sa.Integer(), nullable=False),
        sa.Column("actor_admin_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint("rate_bps BETWEEN 0 AND 10000", name="ck_referral_rate"),
        sa.ForeignKeyConstraint(
            ["actor_admin_id"],
            ["admins.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "customer_blocks",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("blocked", sa.Boolean(), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["event_id"],
            ["customer_control_events.id"],
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("user_id"),
    )
    op.create_table(
        "membership_checks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("configuration_id", sa.Uuid(), nullable=False),
        sa.Column("verified", sa.Boolean(), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["configuration_id"],
            ["customer_configurations.id"],
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_membership_user_time", "membership_checks", ["user_id", "checked_at"], unique=False
    )
    op.create_table(
        "promotional_adjustments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("grant_id", sa.Uuid(), nullable=False),
        sa.Column("amount_rial", sa.BigInteger(), nullable=False),
        sa.Column("journal_entry_id", sa.Uuid(), nullable=False),
        sa.Column("reason", sa.String(length=24), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint("amount_rial > 0", name="ck_promo_adjustment_amount"),
        sa.ForeignKeyConstraint(
            ["grant_id"],
            ["promotional_grants.id"],
        ),
        sa.ForeignKeyConstraint(
            ["journal_entry_id"],
            ["journal_entries.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_promotional_adjustments_grant_id"),
        "promotional_adjustments",
        ["grant_id"],
        unique=False,
    )
    op.create_table(
        "discount_snapshots",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("policy_id", sa.Uuid(), nullable=False),
        sa.Column("amount_rial", sa.BigInteger(), nullable=False),
        sa.Column("eligibility_basis", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint("amount_rial >= 0", name="ck_discount_snapshot_amount"),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["service_orders.id"],
        ),
        sa.ForeignKeyConstraint(
            ["policy_id"],
            ["discount_policies.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_discount_snapshots_order_id"), "discount_snapshots", ["order_id"], unique=False
    )
    op.create_table(
        "promotional_allocations",
        sa.Column("hold_id", sa.Uuid(), nullable=False),
        sa.Column("grant_id", sa.Uuid(), nullable=False),
        sa.Column("amount_rial", sa.BigInteger(), nullable=False),
        sa.CheckConstraint("amount_rial > 0", name="ck_promo_allocation_amount"),
        sa.ForeignKeyConstraint(
            ["grant_id"],
            ["promotional_grants.id"],
        ),
        sa.ForeignKeyConstraint(
            ["hold_id"],
            ["wallet_holds.id"],
        ),
        sa.PrimaryKeyConstraint("hold_id", "grant_id"),
    )
    op.create_table(
        "discount_redemptions",
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("code_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("snapshot_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["code_id"],
            ["discount_codes.id"],
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["order_settlements.order_id"],
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["discount_snapshots.id"],
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("order_id"),
        sa.UniqueConstraint("snapshot_id"),
    )
    op.create_index(
        op.f("ix_discount_redemptions_code_id"), "discount_redemptions", ["code_id"], unique=False
    )
    op.create_index(
        op.f("ix_discount_redemptions_user_id"), "discount_redemptions", ["user_id"], unique=False
    )
    op.create_table(
        "referral_commissions",
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("referrer_id", sa.Uuid(), nullable=False),
        sa.Column("policy_id", sa.Uuid(), nullable=False),
        sa.Column("base_rial", sa.BigInteger(), nullable=False),
        sa.Column("amount_rial", sa.BigInteger(), nullable=False),
        sa.Column("journal_entry_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint("base_rial >= 0 AND amount_rial >= 0", name="ck_commission_amount"),
        sa.ForeignKeyConstraint(
            ["journal_entry_id"],
            ["journal_entries.id"],
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["order_settlements.order_id"],
        ),
        sa.ForeignKeyConstraint(
            ["policy_id"],
            ["referral_policies.id"],
        ),
        sa.ForeignKeyConstraint(
            ["referrer_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("order_id"),
        sa.UniqueConstraint("journal_entry_id"),
    )
    op.create_index(
        op.f("ix_referral_commissions_referrer_id"),
        "referral_commissions",
        ["referrer_id"],
        unique=False,
    )
    op.add_column(
        "order_funding",
        sa.Column("cash_real_money_rial", sa.BigInteger(), server_default="0", nullable=False),
    )
    op.add_column(
        "service_orders",
        sa.Column("discount_amount_rial", sa.BigInteger(), server_default="0", nullable=False),
    )
    op.add_column("service_orders", sa.Column("discount_snapshot_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_order_discount",
        "service_orders",
        "discount_snapshots",
        ["discount_snapshot_id"],
        ["id"],
        use_alter=True,
    )
    op.drop_constraint("ck_order_money", "service_orders", type_="check")
    op.create_check_constraint(
        "ck_order_money",
        "service_orders",
        "selling_price_rial > 0 AND service_amount_rial >= 0 AND service_amount_rial = "
        "selling_price_rial - discount_amount_rial AND cost_per_gb_rial >= 0",
    )
    op.drop_constraint("ck_funding_amounts", "order_funding", type_="check")
    op.create_check_constraint(
        "ck_funding_amounts",
        "order_funding",
        "service_amount_rial >= 0 AND cash_contribution_rial >= 0 AND "
        "promotional_contribution_rial >= 0 AND bank_base_remainder_rial >= 0",
    )
    op.create_check_constraint(
        "ck_funding_real_cash",
        "order_funding",
        "cash_real_money_rial >= 0 AND cash_real_money_rial <= cash_contribution_rial",
    )
    op.drop_constraint("ck_admin_audit_action", "admin_audit_logs", type_="check")
    op.create_check_constraint(
        "ck_admin_audit_action",
        "admin_audit_logs",
        "action IN ('owner.initialized', 'admin.created', 'admin.updated', 'admin.roles_changed', "
        "'role.created', 'role.permissions_changed', 'user.updated', 'session.created', "
        "'session.logged_out', 'session.revoked', 'category.created', 'category.updated', "
        "'product.created', 'product.updated', 'version.published', 'version.selected', "
        "'provider.created', 'provider.updated', 'group.created', 'group.updated', "
        "'mapping.created', 'mapping.updated', 'trial_policy.created', 'trial_policy.updated', "
        "'trial.issued', 'subscription.disable_requested', 'order.created', 'order.funded', "
        "'order.cancelled', 'order.invalidated', 'bank.saved', 'destination.saved', "
        "'payment_policy.published', 'attempt.created', 'attempt.expired', 'attempt.cancelled', "
        "'receipt.submitted', 'late_claim.created', 'sms.configured', 'parser.configured', "
        "'review.decided', 'parser.suspended', 'promotion.configured', 'customer.controlled', "
        "'customer.configured', 'broadcast.created', 'order.discounted')",
    )
    op.drop_constraint("ck_admin_audit_target", "admin_audit_logs", type_="check")
    op.create_check_constraint(
        "ck_admin_audit_target",
        "admin_audit_logs",
        "target_type IN ('user', 'admin', 'role', 'admin_session', 'category', 'product', "
        "'product_version', 'provider', 'provider_group', 'provider_mapping', 'trial_policy', "
        "'trial_grant', 'subscription', 'order', 'bank', 'destination', 'payment_policy', "
        "'attempt', 'receipt', 'late_claim', 'sms_device', 'sms_policy', 'sms_sender', "
        "'sms_mapping', 'bank_parser', 'payment_review', 'discount_policy', 'referral_policy', "
        "'customer_control', 'customer_config', 'broadcast')",
    )
    op.drop_constraint("ck_audit_actor", "admin_audit_logs", type_="check")
    op.create_check_constraint(
        "ck_audit_actor",
        "admin_audit_logs",
        "(actor_admin_id IS NOT NULL AND actor_user_id IS NULL) OR (actor_admin_id IS NULL AND "
        "actor_user_id IS NOT NULL AND ((action IN "
        "('order.discounted','order.created','order.funded','order.cancelled','order.invalidated') "
        "AND target_type = 'order') OR (action IN "
        "('attempt.created','attempt.expired','attempt.cancelled') AND target_type = 'attempt') "
        "OR (action = 'receipt.submitted' AND target_type = 'receipt') OR (action = "
        "'late_claim.created' AND target_type = 'late_claim'))) OR (actor_admin_id IS NULL AND "
        "actor_user_id IS NULL AND action = 'parser.suspended' AND target_type = 'bank_parser')",
    )
    op.create_unique_constraint(
        "uq_promo_credit", "promotional_grants", ["user_id", "journal_entry_id"]
    )
    op.execute(BACKFILL)
    op.execute(ORDER_GUARD)
    op.execute(FINANCIAL_GUARD)
    op.execute(GUARDS)
    op.execute(
        "CREATE TRIGGER retain_discount_policies BEFORE UPDATE OR DELETE ON discount_policies FOR "
        "EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation()"
    )
    op.execute(
        "CREATE TRIGGER retain_discount_snapshots BEFORE UPDATE OR DELETE ON discount_snapshots "
        "FOR EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation()"
    )
    op.execute(
        "CREATE TRIGGER retain_discount_redemptions BEFORE UPDATE OR DELETE ON "
        "discount_redemptions FOR EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation()"
    )
    op.execute(
        "CREATE TRIGGER retain_promotional_grants BEFORE UPDATE OR DELETE ON promotional_grants "
        "FOR EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation()"
    )
    op.execute(
        "CREATE TRIGGER retain_promotional_allocations BEFORE UPDATE OR DELETE ON "
        "promotional_allocations FOR EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation()"
    )
    op.execute(
        "CREATE TRIGGER retain_promotional_adjustments BEFORE UPDATE OR DELETE ON "
        "promotional_adjustments FOR EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation()"
    )
    op.execute(
        "CREATE TRIGGER retain_referral_relationships BEFORE UPDATE OR DELETE ON "
        "referral_relationships FOR EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation()"
    )
    op.execute(
        "CREATE TRIGGER retain_referral_policies BEFORE UPDATE OR DELETE ON referral_policies FOR "
        "EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation()"
    )
    op.execute(
        "CREATE TRIGGER retain_referral_commissions BEFORE UPDATE OR DELETE ON "
        "referral_commissions FOR EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation()"
    )
    op.execute(
        "CREATE TRIGGER retain_referral_invites BEFORE UPDATE OR DELETE ON referral_invites FOR "
        "EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation()"
    )
    op.execute(
        "CREATE TRIGGER retain_customer_configurations BEFORE UPDATE OR DELETE ON "
        "customer_configurations FOR EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation()"
    )
    op.execute(
        "CREATE TRIGGER retain_customer_control_events BEFORE UPDATE OR DELETE ON "
        "customer_control_events FOR EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation()"
    )
    op.execute(
        "CREATE TRIGGER retain_membership_checks BEFORE UPDATE OR DELETE ON membership_checks FOR "
        "EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation()"
    )
    op.execute(
        "INSERT INTO permissions(key) VALUES "
        "('discounts.read'),('discounts.manage'),('promotional.read'),"
        "('promotional.grant'),('referral.read'),('referral.manage'),"
        "('wallet_admin.read'),('wallet_admin.adjust'),('users.block'),"
        "('broadcasts.manage'),('channels.manage'),('guides.manage'),('support.manage') "
        "ON CONFLICT DO NOTHING"
    )


def downgrade() -> None:
    op.execute(
        "DO $$ BEGIN IF EXISTS(SELECT 1 FROM promotional_grants) OR EXISTS(SELECT 1 FROM "
        "discount_snapshots) OR EXISTS(SELECT 1 FROM referral_relationships) OR EXISTS(SELECT 1 "
        "FROM customer_control_events) OR EXISTS(SELECT 1 FROM customer_configurations) OR "
        "EXISTS(SELECT 1 FROM discount_policies) OR EXISTS(SELECT 1 FROM referral_policies) OR "
        "EXISTS(SELECT 1 FROM broadcast_jobs) THEN RAISE EXCEPTION 'Phase 3-D.1 history requires "
        "archive/recovery; downgrade is disposable-only'; END IF; END $$"
    )
    op.execute("DROP TRIGGER funding_cash_provenance ON order_funding")
    op.execute("DROP FUNCTION guard_funding_cash_provenance()")
    op.execute("DROP TRIGGER coherent_discount_order ON service_orders")
    op.execute("DROP TRIGGER settlement_commission ON order_settlements")
    op.execute("DROP TRIGGER register_promo_credit ON journal_entries")
    op.execute("DROP TRIGGER promo_journal_conservation ON journal_entries")
    op.execute("DROP TRIGGER promo_hold_conservation ON wallet_holds")
    op.execute(PREVIOUS_ORDER_GUARD)
    op.execute(PREVIOUS_FINANCIAL_GUARD)
    op.drop_constraint("ck_funding_real_cash", "order_funding", type_="check")
    op.drop_constraint("ck_order_money", "service_orders", type_="check")
    op.create_check_constraint(
        "ck_order_money",
        "service_orders",
        "selling_price_rial > 0 AND service_amount_rial = selling_price_rial AND cost_per_gb_rial "
        ">= 0",
    )
    op.drop_constraint("ck_funding_amounts", "order_funding", type_="check")
    op.create_check_constraint(
        "ck_funding_amounts",
        "order_funding",
        "service_amount_rial > 0 AND cash_contribution_rial >= 0 AND "
        "promotional_contribution_rial >= 0 AND bank_base_remainder_rial >= 0",
    )
    op.drop_constraint("ck_admin_audit_action", "admin_audit_logs", type_="check")
    op.execute(
        "ALTER TABLE admin_audit_logs ADD CONSTRAINT ck_admin_audit_action CHECK (action IN "
        "('owner.initialized', 'admin.created', 'admin.updated', 'admin.roles_changed', "
        "'role.created', 'role.permissions_changed', 'user.updated', 'session.created', "
        "'session.logged_out', 'session.revoked', 'category.created', 'category.updated', "
        "'product.created', 'product.updated', 'version.published', 'version.selected', "
        "'provider.created', 'provider.updated', 'group.created', 'group.updated', "
        "'mapping.created', 'mapping.updated', 'trial_policy.created', "
        "'trial_policy.updated', 'trial.issued', 'subscription.disable_requested', "
        "'order.created', 'order.funded', 'order.cancelled', 'order.invalidated', "
        "'bank.saved', 'destination.saved', 'payment_policy.published', 'attempt.created', "
        "'attempt.expired', 'attempt.cancelled', 'receipt.submitted', 'late_claim.created', "
        "'sms.configured', 'parser.configured', 'review.decided', 'parser.suspended')) NOT "
        "VALID"
    )
    op.drop_constraint("ck_admin_audit_target", "admin_audit_logs", type_="check")
    op.execute(
        "ALTER TABLE admin_audit_logs ADD CONSTRAINT ck_admin_audit_target CHECK (target_type "
        "IN ('user', 'admin', 'role', 'admin_session', 'category', 'product', "
        "'product_version', 'provider', 'provider_group', 'provider_mapping', 'trial_policy', "
        "'trial_grant', 'subscription', 'order', 'bank', 'destination', 'payment_policy', "
        "'attempt', 'receipt', 'late_claim', 'sms_device', 'sms_policy', 'sms_sender', "
        "'sms_mapping', 'bank_parser', 'payment_review')) NOT VALID"
    )
    op.drop_constraint("ck_audit_actor", "admin_audit_logs", type_="check")
    op.execute(
        "ALTER TABLE admin_audit_logs ADD CONSTRAINT ck_audit_actor CHECK ((actor_admin_id IS "
        "NOT NULL AND actor_user_id IS NULL) OR (actor_admin_id IS NULL AND actor_user_id IS "
        "NOT NULL AND ((action IN "
        "('order.created','order.funded','order.cancelled','order.invalidated') AND "
        "target_type = 'order') OR (action IN "
        "('attempt.created','attempt.expired','attempt.cancelled') AND target_type = "
        "'attempt') OR (action = 'receipt.submitted' AND target_type = 'receipt') OR (action "
        "= 'late_claim.created' AND target_type = 'late_claim'))) OR (actor_admin_id IS NULL "
        "AND actor_user_id IS NULL AND action = 'parser.suspended' AND target_type = "
        "'bank_parser')) NOT VALID"
    )

    op.drop_constraint("fk_order_discount", "service_orders", type_="foreignkey")
    op.drop_column("service_orders", "discount_snapshot_id")
    op.drop_column("service_orders", "discount_amount_rial")
    op.drop_column("order_funding", "cash_real_money_rial")
    op.drop_index(op.f("ix_referral_commissions_referrer_id"), table_name="referral_commissions")
    op.drop_table("referral_commissions")
    op.drop_index(op.f("ix_discount_redemptions_user_id"), table_name="discount_redemptions")
    op.drop_index(op.f("ix_discount_redemptions_code_id"), table_name="discount_redemptions")
    op.drop_table("discount_redemptions")
    op.drop_table("promotional_allocations")
    op.drop_index(op.f("ix_discount_snapshots_order_id"), table_name="discount_snapshots")
    op.drop_table("discount_snapshots")
    op.drop_index(op.f("ix_promotional_adjustments_grant_id"), table_name="promotional_adjustments")
    op.drop_table("promotional_adjustments")
    op.drop_index("ix_membership_user_time", table_name="membership_checks")
    op.drop_table("membership_checks")
    op.drop_table("customer_blocks")
    op.drop_table("referral_policies")
    op.drop_index("ix_promo_user_expiry", table_name="promotional_grants")
    op.drop_table("promotional_grants")
    op.drop_index(op.f("ix_discount_policies_code_id"), table_name="discount_policies")
    op.drop_table("discount_policies")
    op.drop_index("ix_control_target_time", table_name="customer_control_events")
    op.drop_table("customer_control_events")
    op.drop_index(op.f("ix_customer_configurations_kind"), table_name="customer_configurations")
    op.drop_table("customer_configurations")
    op.drop_table("broadcast_jobs")
    op.drop_index(
        op.f("ix_referral_relationships_referrer_id"), table_name="referral_relationships"
    )
    op.drop_table("referral_relationships")
    op.drop_table("referral_invites")
    op.drop_table("discount_codes")
    op.execute("DROP FUNCTION guard_discount_snapshot()")
    op.execute("DROP FUNCTION guard_discount_redemption()")
    op.execute("DROP FUNCTION check_discount_order()")
    op.execute("DROP FUNCTION guard_referral_assignment()")
    op.execute("DROP FUNCTION check_referral_commission()")
    op.execute("DROP FUNCTION guard_promo_allocation()")
    op.execute("DROP FUNCTION register_promo_credit()")
    op.execute("DROP FUNCTION check_promo_conservation()")
    op.execute("DROP FUNCTION promo_remaining(uuid,boolean)")


BACKFILL = """
INSERT INTO promotional_grants(id,user_id,amount_rial,source,reason)
SELECT gen_random_uuid(), w.user_id, wallet_available_rial(w.account_id)+coalesce((SELECT
sum(amount_rial) FROM wallet_holds WHERE user_id=w.user_id AND source='promotional' AND
status='active'),0), 'legacy', 'Phase 3-C ledger balance checkpoint; original grant buckets were
not recorded'
FROM wallet_accounts w WHERE source='promotional' AND
wallet_available_rial(w.account_id)+coalesce((SELECT sum(amount_rial) FROM wallet_holds WHERE
user_id=w.user_id AND source='promotional' AND status='active'),0)>0;
INSERT INTO promotional_allocations(hold_id,grant_id,amount_rial)
SELECT h.id,g.id,h.amount_rial FROM wallet_holds h JOIN promotional_grants g ON
g.user_id=h.user_id AND g.source='legacy' WHERE h.source='promotional' AND h.status='active';
"""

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
            AND v.duration_days=NEW.duration_days AND v.selling_price_rials=NEW.selling_price_rial
            AND v.cost_per_gb_rials=NEW.cost_per_gb_rial) THEN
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

PREVIOUS_ORDER_GUARD = """
CREATE OR REPLACE FUNCTION protect_service_order() RETURNS trigger LANGUAGE plpgsql AS $$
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
                (OLD.status='reserved' AND NEW.status IN ('cancelled','invalidated','paid'))) THEN
            RAISE EXCEPTION 'Invalid unpaid order transition';
        END IF;
        NEW.updated_at := clock_timestamp();
    END IF;
    RETURN NEW;
END $$;
"""

FINANCIAL_GUARD = """
CREATE OR REPLACE FUNCTION check_payment_settlement() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE oid uuid; pid uuid; ord service_orders; pay accepted_payments; a payment_attempts;
        r payment_reviews; alloc payment_allocations; st order_settlements; hold wallet_holds;
        funding order_funding; expected_lines integer;
BEGIN
    IF TG_TABLE_NAME='accepted_payments' THEN pid:=NEW.id;
    ELSIF TG_TABLE_NAME IN
        ('payment_allocations','payment_receipt_consumptions','sms_evidence_consumptions') THEN
        pid:=NEW.payment_id;
    ELSIF TG_TABLE_NAME='service_orders' THEN oid:=NEW.id;
    ELSIF TG_TABLE_NAME IN ('order_settlements','wallet_holds','payment_attempts') THEN
        oid:=NEW.order_id;
    ELSIF TG_TABLE_NAME='payment_reviews' THEN
        SELECT * INTO r FROM payment_reviews WHERE id=NEW.id;
        SELECT id INTO pid FROM accepted_payments WHERE review_id=r.id;
        IF (r.decision IN ('ACCEPT','AUTO_ACCEPT','CASH_CREDIT')) IS TRUE AND pid IS NULL THEN
            RAISE EXCEPTION 'Financial decision requires accepted effect';
        END IF;
        IF r.decision='REJECT' AND pid IS NOT NULL THEN RAISE EXCEPTION 'Rejected evidence
        cannot pay'; END IF;
    END IF;
    IF pid IS NOT NULL THEN
        SELECT * INTO pay FROM accepted_payments WHERE id=pid;
        SELECT * INTO r FROM payment_reviews WHERE id=pay.review_id;
        SELECT * INTO a FROM payment_attempts WHERE id=r.attempt_id;
        SELECT * INTO ord FROM service_orders WHERE id=a.order_id;
        IF pay.destination_id!=a.destination_id OR pay.user_id!=ord.purchaser_user_id OR
           r.actual_amount_rial IS DISTINCT FROM pay.amount_rial OR
           r.actor_admin_id IS DISTINCT FROM pay.actor_admin_id OR
           r.decision IS DISTINCT FROM (CASE WHEN pay.purpose='CASH_WALLET' THEN 'CASH_CREDIT'
                WHEN pay.provenance='AUTO' THEN 'AUTO_ACCEPT' ELSE 'ACCEPT' END) OR
           NOT EXISTS (SELECT 1 FROM journal_entries WHERE id=pay.journal_entry_id AND
        status='posted') OR
           NOT EXISTS (SELECT 1 FROM payment_receipt_consumptions WHERE payment_id=pid) OR
           EXISTS (SELECT 1 FROM payment_receipt_consumptions c JOIN payment_receipts pr ON
        pr.id=c.receipt_id
                   WHERE c.payment_id=pid AND (pr.attempt_id!=a.id OR
        pr.checksum_sha256!=c.checksum_sha256)) THEN
            RAISE EXCEPTION 'Accepted payment requires coherent review, receipt and posted
        journal';
        END IF;
        IF EXISTS (SELECT 1 FROM sms_evidence_consumptions c JOIN sms_events ev ON
        ev.id=c.event_id
            WHERE c.payment_id=pid AND (ev.is_test OR ev.event_type!='sms:received' OR
                NOT EXISTS (SELECT 1 FROM review_sms_evidence re WHERE re.review_id=r.id AND
        re.event_id=ev.id))) THEN
            RAISE EXCEPTION 'Consumed bank evidence must be production and linked to its review';
        END IF;
        IF pay.sms_event_id IS NOT NULL AND
           NOT EXISTS (SELECT 1 FROM sms_evidence_consumptions WHERE event_id=pay.sms_event_id
        AND payment_id=pid) THEN
            RAISE EXCEPTION 'Accepted SMS must be financially claimed';
        END IF;
        IF pay.sms_event_id IS NOT NULL AND
           (NOT EXISTS (SELECT 1 FROM sms_events WHERE id=pay.sms_event_id AND NOT is_test AND
        event_type='sms:received') OR
            NOT EXISTS (SELECT 1 FROM review_sms_evidence WHERE review_id=r.id AND
        event_id=pay.sms_event_id)) THEN
            RAISE EXCEPTION 'Production linked bank evidence required';
        END IF;
        IF pay.provenance='AUTO' AND (pay.sms_event_id IS NULL OR
           NOT EXISTS (SELECT 1 FROM sms_processing WHERE event_id=pay.sms_event_id AND
        category='CREDIT'
                        AND amount_rial=pay.amount_rial AND destination_id=pay.destination_id) OR
           NOT EXISTS (SELECT 1 FROM payment_receipts WHERE attempt_id=a.id AND
        submission_type='normal' AND created_at<a.deadline)) THEN
            RAISE EXCEPTION 'Automatic acceptance requires corroborated credit and timely
        receipt';
        END IF;
        IF NOT EXISTS (SELECT 1 FROM journal_lines l JOIN ledger_accounts ac ON ac.id=l.account_id
             WHERE l.entry_id=pay.journal_entry_id AND l.side='debit' AND
        l.amount_rials=pay.amount_rial
             AND ac.code='bank.'||replace(pay.destination_id::text,'-','') AND
        ac.classification='asset') THEN
            RAISE EXCEPTION 'Accepted bank cash must be posted';
        END IF;
        IF pay.purpose='ORDER' THEN
            SELECT * INTO alloc FROM payment_allocations WHERE payment_id=pid;
            IF alloc.payment_id IS NULL OR alloc.attempt_id!=a.id OR alloc.order_id!=a.order_id OR
               alloc.bank_base_rial!=a.base_remainder_rial OR alloc.uplift_rial!=a.uplift_rial OR
               pay.amount_rial!=a.expected_amount_rial OR a.status!='accepted' THEN
                RAISE EXCEPTION 'Accepted allocation must match frozen exact quote';
            END IF;
            oid:=a.order_id;
        ELSE
            IF EXISTS (SELECT 1 FROM payment_allocations WHERE payment_id=pid) OR
               (SELECT count(*) FROM journal_lines WHERE entry_id=pay.journal_entry_id)!=2 OR
               NOT EXISTS (SELECT 1 FROM journal_lines l JOIN wallet_accounts w ON
        w.account_id=l.account_id
                   WHERE l.entry_id=pay.journal_entry_id AND w.user_id=pay.user_id AND
        w.source='cash'
                         AND l.side='credit' AND l.amount_rials=pay.amount_rial) THEN
                RAISE EXCEPTION 'Bank-to-wallet must credit only cash, without allocation';
            END IF;
        END IF;
    END IF;
    IF oid IS NOT NULL THEN
        SELECT * INTO ord FROM service_orders WHERE id=oid;
        SELECT * INTO st FROM order_settlements WHERE order_id=oid;
        SELECT * INTO funding FROM order_funding WHERE order_id=oid;
        IF (ord.status='paid') IS DISTINCT FROM (st.order_id IS NOT NULL) THEN
            RAISE EXCEPTION 'Paid order requires one settlement';
        END IF;
        IF EXISTS (SELECT 1 FROM payment_attempts pa WHERE pa.order_id=oid AND
        pa.status='accepted'
                   AND NOT EXISTS (SELECT 1 FROM payment_allocations al WHERE
        al.attempt_id=pa.id)) THEN
            RAISE EXCEPTION 'Accepted attempt requires allocation';
        END IF;
        IF st.order_id IS NOT NULL THEN
            IF NOT EXISTS (SELECT 1 FROM journal_entries WHERE id=st.journal_entry_id AND
        status='posted') OR
               NOT EXISTS (SELECT 1 FROM outbox_events WHERE
        event_type='order.fulfillment_requested'
                            AND aggregate_id=oid AND
        deduplication_key='order.fulfill.'||oid::text) OR
               (funding.bank_base_remainder_rial=0) IS DISTINCT FROM (st.payment_id IS NULL) OR
               (st.payment_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM payment_allocations al
                   JOIN accepted_payments ap ON ap.id=al.payment_id WHERE al.order_id=oid
                   AND ap.id=st.payment_id AND ap.journal_entry_id=st.journal_entry_id)) THEN
                RAISE EXCEPTION 'Settlement requires coherent journal, bank allocation and
        fulfillment intent';
            END IF;
            FOR hold IN SELECT * FROM wallet_holds WHERE order_id=oid LOOP
                IF hold.status!='consumed' OR hold.consumed_entry_id!=st.journal_entry_id OR
                   NOT EXISTS (SELECT 1 FROM journal_lines l JOIN wallet_accounts w ON
        w.account_id=l.account_id
                      WHERE l.entry_id=st.journal_entry_id AND w.user_id=hold.user_id AND
        w.source=hold.source
                        AND l.side='debit' AND l.amount_rials=hold.amount_rial) THEN
                    RAISE EXCEPTION 'Hold consumption must debit its frozen source exactly once';
                END IF;
            END LOOP;
            IF NOT EXISTS (SELECT 1 FROM journal_lines l JOIN ledger_accounts ac ON
        ac.id=l.account_id
                 WHERE l.entry_id=st.journal_entry_id AND l.side='credit' AND
        l.amount_rials=ord.selling_price_rial
                   AND ac.code='orders.awaiting_fulfillment' AND ac.classification='liability')
        THEN
                RAISE EXCEPTION 'Service base must remain separate from uplift';
            END IF;
            SELECT * INTO alloc FROM payment_allocations WHERE order_id=oid;
            IF alloc.uplift_rial>0 AND NOT EXISTS (SELECT 1 FROM journal_lines l JOIN
        ledger_accounts ac ON ac.id=l.account_id
                 WHERE l.entry_id=st.journal_entry_id AND l.side='credit' AND
        l.amount_rials=alloc.uplift_rial
                   AND ac.code='payments.matching_uplift' AND ac.classification='liability') THEN
                RAISE EXCEPTION 'Uplift must be recorded separately';
            END IF;
            IF ord.discount_amount_rial>0 AND NOT EXISTS(SELECT 1 FROM journal_lines l JOIN
ledger_accounts ac ON ac.id=l.account_id WHERE l.entry_id=st.journal_entry_id AND l.side='debit'
AND l.amount_rials=ord.discount_amount_rial AND ac.code='orders.discounts' AND
ac.classification='expense') THEN RAISE EXCEPTION 'Discount posting required'; END IF;
            expected_lines:=1+CASE WHEN ord.discount_amount_rial>0 THEN 1 ELSE 0 END+(SELECT
count(*) FROM wallet_holds WHERE order_id=oid)
                +CASE WHEN st.payment_id IS NULL THEN 0 ELSE 1 END
                +CASE WHEN alloc.uplift_rial>0 THEN 1 ELSE 0 END;
            IF (SELECT count(*) FROM journal_lines WHERE
        entry_id=st.journal_entry_id)!=expected_lines THEN
                RAISE EXCEPTION 'Unexpected settlement postings';
            END IF;
        END IF;
    END IF;
    RETURN NULL;
END $$;
"""

PREVIOUS_FINANCIAL_GUARD = """
CREATE OR REPLACE FUNCTION check_payment_settlement() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE oid uuid; pid uuid; ord service_orders; pay accepted_payments; a payment_attempts;
        r payment_reviews; alloc payment_allocations; st order_settlements; hold wallet_holds;
        funding order_funding; expected_lines integer;
BEGIN
    IF TG_TABLE_NAME='accepted_payments' THEN pid:=NEW.id;
    ELSIF TG_TABLE_NAME IN
        ('payment_allocations','payment_receipt_consumptions','sms_evidence_consumptions') THEN
        pid:=NEW.payment_id;
    ELSIF TG_TABLE_NAME='service_orders' THEN oid:=NEW.id;
    ELSIF TG_TABLE_NAME IN ('order_settlements','wallet_holds','payment_attempts') THEN
        oid:=NEW.order_id;
    ELSIF TG_TABLE_NAME='payment_reviews' THEN
        SELECT * INTO r FROM payment_reviews WHERE id=NEW.id;
        SELECT id INTO pid FROM accepted_payments WHERE review_id=r.id;
        IF (r.decision IN ('ACCEPT','AUTO_ACCEPT','CASH_CREDIT')) IS TRUE AND pid IS NULL THEN
            RAISE EXCEPTION 'Financial decision requires accepted effect';
        END IF;
        IF r.decision='REJECT' AND pid IS NOT NULL THEN RAISE EXCEPTION 'Rejected evidence
        cannot pay'; END IF;
    END IF;
    IF pid IS NOT NULL THEN
        SELECT * INTO pay FROM accepted_payments WHERE id=pid;
        SELECT * INTO r FROM payment_reviews WHERE id=pay.review_id;
        SELECT * INTO a FROM payment_attempts WHERE id=r.attempt_id;
        SELECT * INTO ord FROM service_orders WHERE id=a.order_id;
        IF pay.destination_id!=a.destination_id OR pay.user_id!=ord.purchaser_user_id OR
           r.actual_amount_rial IS DISTINCT FROM pay.amount_rial OR
           r.actor_admin_id IS DISTINCT FROM pay.actor_admin_id OR
           r.decision IS DISTINCT FROM (CASE WHEN pay.purpose='CASH_WALLET' THEN 'CASH_CREDIT'
                WHEN pay.provenance='AUTO' THEN 'AUTO_ACCEPT' ELSE 'ACCEPT' END) OR
           NOT EXISTS (SELECT 1 FROM journal_entries WHERE id=pay.journal_entry_id AND
        status='posted') OR
           NOT EXISTS (SELECT 1 FROM payment_receipt_consumptions WHERE payment_id=pid) OR
           EXISTS (SELECT 1 FROM payment_receipt_consumptions c JOIN payment_receipts pr ON
        pr.id=c.receipt_id
                   WHERE c.payment_id=pid AND (pr.attempt_id!=a.id OR
        pr.checksum_sha256!=c.checksum_sha256)) THEN
            RAISE EXCEPTION 'Accepted payment requires coherent review, receipt and posted
        journal';
        END IF;
        IF EXISTS (SELECT 1 FROM sms_evidence_consumptions c JOIN sms_events ev ON
        ev.id=c.event_id
            WHERE c.payment_id=pid AND (ev.is_test OR ev.event_type!='sms:received' OR
                NOT EXISTS (SELECT 1 FROM review_sms_evidence re WHERE re.review_id=r.id AND
        re.event_id=ev.id))) THEN
            RAISE EXCEPTION 'Consumed bank evidence must be production and linked to its review';
        END IF;
        IF pay.sms_event_id IS NOT NULL AND
           NOT EXISTS (SELECT 1 FROM sms_evidence_consumptions WHERE event_id=pay.sms_event_id
        AND payment_id=pid) THEN
            RAISE EXCEPTION 'Accepted SMS must be financially claimed';
        END IF;
        IF pay.sms_event_id IS NOT NULL AND
           (NOT EXISTS (SELECT 1 FROM sms_events WHERE id=pay.sms_event_id AND NOT is_test AND
        event_type='sms:received') OR
            NOT EXISTS (SELECT 1 FROM review_sms_evidence WHERE review_id=r.id AND
        event_id=pay.sms_event_id)) THEN
            RAISE EXCEPTION 'Production linked bank evidence required';
        END IF;
        IF pay.provenance='AUTO' AND (pay.sms_event_id IS NULL OR
           NOT EXISTS (SELECT 1 FROM sms_processing WHERE event_id=pay.sms_event_id AND
        category='CREDIT'
                        AND amount_rial=pay.amount_rial AND destination_id=pay.destination_id) OR
           NOT EXISTS (SELECT 1 FROM payment_receipts WHERE attempt_id=a.id AND
        submission_type='normal' AND created_at<a.deadline)) THEN
            RAISE EXCEPTION 'Automatic acceptance requires corroborated credit and timely
        receipt';
        END IF;
        IF NOT EXISTS (SELECT 1 FROM journal_lines l JOIN ledger_accounts ac ON ac.id=l.account_id
             WHERE l.entry_id=pay.journal_entry_id AND l.side='debit' AND
        l.amount_rials=pay.amount_rial
             AND ac.code='bank.'||replace(pay.destination_id::text,'-','') AND
        ac.classification='asset') THEN
            RAISE EXCEPTION 'Accepted bank cash must be posted';
        END IF;
        IF pay.purpose='ORDER' THEN
            SELECT * INTO alloc FROM payment_allocations WHERE payment_id=pid;
            IF alloc.payment_id IS NULL OR alloc.attempt_id!=a.id OR alloc.order_id!=a.order_id OR
               alloc.bank_base_rial!=a.base_remainder_rial OR alloc.uplift_rial!=a.uplift_rial OR
               pay.amount_rial!=a.expected_amount_rial OR a.status!='accepted' THEN
                RAISE EXCEPTION 'Accepted allocation must match frozen exact quote';
            END IF;
            oid:=a.order_id;
        ELSE
            IF EXISTS (SELECT 1 FROM payment_allocations WHERE payment_id=pid) OR
               (SELECT count(*) FROM journal_lines WHERE entry_id=pay.journal_entry_id)!=2 OR
               NOT EXISTS (SELECT 1 FROM journal_lines l JOIN wallet_accounts w ON
        w.account_id=l.account_id
                   WHERE l.entry_id=pay.journal_entry_id AND w.user_id=pay.user_id AND
        w.source='cash'
                         AND l.side='credit' AND l.amount_rials=pay.amount_rial) THEN
                RAISE EXCEPTION 'Bank-to-wallet must credit only cash, without allocation';
            END IF;
        END IF;
    END IF;
    IF oid IS NOT NULL THEN
        SELECT * INTO ord FROM service_orders WHERE id=oid;
        SELECT * INTO st FROM order_settlements WHERE order_id=oid;
        SELECT * INTO funding FROM order_funding WHERE order_id=oid;
        IF (ord.status='paid') IS DISTINCT FROM (st.order_id IS NOT NULL) THEN
            RAISE EXCEPTION 'Paid order requires one settlement';
        END IF;
        IF EXISTS (SELECT 1 FROM payment_attempts pa WHERE pa.order_id=oid AND
        pa.status='accepted'
                   AND NOT EXISTS (SELECT 1 FROM payment_allocations al WHERE
        al.attempt_id=pa.id)) THEN
            RAISE EXCEPTION 'Accepted attempt requires allocation';
        END IF;
        IF st.order_id IS NOT NULL THEN
            IF NOT EXISTS (SELECT 1 FROM journal_entries WHERE id=st.journal_entry_id AND
        status='posted') OR
               NOT EXISTS (SELECT 1 FROM outbox_events WHERE
        event_type='order.fulfillment_requested'
                            AND aggregate_id=oid AND
        deduplication_key='order.fulfill.'||oid::text) OR
               (funding.bank_base_remainder_rial=0) IS DISTINCT FROM (st.payment_id IS NULL) OR
               (st.payment_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM payment_allocations al
                   JOIN accepted_payments ap ON ap.id=al.payment_id WHERE al.order_id=oid
                   AND ap.id=st.payment_id AND ap.journal_entry_id=st.journal_entry_id)) THEN
                RAISE EXCEPTION 'Settlement requires coherent journal, bank allocation and
        fulfillment intent';
            END IF;
            FOR hold IN SELECT * FROM wallet_holds WHERE order_id=oid LOOP
                IF hold.status!='consumed' OR hold.consumed_entry_id!=st.journal_entry_id OR
                   NOT EXISTS (SELECT 1 FROM journal_lines l JOIN wallet_accounts w ON
        w.account_id=l.account_id
                      WHERE l.entry_id=st.journal_entry_id AND w.user_id=hold.user_id AND
        w.source=hold.source
                        AND l.side='debit' AND l.amount_rials=hold.amount_rial) THEN
                    RAISE EXCEPTION 'Hold consumption must debit its frozen source exactly once';
                END IF;
            END LOOP;
            IF NOT EXISTS (SELECT 1 FROM journal_lines l JOIN ledger_accounts ac ON
        ac.id=l.account_id
                 WHERE l.entry_id=st.journal_entry_id AND l.side='credit' AND
        l.amount_rials=ord.service_amount_rial
                   AND ac.code='orders.awaiting_fulfillment' AND ac.classification='liability')
        THEN
                RAISE EXCEPTION 'Service base must remain separate from uplift';
            END IF;
            SELECT * INTO alloc FROM payment_allocations WHERE order_id=oid;
            IF alloc.uplift_rial>0 AND NOT EXISTS (SELECT 1 FROM journal_lines l JOIN
        ledger_accounts ac ON ac.id=l.account_id
                 WHERE l.entry_id=st.journal_entry_id AND l.side='credit' AND
        l.amount_rials=alloc.uplift_rial
                   AND ac.code='payments.matching_uplift' AND ac.classification='liability') THEN
                RAISE EXCEPTION 'Uplift must be recorded separately';
            END IF;
            expected_lines:=1+(SELECT count(*) FROM wallet_holds WHERE order_id=oid)
                +CASE WHEN st.payment_id IS NULL THEN 0 ELSE 1 END
                +CASE WHEN alloc.uplift_rial>0 THEN 1 ELSE 0 END;
            IF (SELECT count(*) FROM journal_lines WHERE
        entry_id=st.journal_entry_id)!=expected_lines THEN
                RAISE EXCEPTION 'Unexpected settlement postings';
            END IF;
        END IF;
    END IF;
    RETURN NULL;
END $$;
"""

GUARDS = """CREATE FUNCTION guard_discount_snapshot() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE ord service_orders; p discount_policies; expected bigint;
BEGIN
 SELECT * INTO ord FROM service_orders WHERE id=NEW.order_id FOR UPDATE;
 SELECT * INTO p FROM discount_policies WHERE id=NEW.policy_id;
 IF ord.status!='pending' THEN RAISE EXCEPTION 'Only pending orders accept discount snapshots';
END IF;
 expected := least(ord.selling_price_rial, CASE WHEN p.settings->>'kind'='fixed'
  THEN (p.settings->>'value')::bigint ELSE floor(ord.selling_price_rial::numeric *
(p.settings->>'value')::numeric/10000)::bigint END);
 IF NEW.amount_rial!=expected OR NEW.eligibility_basis->>'purchaser_user_id' !=
ord.purchaser_user_id::text
 THEN RAISE EXCEPTION 'Invalid discount snapshot'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER discount_snapshot_guard BEFORE INSERT ON discount_snapshots
FOR EACH ROW EXECUTE FUNCTION guard_discount_snapshot();

CREATE FUNCTION guard_discount_redemption() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE ord service_orders; snap discount_snapshots; p discount_policies; s jsonb; enabled
boolean;
BEGIN
 SELECT * INTO ord FROM service_orders WHERE id=NEW.order_id;
 SELECT * INTO snap FROM discount_snapshots WHERE id=NEW.snapshot_id;
 SELECT * INTO p FROM discount_policies WHERE id=snap.policy_id;
 UPDATE discount_codes SET revision=revision+1 WHERE id=p.code_id RETURNING discount_codes.enabled
INTO enabled;
 s:=p.settings;
 IF NOT enabled OR ord.status!='paid' OR snap.order_id!=ord.id OR
    NEW.user_id!=ord.purchaser_user_id OR NEW.code_id!=p.code_id OR
    ord.discount_snapshot_id!=snap.id OR (s->>'starts_at')::timestamptz>clock_timestamp() OR
    (s->>'ends_at')::timestamptz<=clock_timestamp() OR
    (s->>'order_kind' NOT IN ('both',ord.kind)) OR
    (jsonb_array_length(s->'product_ids')>0 AND NOT (s->'product_ids' ? ord.product_id::text)) OR
    ((s->>'new_user_only')::boolean AND EXISTS(SELECT 1 FROM service_orders o WHERE
      o.purchaser_user_id=NEW.user_id AND o.status='paid' AND o.service_amount_rial>0 AND
o.id!=ord.id)) OR
    ((s->>'max_total_uses')::bigint <= (SELECT count(*) FROM discount_redemptions WHERE
code_id=p.code_id)) OR
    ((s->>'max_uses_per_user')::bigint <= (SELECT count(*) FROM discount_redemptions WHERE
code_id=p.code_id AND user_id=NEW.user_id))
 THEN RAISE EXCEPTION 'Discount eligibility or usage limit violated'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER discount_redemption_guard BEFORE INSERT ON discount_redemptions
FOR EACH ROW EXECUTE FUNCTION guard_discount_redemption();

CREATE FUNCTION check_discount_order() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE ord service_orders;
BEGIN
 SELECT * INTO ord FROM service_orders WHERE id=NEW.id;
 IF ord.discount_snapshot_id IS NULL THEN
  IF ord.discount_amount_rial!=0 THEN RAISE EXCEPTION 'Discount snapshot required'; END IF;
 ELSE
  IF NOT EXISTS(SELECT 1 FROM discount_snapshots WHERE id=ord.discount_snapshot_id AND
order_id=ord.id AND amount_rial=ord.discount_amount_rial)
    OR ((ord.status='paid') IS DISTINCT FROM EXISTS(SELECT 1 FROM discount_redemptions WHERE
order_id=ord.id AND snapshot_id=ord.discount_snapshot_id))
  THEN RAISE EXCEPTION 'Discount snapshot/redemption inconsistent'; END IF;
 END IF;
 RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER coherent_discount_order AFTER INSERT OR UPDATE ON service_orders
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_discount_order();

CREATE FUNCTION guard_referral_assignment() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 PERFORM pg_advisory_xact_lock(830009);
 IF current_setting('transaction_isolation')!='read committed' THEN RAISE EXCEPTION 'Referral
assignment requires READ COMMITTED'; END IF;
 IF EXISTS(WITH RECURSIVE ancestors(id) AS (
    SELECT NEW.referrer_id UNION SELECT r.referrer_id FROM referral_relationships r JOIN ancestors
a ON r.user_id=a.id
 ) SELECT 1 FROM ancestors WHERE id=NEW.user_id)
 OR EXISTS(SELECT 1 FROM service_orders WHERE purchaser_user_id=NEW.user_id AND status='paid' AND
service_amount_rial>0)
 THEN RAISE EXCEPTION 'Invalid referral attribution'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER referral_assignment_guard BEFORE INSERT ON referral_relationships
FOR EACH ROW EXECUTE FUNCTION guard_referral_assignment();

CREATE FUNCTION check_referral_commission() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE oid uuid; c referral_commissions; p referral_policies; f order_funding; ref uuid;
BEGIN
 oid:=NEW.order_id;
 SELECT * INTO c FROM referral_commissions WHERE order_id=oid;
 SELECT * INTO f FROM order_funding WHERE order_id=oid;
 SELECT r.referrer_id INTO ref FROM referral_relationships r JOIN service_orders o ON
o.purchaser_user_id=r.user_id WHERE o.id=oid;
 IF c.order_id IS NULL THEN
  IF ref IS NOT NULL AND EXISTS(SELECT 1 FROM referral_policies) THEN RAISE EXCEPTION 'Commission
snapshot required at settlement'; END IF;
  RETURN NULL;
 END IF;
 SELECT * INTO p FROM referral_policies WHERE id=c.policy_id;
 IF c.referrer_id IS DISTINCT FROM ref OR
c.base_rial!=f.bank_base_remainder_rial+f.cash_real_money_rial
 OR c.amount_rial!=floor(c.base_rial::numeric*p.rate_bps/10000)::bigint
 OR ((c.amount_rial=0) IS DISTINCT FROM (c.journal_entry_id IS NULL)) THEN
  RAISE EXCEPTION 'Invalid direct commission snapshot';
 END IF;
 IF c.amount_rial>0 AND (NOT EXISTS(SELECT 1 FROM journal_entries WHERE id=c.journal_entry_id AND
status='posted')
 OR (SELECT count(*) FROM journal_lines WHERE entry_id=c.journal_entry_id)!=2
 OR NOT EXISTS(SELECT 1 FROM journal_lines l JOIN wallet_accounts w ON w.account_id=l.account_id
WHERE l.entry_id=c.journal_entry_id AND w.user_id=ref AND w.source='cash' AND l.side='credit' AND
l.amount_rials=c.amount_rial)
 OR NOT EXISTS(SELECT 1 FROM journal_lines l JOIN ledger_accounts a ON a.id=l.account_id WHERE
l.entry_id=c.journal_entry_id AND a.code='referrals.commission' AND a.classification='expense' AND
l.side='debit' AND l.amount_rials=c.amount_rial)
 OR NOT EXISTS(SELECT 1 FROM outbox_events WHERE event_type='referral.earned' AND aggregate_id=ref
AND deduplication_key='referral.earned.'||oid::text
 AND payload=jsonb_build_object('rate_bps',p.rate_bps,'amount_rial',c.amount_rial,
 'template','referral_earned')))
 THEN RAISE EXCEPTION 'Commission requires posted cash and private notification'; END IF;
 RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER coherent_commission AFTER INSERT ON referral_commissions
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_referral_commission();
CREATE CONSTRAINT TRIGGER settlement_commission AFTER INSERT ON order_settlements
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_referral_commission();

CREATE FUNCTION promo_remaining(gid uuid, include_active boolean) RETURNS numeric LANGUAGE sql AS
$$
 SELECT g.amount_rial - coalesce((SELECT sum(a.amount_rial) FROM promotional_allocations a JOIN
wallet_holds h ON h.id=a.hold_id WHERE a.grant_id=g.id AND (h.status='consumed' OR (include_active
AND h.status='active'))),0)
 - coalesce((SELECT sum(amount_rial) FROM promotional_adjustments WHERE grant_id=g.id),0)
 FROM promotional_grants g WHERE g.id=gid
$$;
CREATE FUNCTION guard_promo_allocation() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE g promotional_grants; h wallet_holds;
BEGIN
 SELECT * INTO g FROM promotional_grants WHERE id=NEW.grant_id;
 UPDATE wallet_accounts SET revision=revision+1 WHERE user_id=g.user_id AND source='promotional';
 IF promo_remaining(g.id,true)<NEW.amount_rial THEN RAISE EXCEPTION 'Promotional grant exhausted';
END IF;
 IF TG_TABLE_NAME='promotional_allocations' THEN
  SELECT * INTO h FROM wallet_holds WHERE id=NEW.hold_id;
  IF h.source!='promotional' OR h.user_id!=g.user_id OR h.status!='active' OR
g.expires_at<=clock_timestamp()
  THEN RAISE EXCEPTION 'Invalid promotional reservation'; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER promo_allocation_guard BEFORE INSERT ON promotional_allocations
FOR EACH ROW EXECUTE FUNCTION guard_promo_allocation();
CREATE TRIGGER promo_adjustment_guard BEFORE INSERT ON promotional_adjustments
FOR EACH ROW EXECUTE FUNCTION guard_promo_allocation();

CREATE FUNCTION register_promo_credit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.status='posted' AND OLD.status='draft' THEN
  INSERT INTO promotional_grants(id,user_id,amount_rial,source,reason,journal_entry_id)
  SELECT gen_random_uuid(), w.user_id, sum(l.amount_rials), 'ledger', 'Retained ledger credit
provenance', NEW.id
  FROM journal_lines l JOIN wallet_accounts w ON w.account_id=l.account_id
  WHERE l.entry_id=NEW.id AND l.side='credit' AND w.source='promotional'
    AND NOT EXISTS(SELECT 1 FROM promotional_grants g WHERE g.user_id=w.user_id AND
g.journal_entry_id=NEW.id)
  GROUP BY w.user_id;
 END IF;
 RETURN NULL;
END $$;
CREATE TRIGGER register_promo_credit AFTER UPDATE ON journal_entries
FOR EACH ROW EXECUTE FUNCTION register_promo_credit();

CREATE FUNCTION check_promo_conservation() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE uid uuid; wid uuid; remaining numeric; posted numeric; h wallet_holds; g
promotional_grants;
BEGIN
 IF TG_TABLE_NAME='journal_entries' THEN
  FOR uid IN SELECT w.user_id FROM journal_lines l JOIN wallet_accounts w ON
w.account_id=l.account_id WHERE l.entry_id=NEW.id AND w.source='promotional' LOOP
   SELECT account_id INTO wid FROM wallet_accounts WHERE user_id=uid AND source='promotional';
   SELECT coalesce(sum(promo_remaining(id,false)),0) INTO remaining FROM promotional_grants WHERE
user_id=uid;
   posted:=wallet_available_rial(wid)+coalesce((SELECT sum(amount_rial) FROM wallet_holds WHERE
user_id=uid AND source='promotional' AND status='active'),0);
   IF remaining!=posted THEN RAISE EXCEPTION 'Promotional journal requires matching grant
provenance'; END IF;
  END LOOP;
 ELSIF TG_TABLE_NAME IN ('wallet_holds','promotional_allocations') THEN
  IF TG_TABLE_NAME='wallet_holds' THEN
   SELECT * INTO h FROM wallet_holds WHERE id=NEW.id;
  ELSE SELECT * INTO h FROM wallet_holds WHERE id=NEW.hold_id; END IF;
  IF h.source='promotional' AND h.amount_rial!=coalesce((SELECT sum(amount_rial) FROM
promotional_allocations WHERE hold_id=h.id),0) THEN RAISE EXCEPTION 'Promotional hold requires
exact bucket allocation'; END IF;
 ELSIF TG_TABLE_NAME='promotional_grants' THEN
  SELECT * INTO g FROM promotional_grants WHERE id=NEW.id;
  IF g.source='legacy' OR NOT EXISTS(SELECT 1 FROM journal_entries e JOIN journal_lines l ON
l.entry_id=e.id JOIN wallet_accounts w ON w.account_id=l.account_id
   WHERE e.id=g.journal_entry_id AND e.status='posted' AND w.user_id=g.user_id AND
w.source='promotional' AND l.side='credit' AND l.amount_rials=g.amount_rial)
  THEN RAISE EXCEPTION 'Grant must preserve posted promotional credit'; END IF;
  SELECT account_id INTO wid FROM wallet_accounts WHERE user_id=g.user_id AND source='promotional';
  SELECT coalesce(sum(promo_remaining(id,false)),0) INTO remaining
  FROM promotional_grants WHERE user_id=g.user_id;
  posted:=wallet_available_rial(wid)+coalesce((SELECT sum(amount_rial) FROM wallet_holds
  WHERE user_id=g.user_id AND source='promotional' AND status='active'),0);
  IF remaining!=posted THEN RAISE EXCEPTION 'Grant total must match posted wallet'; END IF;
 ELSIF TG_TABLE_NAME='promotional_adjustments' THEN
  IF NOT EXISTS(SELECT 1 FROM journal_entries e JOIN journal_lines l ON l.entry_id=e.id JOIN
wallet_accounts w ON w.account_id=l.account_id JOIN promotional_grants pg ON pg.user_id=w.user_id
   WHERE pg.id=NEW.grant_id AND w.source='promotional' AND e.id=NEW.journal_entry_id AND
e.status='posted' AND l.side='debit'
    AND l.amount_rials=(SELECT sum(amount_rial) FROM promotional_adjustments WHERE
journal_entry_id=e.id))
  THEN RAISE EXCEPTION 'Adjustment must link posted promotional debit'; END IF;
 END IF;
 RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER promo_journal_conservation AFTER UPDATE ON journal_entries
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_promo_conservation();
CREATE CONSTRAINT TRIGGER promo_hold_conservation AFTER INSERT OR UPDATE ON wallet_holds
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_promo_conservation();
CREATE CONSTRAINT TRIGGER promo_allocation_conservation AFTER INSERT ON promotional_allocations
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_promo_conservation();
CREATE CONSTRAINT TRIGGER promo_grant_conservation AFTER INSERT ON promotional_grants
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_promo_conservation();
CREATE CONSTRAINT TRIGGER promo_adjustment_conservation AFTER INSERT ON promotional_adjustments
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_promo_conservation();

CREATE FUNCTION guard_funding_cash_provenance() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE uid uuid; wid uuid; proven numeric; debits numeric; held numeric;
BEGIN
 SELECT purchaser_user_id INTO uid FROM service_orders WHERE id=NEW.order_id;
 SELECT account_id INTO wid FROM wallet_accounts WHERE user_id=uid AND source='cash';
 UPDATE wallet_accounts SET revision=revision+1 WHERE account_id=wid;
 SELECT coalesce(sum(amount_rial),0) INTO proven FROM accepted_payments
 WHERE user_id=uid AND purpose='CASH_WALLET';
 SELECT coalesce(sum(l.amount_rials),0) INTO debits FROM journal_lines l
 JOIN journal_entries e ON e.id=l.entry_id
 WHERE l.account_id=wid AND l.side='debit' AND e.status='posted';
 SELECT coalesce(sum(amount_rial),0) INTO held FROM wallet_holds
 WHERE user_id=uid AND source='cash' AND status='active' AND order_id!=NEW.order_id;
 IF NEW.cash_real_money_rial>greatest(0,proven-debits-held) THEN
  RAISE EXCEPTION 'Cash provenance cannot exceed verified available bank money'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER funding_cash_provenance BEFORE INSERT ON order_funding
FOR EACH ROW EXECUTE FUNCTION guard_funding_cash_provenance();
"""
