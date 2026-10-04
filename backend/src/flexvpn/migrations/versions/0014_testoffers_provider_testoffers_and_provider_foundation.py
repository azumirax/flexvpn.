"""TestOffers and provider foundation"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0014_testoffers_provider"
down_revision = "0013_renew_inventory_alerts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "test_offers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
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
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "provisioning_profiles",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("label", sa.String(length=200), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("provider_connection_id", sa.Uuid(), nullable=False),
        sa.Column("provider_group_id", sa.Uuid(), nullable=True),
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
        sa.CheckConstraint("length(trim(label)) > 0", name="ck_profile_label"),
        sa.ForeignKeyConstraint(
            ["provider_connection_id"],
            ["provider_connections.id"],
        ),
        sa.ForeignKeyConstraint(
            ["provider_group_id", "provider_connection_id"],
            ["provider_groups.id", "provider_groups.provider_connection_id"],
            name="fk_profile_group_connection",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "test_offer_resets",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("offer_id", sa.Uuid(), nullable=True),
        sa.Column("actor_admin_id", sa.Uuid(), nullable=False),
        sa.Column("reason", sa.String(length=1000), nullable=False),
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
            ["offer_id"],
            ["test_offers.id"],
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_test_reset_user", "test_offer_resets", ["user_id", "offer_id"], unique=False
    )
    op.create_table(
        "test_offer_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("offer_id", sa.Uuid(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("display_name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.String(length=1000), nullable=False),
        sa.Column("emoji_key", sa.String(length=64), nullable=True),
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("traffic_bytes", sa.BigInteger(), nullable=False),
        sa.Column("duration_seconds", sa.Integer(), nullable=False),
        sa.Column("policy", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("actor_admin_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint("length(trim(display_name)) > 0", name="ck_test_name"),
        sa.CheckConstraint(
            "traffic_bytes > 0 AND duration_seconds > 0 AND version_number > 0",
            name="ck_test_terms",
        ),
        sa.ForeignKeyConstraint(
            ["actor_admin_id"],
            ["admins.id"],
        ),
        sa.ForeignKeyConstraint(
            ["offer_id"],
            ["test_offers.id"],
        ),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["provisioning_profiles.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "offer_id", name="uq_test_version_offer"),
        sa.UniqueConstraint("offer_id", "version_number", name="uq_test_offer_version"),
    )
    op.create_table(
        "test_grants",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("offer_id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("provider_connection_id", sa.Uuid(), nullable=False),
        sa.Column("provider_group_id", sa.Uuid(), nullable=True),
        sa.Column("traffic_bytes", sa.BigInteger(), nullable=False),
        sa.Column("duration_seconds", sa.Integer(), nullable=False),
        sa.Column("policy", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("reset_generation", sa.BigInteger(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "reset_generation >= 0 AND traffic_bytes > 0 AND duration_seconds > 0",
            name="ck_test_grant_terms",
        ),
        sa.ForeignKeyConstraint(
            ["offer_id"],
            ["test_offers.id"],
        ),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["provisioning_profiles.id"],
        ),
        sa.ForeignKeyConstraint(
            ["provider_connection_id"],
            ["provider_connections.id"],
        ),
        sa.ForeignKeyConstraint(
            ["provider_group_id", "provider_connection_id"],
            ["provider_groups.id", "provider_groups.provider_connection_id"],
            name="fk_test_grant_group",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.ForeignKeyConstraint(
            ["version_id", "offer_id"],
            ["test_offer_versions.id", "test_offer_versions.offer_id"],
            name="fk_test_grant_version",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source_id"),
        sa.UniqueConstraint(
            "user_id", "offer_id", "reset_generation", name="uq_test_grant_allowance"
        ),
    )
    op.create_table(
        "test_grant_operations",
        sa.Column("grant_id", sa.Uuid(), nullable=False),
        sa.Column("operation_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["grant_id"],
            ["test_grants.id"],
        ),
        sa.ForeignKeyConstraint(
            ["operation_id"],
            ["provider_operations.id"],
        ),
        sa.PrimaryKeyConstraint("grant_id"),
        sa.UniqueConstraint("operation_id"),
    )

    _audit(True)
    for table in (
        "test_offer_versions",
        "test_offer_resets",
        "test_grants",
        "test_grant_operations",
    ):
        op.execute(
            f"CREATE TRIGGER retain_e1_history BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation()"
        )
    op.execute(GUARDS)


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT 1 FROM test_offers) OR
        EXISTS(SELECT 1 FROM provisioning_profiles) OR EXISTS(SELECT 1 FROM test_offer_resets)
        THEN RAISE EXCEPTION 'E.1 history prevents downgrade'; END IF; END $$""")
    _audit(False)
    op.drop_table("test_grant_operations")
    op.drop_table("test_grants")
    op.drop_table("test_offer_versions")
    op.drop_index("ix_test_reset_user", table_name="test_offer_resets")
    op.drop_table("test_offer_resets")
    op.drop_table("provisioning_profiles")
    op.drop_table("test_offers")

    for name in ("guard_e1_identity", "guard_e1_grant", "lock_e1_reset", "guard_e1_operation"):
        op.execute(f"DROP FUNCTION {name}()")


AUDIT = {
    "ck_admin_audit_target": (
        "target_type IN ('user', 'admin', 'role', 'admin_session', 'category', 'product', "
        "'product_version', 'provider', 'provider_group', 'provider_mapping', 'trial_policy', "
        "'trial_grant', 'subscription', 'order', 'bank', 'destination', 'payment_policy', "
        "'attempt', 'receipt', 'late_claim', 'sms_device', 'sms_policy', 'sms_sender', "
        "'sms_mapping', 'bank_parser', 'payment_review', 'discount_policy', "
        "'referral_policy', 'customer_control', 'customer_config', 'broadcast', 'refund', "
        "'refund_policy', 'profile', 'test_offer', 'test_reset') "
    ),
    "ck_admin_audit_action": (
        "action IN ('owner.initialized', 'admin.created', 'admin.updated', "
        "'admin.roles_changed', 'role.created', 'role.permissions_changed', 'user.updated', "
        "'session.created', 'session.logged_out', 'session.revoked', 'category.created', "
        "'category.updated', 'product.created', 'product.updated', 'version.published', "
        "'version.selected', 'provider.created', 'provider.updated', 'group.created', "
        "'group.updated', 'mapping.created', 'mapping.updated', 'trial_policy.created', "
        "'trial_policy.updated', 'trial.issued', 'subscription.disable_requested', "
        "'order.created', 'order.funded', 'order.cancelled', 'order.invalidated', "
        "'bank.saved', 'destination.saved', 'payment_policy.published', 'attempt.created', "
        "'attempt.expired', 'attempt.cancelled', 'receipt.submitted', 'late_claim.created', "
        "'sms.configured', 'parser.configured', 'review.decided', 'parser.suspended', "
        "'promotion.configured', 'customer.controlled', 'customer.configured', "
        "'broadcast.created', 'order.discounted', 'refund.configured', 'refund.reviewed', "
        "'refund.paid', 'refund.card_read', 'refund.created', 'gift.confirmed', "
        "'inventory.configured', 'renewal.configured', 'profile.saved', 'test_offer.saved', "
        "'test_offer.reset') "
    ),
}
OLD_AUDIT = {
    "ck_admin_audit_target": (
        "target_type IN ('user', 'admin', 'role', 'admin_session', 'category', 'product', "
        "'product_version', 'provider', 'provider_group', 'provider_mapping', 'trial_policy', "
        "'trial_grant', 'subscription', 'order', 'bank', 'destination', 'payment_policy', "
        "'attempt', 'receipt', 'late_claim', 'sms_device', 'sms_policy', 'sms_sender', "
        "'sms_mapping', 'bank_parser', 'payment_review', 'discount_policy', "
        "'referral_policy', 'customer_control', 'customer_config', 'broadcast', 'refund', "
        "'refund_policy') "
    ),
    "ck_admin_audit_action": (
        "action IN ('owner.initialized', 'admin.created', 'admin.updated', "
        "'admin.roles_changed', 'role.created', 'role.permissions_changed', 'user.updated', "
        "'session.created', 'session.logged_out', 'session.revoked', 'category.created', "
        "'category.updated', 'product.created', 'product.updated', 'version.published', "
        "'version.selected', 'provider.created', 'provider.updated', 'group.created', "
        "'group.updated', 'mapping.created', 'mapping.updated', 'trial_policy.created', "
        "'trial_policy.updated', 'trial.issued', 'subscription.disable_requested', "
        "'order.created', 'order.funded', 'order.cancelled', 'order.invalidated', "
        "'bank.saved', 'destination.saved', 'payment_policy.published', 'attempt.created', "
        "'attempt.expired', 'attempt.cancelled', 'receipt.submitted', 'late_claim.created', "
        "'sms.configured', 'parser.configured', 'review.decided', 'parser.suspended', "
        "'promotion.configured', 'customer.controlled', 'customer.configured', "
        "'broadcast.created', 'order.discounted', 'refund.configured', 'refund.reviewed', "
        "'refund.paid', 'refund.card_read', 'refund.created', 'gift.confirmed', "
        "'inventory.configured', 'renewal.configured') "
    ),
}


def _audit(upgrading: bool) -> None:
    for name, expression in (AUDIT if upgrading else OLD_AUDIT).items():
        op.drop_constraint(name, "admin_audit_logs", type_="check")
        retained = "" if upgrading else " NOT VALID"
        op.execute(
            f"ALTER TABLE admin_audit_logs ADD CONSTRAINT {name} CHECK ({expression}){retained}"
        )


GUARDS = """
CREATE FUNCTION guard_e1_identity() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' THEN RAISE EXCEPTION 'E.1 history is retained'; END IF;
    IF NEW.id<>OLD.id OR NEW.created_at<>OLD.created_at THEN
        RAISE EXCEPTION 'E.1 identity is immutable';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER guard_e1_profile BEFORE UPDATE OR DELETE ON provisioning_profiles
FOR EACH ROW EXECUTE FUNCTION guard_e1_identity();
CREATE TRIGGER guard_e1_offer BEFORE UPDATE OR DELETE ON test_offers
FOR EACH ROW EXECUTE FUNCTION guard_e1_identity();
CREATE FUNCTION guard_e1_grant() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE generation bigint;
BEGIN
    PERFORM pg_advisory_xact_lock(830009);
    SELECT count(*) INTO generation FROM test_offer_resets
        WHERE user_id=NEW.user_id AND (offer_id=NEW.offer_id OR offer_id IS NULL);
    IF NEW.reset_generation<>generation THEN RAISE EXCEPTION 'Stale test allowance'; END IF;
    IF NOT EXISTS(SELECT 1 FROM test_offer_versions v
        JOIN test_offers o ON o.id=v.offer_id
        JOIN provisioning_profiles p ON p.id=v.profile_id
        JOIN provider_connections c ON c.id=p.provider_connection_id
        JOIN users u ON u.id=NEW.user_id
        JOIN telegram_identities i ON i.user_id=u.id
        WHERE v.id=NEW.version_id AND v.offer_id=NEW.offer_id AND v.profile_id=NEW.profile_id
          AND v.traffic_bytes=NEW.traffic_bytes AND v.duration_seconds=NEW.duration_seconds
          AND v.policy=NEW.policy AND p.provider_connection_id=NEW.provider_connection_id
          AND p.provider_group_id IS NOT DISTINCT FROM NEW.provider_group_id
          AND o.enabled AND p.enabled AND c.enabled AND u.is_active
          AND NOT EXISTS(SELECT 1 FROM customer_blocks b WHERE b.user_id=u.id AND b.blocked)
          AND (p.provider_group_id IS NULL OR EXISTS(SELECT 1 FROM provider_groups g
              WHERE g.id=p.provider_group_id AND g.enabled)))
    THEN RAISE EXCEPTION 'Test grant must match eligible frozen terms and target'; END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER guard_e1_grant BEFORE INSERT ON test_grants
FOR EACH ROW EXECUTE FUNCTION guard_e1_grant();
CREATE FUNCTION lock_e1_reset() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(830009);
    IF length(trim(NEW.reason))=0 THEN RAISE EXCEPTION 'Reset reason required'; END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER lock_e1_reset BEFORE INSERT ON test_offer_resets
FOR EACH ROW EXECUTE FUNCTION lock_e1_reset();
CREATE FUNCTION guard_e1_operation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM test_grants g JOIN provider_operations o ON o.id=NEW.operation_id
        JOIN subscriptions s ON s.id=o.subscription_id
        WHERE g.id=NEW.grant_id AND o.operation_type='provision'
          AND s.user_id=g.user_id AND s.kind='trial'
          AND s.provider_connection_id=g.provider_connection_id
          AND s.provider_group_id IS NOT DISTINCT FROM g.provider_group_id)
    THEN RAISE EXCEPTION 'Test operation must match grant'; END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER guard_e1_operation BEFORE INSERT ON test_grant_operations
FOR EACH ROW EXECUTE FUNCTION guard_e1_operation();
"""
