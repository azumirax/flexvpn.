"""subscriptions provider"""

import sqlalchemy as sa
from alembic import op

revision = "0005_subscriptions_provider"
down_revision = "0004_catalog_pricing"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "provider_connections",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("provider_type", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("endpoint", sa.String(length=2048), nullable=False),
        sa.Column("secret_ref", sa.String(length=512), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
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
            "endpoint ~ '^https://[^/@?#]+(:[0-9]+)?(/[^?#]*)?$'", name="ck_provider_endpoint"
        ),
        sa.CheckConstraint("provider_type = 'pasarguard'", name="ck_provider_type"),
        sa.CheckConstraint(
            "secret_ref ~ '^secret://[A-Za-z0-9_/-]+$'", name="ck_provider_secret_ref"
        ),
        sa.CheckConstraint("length(trim(name)) > 0", name="ck_provider_name"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_active_pasarguard_master",
        "provider_connections",
        ["provider_type"],
        unique=True,
        postgresql_where=sa.text("enabled AND provider_type = 'pasarguard'"),
    )
    op.create_table(
        "trial_policies",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("traffic_bytes", sa.BigInteger(), nullable=False),
        sa.Column("duration_days", sa.Integer(), nullable=False),
        sa.Column("max_per_user", sa.Integer(), nullable=False),
        sa.Column("version_number", sa.Integer(), server_default="1", nullable=False),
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
        sa.CheckConstraint("length(trim(name)) > 0", name="ck_trial_policy_name"),
        sa.CheckConstraint(
            ("traffic_bytes > 0 AND duration_days > 0 AND max_per_user > 0 AND version_number > 0"),
            name="ck_trial_policy_allowance",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "provider_groups",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("provider_connection_id", sa.Uuid(), nullable=False),
        sa.Column("external_id", sa.String(length=200), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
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
        sa.CheckConstraint("length(trim(external_id)) > 0", name="ck_group_external"),
        sa.CheckConstraint("length(trim(name)) > 0", name="ck_group_name"),
        sa.ForeignKeyConstraint(
            ["provider_connection_id"],
            ["provider_connections.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "provider_connection_id", name="uq_provider_group_connection"),
        sa.UniqueConstraint(
            "provider_connection_id", "external_id", name="uq_provider_group_external"
        ),
    )
    op.create_table(
        "subscriptions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("provider_connection_id", sa.Uuid(), nullable=False),
        sa.Column("provider_group_id", sa.Uuid(), nullable=False),
        sa.Column("provider_account_id", sa.String(length=200), nullable=True),
        sa.Column("confirmed_term_id", sa.Uuid(), nullable=True),
        sa.Column("activation_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expiry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sync_status", sa.String(length=16), server_default="unknown", nullable=False),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_code", sa.String(length=64), nullable=True),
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
        sa.CheckConstraint("kind IN ('paid', 'trial')", name="ck_subscription_kind"),
        sa.CheckConstraint(
            "last_error_code IS NULL OR last_error_code ~ '^[a-z][a-z0-9_.-]{0,63}$'",
            name="ck_subscription_error_code",
        ),
        sa.CheckConstraint(
            ("state IN ('provisioning', 'on_hold', 'active', 'expired', 'disabled', 'error')"),
            name="ck_subscription_state",
        ),
        sa.CheckConstraint(
            (
                "state NOT IN ('active', 'expired') OR (activation_at IS NOT NULL AND "
                "expiry_at IS NOT NULL)"
            ),
            name="ck_subscription_active_time",
        ),
        sa.CheckConstraint(
            (
                "state NOT IN ('on_hold', 'active', 'expired') OR (provider_account_id "
                "IS NOT NULL AND confirmed_term_id IS NOT NULL)"
            ),
            name="ck_subscription_confirmed",
        ),
        sa.CheckConstraint(
            (
                "state NOT IN ('provisioning', 'on_hold') OR (activation_at IS NULL "
                "AND expiry_at IS NULL)"
            ),
            name="ck_subscription_hold_time",
        ),
        sa.CheckConstraint(
            "sync_status IN ('unknown', 'fresh', 'stale', 'error')", name="ck_subscription_sync"
        ),
        sa.CheckConstraint(
            "(activation_at IS NULL) = (expiry_at IS NULL)", name="ck_subscription_time_pair"
        ),
        sa.CheckConstraint("expiry_at > activation_at", name="ck_subscription_expiry"),
        sa.ForeignKeyConstraint(
            ["provider_connection_id"],
            ["provider_connections.id"],
        ),
        sa.ForeignKeyConstraint(
            ["provider_group_id", "provider_connection_id"],
            ["provider_groups.id", "provider_groups.provider_connection_id"],
            name="fk_subscription_group_connection",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "provider_connection_id", "provider_account_id", name="uq_subscription_provider_account"
        ),
    )
    op.create_index("ix_subscription_group", "subscriptions", ["provider_group_id"], unique=False)
    op.create_index(
        "ix_subscription_user_state", "subscriptions", ["user_id", "state"], unique=False
    )
    op.create_table(
        "product_provider_mappings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("product_version_id", sa.Uuid(), nullable=False),
        sa.Column("provider_group_id", sa.Uuid(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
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
        sa.ForeignKeyConstraint(
            ["product_version_id"],
            ["product_versions.id"],
        ),
        sa.ForeignKeyConstraint(
            ["provider_group_id"],
            ["provider_groups.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "product_version_id", name="uq_mapping_version"),
    )
    op.create_index(
        "ix_mapping_group", "product_provider_mappings", ["provider_group_id"], unique=False
    )
    op.create_index(
        "uq_enabled_version_mapping",
        "product_provider_mappings",
        ["product_version_id"],
        unique=True,
        postgresql_where=sa.text("enabled"),
    )
    op.create_table(
        "subscription_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("subscription_id", sa.Uuid(), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("evidence_ref", sa.String(length=200), nullable=False),
        sa.Column("effective_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            ("state IN ('provisioning', 'on_hold', 'active', 'expired', 'disabled', 'error')"),
            name="ck_subscription_event_state",
        ),
        sa.CheckConstraint("length(trim(evidence_ref)) > 0", name="ck_subscription_event_evidence"),
        sa.ForeignKeyConstraint(
            ["subscription_id"],
            ["subscriptions.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_subscription_event_time",
        "subscription_events",
        ["subscription_id", "created_at"],
        unique=False,
    )
    op.create_table(
        "trial_grants",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("policy_id", sa.Uuid(), nullable=False),
        sa.Column("policy_version", sa.Integer(), nullable=False),
        sa.Column("traffic_bytes", sa.BigInteger(), nullable=False),
        sa.Column("duration_days", sa.Integer(), nullable=False),
        sa.Column("max_per_user", sa.Integer(), nullable=False),
        sa.Column("issuance_number", sa.Integer(), nullable=False),
        sa.Column("source_ref", sa.Uuid(), nullable=False),
        sa.Column("subscription_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            (
                "traffic_bytes > 0 AND duration_days > 0 AND policy_version > 0 AND "
                "issuance_number > 0 AND issuance_number <= max_per_user"
            ),
            name="ck_trial_grant_allowance",
        ),
        sa.ForeignKeyConstraint(
            ["policy_id"],
            ["trial_policies.id"],
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source_ref"),
        sa.UniqueConstraint("subscription_id"),
        sa.UniqueConstraint("user_id", "issuance_number", name="uq_trial_user_issuance"),
    )
    op.create_table(
        "usage_snapshots",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("subscription_id", sa.Uuid(), nullable=False),
        sa.Column("remaining_bytes", sa.BigInteger(), nullable=False),
        sa.Column("used_bytes", sa.BigInteger(), nullable=True),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fresh_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "recorded_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("observation_ref", sa.String(length=200), nullable=False),
        sa.CheckConstraint(
            "fresh_until >= observed_at AND recorded_at >= observed_at", name="ck_usage_time"
        ),
        sa.CheckConstraint("length(trim(observation_ref)) > 0", name="ck_usage_ref"),
        sa.CheckConstraint(
            "remaining_bytes >= 0 AND (used_bytes IS NULL OR used_bytes >= 0)",
            name="ck_usage_bytes",
        ),
        sa.ForeignKeyConstraint(
            ["subscription_id"],
            ["subscriptions.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("subscription_id", "observation_ref", name="uq_usage_observation"),
    )
    op.create_index(
        "ix_usage_subscription_time",
        "usage_snapshots",
        ["subscription_id", "observed_at", "recorded_at"],
        unique=False,
    )
    op.create_table(
        "subscription_terms",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("subscription_id", sa.Uuid(), nullable=False),
        sa.Column("grant_kind", sa.String(length=16), nullable=False),
        sa.Column("source_ref", sa.Uuid(), nullable=False),
        sa.Column("product_version_id", sa.Uuid(), nullable=True),
        sa.Column("mapping_id", sa.Uuid(), nullable=True),
        sa.Column("usage_snapshot_id", sa.Uuid(), nullable=True),
        sa.Column("traffic_bytes", sa.BigInteger(), nullable=False),
        sa.Column("duration_days", sa.Integer(), nullable=False),
        sa.Column("carried_bytes", sa.BigInteger(), nullable=False),
        sa.Column("resulting_bytes", sa.BigInteger(), nullable=False),
        sa.Column("effective_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("intended_expiry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            (
                "(grant_kind = 'renewal' AND usage_snapshot_id IS NOT NULL AND "
                "intended_expiry_at IS NOT NULL AND "
                "intended_expiry_at = effective_at + duration_days * interval '24 "
                "hours') OR (grant_kind IN ('initial', 'trial') AND usage_snapshot_id "
                "IS NULL AND carried_bytes = 0 AND intended_expiry_at IS NULL)"
            ),
            name="ck_term_time",
        ),
        sa.CheckConstraint(
            (
                "(grant_kind = 'trial' AND product_version_id IS NULL AND mapping_id "
                "IS NULL) OR (grant_kind IN ('initial', 'renewal') AND "
                "product_version_id IS NOT NULL AND mapping_id IS NOT NULL)"
            ),
            name="ck_term_source",
        ),
        sa.CheckConstraint("grant_kind IN ('initial', 'renewal', 'trial')", name="ck_term_kind"),
        sa.CheckConstraint(
            "resulting_bytes = carried_bytes + traffic_bytes AND resulting_bytes > 0",
            name="ck_term_calculation",
        ),
        sa.CheckConstraint(
            "traffic_bytes > 0 AND duration_days > 0 AND carried_bytes >= 0", name="ck_term_grant"
        ),
        sa.ForeignKeyConstraint(
            ["mapping_id", "product_version_id"],
            ["product_provider_mappings.id", "product_provider_mappings.product_version_id"],
            name="fk_term_mapping_version",
        ),
        sa.ForeignKeyConstraint(
            ["product_version_id"],
            ["product_versions.id"],
        ),
        sa.ForeignKeyConstraint(
            ["subscription_id"],
            ["subscriptions.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "subscription_id", name="uq_term_subscription"),
        sa.UniqueConstraint("source_ref", name="uq_term_source"),
    )
    op.create_index(
        "ix_term_subscription_time",
        "subscription_terms",
        ["subscription_id", "effective_at", "created_at"],
        unique=False,
    )
    op.create_table(
        "provider_operations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("business_key", sa.Uuid(), nullable=False),
        sa.Column("subscription_id", sa.Uuid(), nullable=False),
        sa.Column("term_id", sa.Uuid(), nullable=True),
        sa.Column("operation_type", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="pending", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("evidence_ref", sa.String(length=200), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.CheckConstraint(
            (
                "(operation_type IN ('provision', 'renew') AND term_id IS NOT NULL) OR "
                "(operation_type = 'disable' AND term_id IS NULL)"
            ),
            name="ck_operation_term",
        ),
        sa.CheckConstraint(
            (
                "(status = 'pending' AND started_at IS NULL AND completed_at IS NULL) "
                "OR (status IN ('running', 'uncertain') AND started_at IS NOT NULL AND "
                "completed_at IS NULL) OR (status IN ('succeeded', 'failed') AND "
                "started_at IS NOT NULL AND completed_at IS NOT NULL)"
            ),
            name="ck_operation_times",
        ),
        sa.CheckConstraint(
            "error_code IS NULL OR error_code ~ '^[a-z][a-z0-9_.-]{0,63}$'",
            name="ck_operation_error_code",
        ),
        sa.CheckConstraint(
            "operation_type IN ('provision', 'renew', 'disable')", name="ck_operation_type"
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'succeeded', 'failed', 'uncertain')",
            name="ck_operation_status",
        ),
        sa.CheckConstraint(
            ("status NOT IN ('succeeded', 'failed', 'uncertain') OR evidence_ref IS NOT NULL"),
            name="ck_operation_evidence",
        ),
        sa.CheckConstraint(
            "started_at >= created_at AND completed_at >= started_at",
            name="ck_operation_time_order",
        ),
        sa.ForeignKeyConstraint(
            ["subscription_id"],
            ["subscriptions.id"],
        ),
        sa.ForeignKeyConstraint(
            ["term_id", "subscription_id"],
            ["subscription_terms.id", "subscription_terms.subscription_id"],
            name="fk_operation_term_subscription",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("business_key"),
    )
    op.create_index(
        "ix_operation_status_time", "provider_operations", ["status", "created_at"], unique=False
    )
    op.create_index(
        "uq_unresolved_subscription_operation",
        "provider_operations",
        ["subscription_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('pending', 'running', 'uncertain')"),
    )
    op.create_table(
        "provider_operation_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("operation_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("evidence_ref", sa.String(length=200), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'succeeded', 'failed', 'uncertain')",
            name="ck_operation_event_status",
        ),
        sa.ForeignKeyConstraint(
            ["operation_id"],
            ["provider_operations.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_operation_event_time",
        "provider_operation_events",
        ["operation_id", "created_at"],
        unique=False,
    )

    op.create_foreign_key(
        "fk_subscription_confirmed_term",
        "subscriptions",
        "subscription_terms",
        ["confirmed_term_id", "id"],
        ["id", "subscription_id"],
    )
    op.create_unique_constraint("uq_subscription_user", "subscriptions", ["id", "user_id"])
    op.create_unique_constraint(
        "uq_usage_subscription", "usage_snapshots", ["id", "subscription_id"]
    )
    op.create_foreign_key(
        "fk_term_usage_subscription",
        "subscription_terms",
        "usage_snapshots",
        ["usage_snapshot_id", "subscription_id"],
        ["id", "subscription_id"],
    )
    op.create_foreign_key(
        "fk_trial_subscription_user",
        "trial_grants",
        "subscriptions",
        ["subscription_id", "user_id"],
        ["id", "user_id"],
    )
    _install_guards()
    op.execute(
        "INSERT INTO permissions (key) VALUES ('subscriptions.read'), "
        "('subscriptions.manage'), ('trials.read'), ('trials.manage'), "
        "('providers.read'), ('providers.manage') ON CONFLICT (key) DO NOTHING"
    )
    _audit_checks(NEW_ACTIONS, NEW_TARGETS)


def downgrade() -> None:
    # Maintenance destroys these tables; retained catalog, grants and audit are untouched.
    op.drop_constraint("fk_subscription_confirmed_term", "subscriptions", type_="foreignkey")
    op.drop_index("ix_operation_event_time", table_name="provider_operation_events")
    op.drop_table("provider_operation_events")
    op.drop_index(
        "uq_unresolved_subscription_operation",
        table_name="provider_operations",
        postgresql_where=sa.text("status IN ('pending', 'running', 'uncertain')"),
    )
    op.drop_index("ix_operation_status_time", table_name="provider_operations")
    op.drop_table("provider_operations")
    op.drop_index("ix_term_subscription_time", table_name="subscription_terms")
    op.drop_table("subscription_terms")
    op.drop_index("ix_usage_subscription_time", table_name="usage_snapshots")
    op.drop_table("usage_snapshots")
    op.drop_table("trial_grants")
    op.drop_index("ix_subscription_event_time", table_name="subscription_events")
    op.drop_table("subscription_events")
    op.drop_index(
        "uq_enabled_version_mapping",
        table_name="product_provider_mappings",
        postgresql_where=sa.text("enabled"),
    )
    op.drop_index("ix_mapping_group", table_name="product_provider_mappings")
    op.drop_table("product_provider_mappings")
    op.drop_index("ix_subscription_user_state", table_name="subscriptions")
    op.drop_index("ix_subscription_group", table_name="subscriptions")
    op.drop_table("subscriptions")
    op.drop_table("provider_groups")
    op.drop_table("trial_policies")
    op.drop_index(
        "uq_active_pasarguard_master",
        table_name="provider_connections",
        postgresql_where=sa.text("enabled AND provider_type = 'pasarguard'"),
    )
    op.drop_table("provider_connections")

    op.execute("DROP FUNCTION protect_phase2c_record()")
    _audit_checks(OLD_ACTIONS, OLD_TARGETS, retained=True)


OLD_ACTIONS = (
    "'owner.initialized', 'admin.created', 'admin.updated', "
    "'admin.roles_changed', 'role.created', 'role.permissions_changed', "
    "'user.updated', 'session.created', 'session.logged_out', "
    "'session.revoked', 'category.created', 'category.updated', "
    "'product.created', 'product.updated', 'version.published', "
    "'version.selected'"
)
OLD_TARGETS = "'user', 'admin', 'role', 'admin_session', 'category', 'product', 'product_version'"
NEW_ACTIONS = OLD_ACTIONS + (
    ", 'provider.created', 'provider.updated', 'group.created', "
    "'group.updated', 'mapping.created', 'mapping.updated', "
    "'trial_policy.created', 'trial_policy.updated', 'trial.issued', "
    "'subscription.disable_requested'"
)
NEW_TARGETS = OLD_TARGETS + (
    ", 'provider', 'provider_group', 'provider_mapping', 'trial_policy', "
    "'trial_grant', 'subscription'"
)


def _audit_checks(actions: str, targets: str, *, retained: bool = False) -> None:
    op.drop_constraint("ck_admin_audit_action", "admin_audit_logs")
    op.drop_constraint("ck_admin_audit_target", "admin_audit_logs")
    suffix = " NOT VALID" if retained else ""
    op.execute(
        "ALTER TABLE admin_audit_logs ADD CONSTRAINT ck_admin_audit_action "
        f"CHECK (action IN ({actions})){suffix}"
    )
    op.execute(
        "ALTER TABLE admin_audit_logs ADD CONSTRAINT ck_admin_audit_target "
        f"CHECK (target_type IN ({targets})){suffix}"
    )


def _install_guards() -> None:
    op.execute("""
        CREATE FUNCTION protect_phase2c_record() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'Subscription/provider history must be retained';
            END IF;
            IF TG_TABLE_NAME IN ('subscription_terms', 'usage_snapshots', 'trial_grants',
                                 'subscription_events', 'provider_operation_events') THEN
                RAISE EXCEPTION 'Subscription/provider history is immutable';
            END IF;
            IF NEW.id IS DISTINCT FROM OLD.id OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
                RAISE EXCEPTION 'Record identity is immutable';
            END IF;
            CASE TG_TABLE_NAME
            WHEN 'provider_connections' THEN
                IF NEW.provider_type IS DISTINCT FROM OLD.provider_type THEN
                    RAISE EXCEPTION 'Provider type is immutable';
                END IF;
            WHEN 'provider_groups' THEN
                IF NEW.provider_connection_id IS DISTINCT FROM OLD.provider_connection_id OR
                   NEW.external_id IS DISTINCT FROM OLD.external_id THEN
                    RAISE EXCEPTION 'Provider group target is immutable';
                END IF;
            WHEN 'product_provider_mappings' THEN
                IF NEW.product_version_id IS DISTINCT FROM OLD.product_version_id OR
                   NEW.provider_group_id IS DISTINCT FROM OLD.provider_group_id THEN
                    RAISE EXCEPTION 'Mapping target is immutable; publish a new mapping';
                END IF;
            WHEN 'trial_policies' THEN
                IF NEW.version_number <> OLD.version_number + 1 THEN
                    RAISE EXCEPTION 'Policy changes require the next version';
                END IF;
            WHEN 'provider_operations' THEN
                IF (to_jsonb(NEW) - ARRAY[
                       'status','started_at','completed_at','evidence_ref','error_code'])
                   IS DISTINCT FROM
                   (to_jsonb(OLD) - ARRAY[
                       'status','started_at','completed_at','evidence_ref','error_code']) THEN
                    RAISE EXCEPTION 'Provider operation intent is immutable';
                END IF;
                IF OLD.status IN ('succeeded', 'failed') AND NEW IS DISTINCT FROM OLD THEN
                    RAISE EXCEPTION 'Completed provider operation is immutable';
                END IF;
                IF OLD.started_at IS NOT NULL AND
                   NEW.started_at IS DISTINCT FROM OLD.started_at THEN
                    RAISE EXCEPTION 'Operation start time is immutable';
                END IF;
                IF NEW.status IS DISTINCT FROM OLD.status AND NOT (
                    (OLD.status = 'pending' AND NEW.status = 'running') OR
                    (OLD.status = 'running' AND NEW.status IN ('succeeded','failed','uncertain')) OR
                    (OLD.status = 'uncertain' AND NEW.status IN ('succeeded','failed'))
                ) THEN
                    RAISE EXCEPTION 'Invalid provider operation transition';
                END IF;
                RETURN NEW;
            WHEN 'subscriptions' THEN
                IF NEW.user_id IS DISTINCT FROM OLD.user_id OR NEW.kind IS DISTINCT FROM OLD.kind OR
                   NEW.provider_connection_id IS DISTINCT FROM OLD.provider_connection_id OR
                   NEW.provider_group_id IS DISTINCT FROM OLD.provider_group_id OR
                   (OLD.provider_account_id IS NOT NULL AND
                    NEW.provider_account_id IS DISTINCT FROM OLD.provider_account_id) THEN
                    RAISE EXCEPTION 'Subscription identity and target are immutable';
                END IF;
                IF NEW.state IS DISTINCT FROM OLD.state AND NOT (
                    (OLD.state = 'provisioning' AND NEW.state IN ('on_hold','error')) OR
                    (OLD.state = 'on_hold' AND NEW.state IN ('active','disabled')) OR
                    (OLD.state = 'active' AND NEW.state IN ('expired','disabled')) OR
                    (OLD.state IN ('expired','error') AND NEW.state = 'disabled')
                ) THEN
                    RAISE EXCEPTION 'Invalid subscription state transition';
                END IF;
                IF OLD.activation_at IS NOT NULL AND
                   NEW.activation_at IS DISTINCT FROM OLD.activation_at THEN
                    RAISE EXCEPTION 'First activation time is immutable';
                END IF;
                IF OLD.state = 'on_hold' AND NEW.state = 'active' THEN
                    IF NEW.expiry_at IS DISTINCT FROM NEW.activation_at + (
                        SELECT duration_days * interval '24 hours' FROM subscription_terms
                        WHERE id = OLD.confirmed_term_id
                    ) THEN
                        RAISE EXCEPTION 'Activation must use immutable duration entitlement';
                    END IF;
                ELSIF NEW.expiry_at IS DISTINCT FROM OLD.expiry_at AND NOT (
                    OLD.state = 'active' AND NEW.state = 'active' AND
                    NEW.confirmed_term_id IS DISTINCT FROM OLD.confirmed_term_id AND
                    NEW.expiry_at = (SELECT intended_expiry_at FROM subscription_terms
                                    WHERE id = NEW.confirmed_term_id AND grant_kind = 'renewal')
                ) THEN
                    RAISE EXCEPTION 'Expiry changes require a new renewal term';
                END IF;
            ELSE
                RAISE EXCEPTION 'Unsupported mutable record';
            END CASE;
            NEW.updated_at = statement_timestamp();
            RETURN NEW;
        END $$
    """)
    for table in (
        "provider_connections",
        "provider_groups",
        "product_provider_mappings",
        "subscriptions",
        "subscription_terms",
        "usage_snapshots",
        "provider_operations",
        "trial_policies",
        "trial_grants",
        "subscription_events",
        "provider_operation_events",
    ):
        op.execute(
            f"CREATE TRIGGER protect_{table} BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION protect_phase2c_record()"
        )
