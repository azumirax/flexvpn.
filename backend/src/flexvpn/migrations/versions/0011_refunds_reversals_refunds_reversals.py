"""refunds_reversals"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0011_refunds_reversals"
down_revision = "0010_promotions_controls"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "refund_policies",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("time_seconds", sa.BigInteger(), server_default="86400", nullable=False),
        sa.Column("traffic_bytes", sa.BigInteger(), server_default="200000000", nullable=False),
        sa.Column("policy_text", sa.String(length=2000), server_default="", nullable=False),
        sa.Column("actor_admin_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "time_seconds >= 0 AND traffic_bytes >= 0", name="ck_refund_policy_limits"
        ),
        sa.ForeignKeyConstraint(
            ["actor_admin_id"],
            ["admins.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "renewal_rollbacks",
        sa.Column("term_id", sa.Uuid(), nullable=False),
        sa.Column("previous_term_id", sa.Uuid(), nullable=False),
        sa.Column("previous_expiry_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("previous_state", sa.String(length=16), nullable=False),
        sa.Column("remaining_bytes", sa.BigInteger(), nullable=False),
        sa.Column("usage_snapshot_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["previous_term_id"],
            ["subscription_terms.id"],
        ),
        sa.ForeignKeyConstraint(
            ["term_id"],
            ["subscription_terms.id"],
        ),
        sa.ForeignKeyConstraint(
            ["usage_snapshot_id"],
            ["usage_snapshots.id"],
        ),
        sa.PrimaryKeyConstraint("term_id"),
    )
    op.create_table(
        "refund_cases",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("subscription_id", sa.Uuid(), nullable=True),
        sa.Column("policy_id", sa.Uuid(), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("state", sa.String(length=24), nullable=False),
        sa.Column("evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("cash_rial", sa.BigInteger(), nullable=False),
        sa.Column("promo_rial", sa.BigInteger(), nullable=False),
        sa.Column("bank_rial", sa.BigInteger(), nullable=False),
        sa.Column("actor_admin_id", sa.Uuid(), nullable=True),
        sa.Column("reviewer_admin_id", sa.Uuid(), nullable=True),
        sa.Column("rejection_reason", sa.String(length=1000), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(state = 'REJECTED') = (rejection_reason IS NOT NULL)", name="ck_refund_rejection"
        ),
        sa.CheckConstraint(
            "category IN ('ORDINARY','SERVICE_NOT_DELIVERED')", name="ck_refund_category"
        ),
        sa.CheckConstraint(
            "state != 'BANK_PAYOUT_PENDING' OR bank_rial > 0", name="ck_refund_bank"
        ),
        sa.CheckConstraint(
            "state IN ('PENDING_REVIEW','REJECTED','BANK_PAYOUT_PENDING','COMPLETED')",
            name="ck_refund_state",
        ),
        sa.CheckConstraint(
            "cash_rial >= 0 AND promo_rial >= 0 AND bank_rial >= 0", name="ck_refund_amounts"
        ),
        sa.ForeignKeyConstraint(
            ["actor_admin_id"],
            ["admins.id"],
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["order_settlements.order_id"],
        ),
        sa.ForeignKeyConstraint(
            ["policy_id"],
            ["refund_policies.id"],
        ),
        sa.ForeignKeyConstraint(
            ["reviewer_admin_id"],
            ["admins.id"],
        ),
        sa.ForeignKeyConstraint(
            ["subscription_id"],
            ["subscriptions.id"],
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("order_id"),
    )
    op.create_index("ix_refund_state_time", "refund_cases", ["state", "created_at"], unique=False)
    op.create_table(
        "refund_cards",
        sa.Column("refund_id", sa.Uuid(), nullable=False),
        sa.Column("card_number", sa.String(length=16), nullable=False),
        sa.CheckConstraint("card_number ~ '^[0-9]{16}$'", name="ck_refund_card"),
        sa.ForeignKeyConstraint(
            ["refund_id"],
            ["refund_cases.id"],
        ),
        sa.PrimaryKeyConstraint("refund_id"),
    )
    op.create_table(
        "refund_effects",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("refund_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("source_key", sa.String(length=100), nullable=False),
        sa.Column("amount_rial", sa.BigInteger(), nullable=False),
        sa.Column("journal_entry_id", sa.Uuid(), nullable=False),
        sa.Column("restored_grant_id", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            "kind IN ('cash','promo','bank','discount',"
            "'referral_recovered','referral_unrecovered')",
            name="ck_refund_effect_kind",
        ),
        sa.CheckConstraint("amount_rial > 0", name="ck_refund_effect_amount"),
        sa.ForeignKeyConstraint(
            ["journal_entry_id"],
            ["journal_entries.id"],
        ),
        sa.ForeignKeyConstraint(
            ["refund_id"],
            ["refund_cases.id"],
        ),
        sa.ForeignKeyConstraint(
            ["restored_grant_id"],
            ["promotional_grants.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("journal_entry_id"),
        sa.UniqueConstraint("refund_id", "source_key", name="uq_refund_effect_source"),
        sa.UniqueConstraint("restored_grant_id"),
    )
    op.create_table(
        "refund_payouts",
        sa.Column("refund_id", sa.Uuid(), nullable=False),
        sa.Column("actor_admin_id", sa.Uuid(), nullable=False),
        sa.Column("journal_entry_id", sa.Uuid(), nullable=False),
        sa.Column("reference", sa.String(length=200), nullable=True),
        sa.Column("note", sa.String(length=1000), nullable=True),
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
            ["journal_entry_id"],
            ["journal_entries.id"],
        ),
        sa.ForeignKeyConstraint(
            ["refund_id"],
            ["refund_cases.id"],
        ),
        sa.PrimaryKeyConstraint("refund_id"),
        sa.UniqueConstraint("journal_entry_id"),
    )
    op.create_table(
        "subscription_restrictions",
        sa.Column("subscription_id", sa.Uuid(), nullable=False),
        sa.Column("refund_id", sa.Uuid(), nullable=True),
        sa.Column("reason", sa.String(length=24), nullable=False),
        sa.Column("remaining_bytes", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "reason IN ('REFUND_PENDING','REFUNDED','VOLUNTARY_DELETE','ROLLBACK')",
            name="ck_restriction_reason",
        ),
        sa.ForeignKeyConstraint(
            ["refund_id"],
            ["refund_cases.id"],
        ),
        sa.ForeignKeyConstraint(
            ["subscription_id"],
            ["subscriptions.id"],
        ),
        sa.PrimaryKeyConstraint("subscription_id"),
        sa.UniqueConstraint("refund_id"),
    )

    op.drop_constraint("ck_admin_audit_target", "admin_audit_logs", type_="check")
    op.create_check_constraint(
        "ck_admin_audit_target",
        "admin_audit_logs",
        (
            "target_type IN ('user', 'admin', 'role', 'admin_session', 'category', "
            "'product', 'product_version', 'provider', 'provider_group', "
            "'provider_mapping', 'trial_policy', 'trial_grant', 'subscription', 'order', "
            "'bank', 'destination', 'payment_policy', 'attempt', 'receipt', 'late_claim', "
            "'sms_device', 'sms_policy', 'sms_sender', 'sms_mapping', 'bank_parser', "
            "'payment_review', 'discount_policy', 'referral_policy', 'customer_control', "
            "'customer_config', 'broadcast', 'refund', 'refund_policy')"
        ),
    )
    op.drop_constraint("ck_admin_audit_action", "admin_audit_logs", type_="check")
    op.create_check_constraint(
        "ck_admin_audit_action",
        "admin_audit_logs",
        (
            "action IN ('owner.initialized', 'admin.created', 'admin.updated', "
            "'admin.roles_changed', 'role.created', 'role.permissions_changed', "
            "'user.updated', 'session.created', 'session.logged_out', 'session.revoked', "
            "'category.created', 'category.updated', 'product.created', 'product.updated', "
            "'version.published', 'version.selected', 'provider.created', "
            "'provider.updated', 'group.created', 'group.updated', 'mapping.created', "
            "'mapping.updated', 'trial_policy.created', 'trial_policy.updated', "
            "'trial.issued', 'subscription.disable_requested', 'order.created', "
            "'order.funded', 'order.cancelled', 'order.invalidated', 'bank.saved', "
            "'destination.saved', 'payment_policy.published', 'attempt.created', "
            "'attempt.expired', 'attempt.cancelled', 'receipt.submitted', "
            "'late_claim.created', 'sms.configured', 'parser.configured', 'review.decided',"
            " 'parser.suspended', 'promotion.configured', 'customer.controlled', "
            "'customer.configured', 'broadcast.created', 'order.discounted', "
            "'refund.configured', 'refund.reviewed', 'refund.paid', 'refund.card_read', "
            "'refund.created')"
        ),
    )
    op.drop_constraint("ck_operation_status", "provider_operations", type_="check")
    op.create_check_constraint(
        "ck_operation_status",
        "provider_operations",
        "status IN ('pending', 'running', 'succeeded', 'failed', 'uncertain', 'refunded')",
    )
    op.drop_constraint("ck_operation_times", "provider_operations", type_="check")
    op.create_check_constraint(
        "ck_operation_times",
        "provider_operations",
        (
            "(status = 'pending' AND started_at IS NULL AND completed_at IS NULL) OR "
            "(status IN ('running', 'uncertain') AND started_at IS NOT NULL AND "
            "completed_at IS NULL) OR (status IN ('succeeded', 'failed', 'refunded') AND "
            "started_at IS NOT NULL AND completed_at IS NOT NULL)"
        ),
    )
    op.drop_constraint("ck_operation_event_status", "provider_operation_events", type_="check")
    op.create_check_constraint(
        "ck_operation_event_status",
        "provider_operation_events",
        "status IN ('pending', 'running', 'succeeded', 'failed', 'uncertain', 'refunded')",
    )
    op.alter_column("order_settlements", "created_at", server_default=sa.text("clock_timestamp()"))
    op.execute(SUBSCRIPTION_GUARD)
    op.execute(GUARDS)
    op.execute(EXTRA_GUARDS)
    op.execute(APPLICATION_FENCE)
    op.execute(
        "CREATE TRIGGER retain_refund_policies BEFORE UPDATE OR DELETE ON "
        "refund_policies FOR EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation()"
    )
    op.execute(
        "CREATE TRIGGER retain_refund_cards BEFORE UPDATE OR DELETE ON refund_cards FOR"
        " EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation()"
    )
    op.execute(
        "CREATE TRIGGER retain_refund_effects BEFORE UPDATE OR DELETE ON refund_effects"
        " FOR EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation()"
    )
    op.execute(
        "CREATE TRIGGER retain_refund_payouts BEFORE UPDATE OR DELETE ON refund_payouts"
        " FOR EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation()"
    )
    op.execute(
        "CREATE TRIGGER retain_renewal_rollbacks BEFORE UPDATE OR DELETE ON "
        "renewal_rollbacks FOR EACH ROW EXECUTE FUNCTION "
        "flexvpn_reject_audit_mutation()"
    )
    op.execute(
        "INSERT INTO permissions(key) VALUES "
        "('refunds.read'),('refunds.review'),('refunds.payout'),('refunds.policy.manage')"
        " ON CONFLICT DO NOTHING"
    )


def downgrade() -> None:
    op.execute(
        "DO $$ BEGIN IF EXISTS(SELECT 1 FROM refund_cases) OR EXISTS(SELECT 1 FROM "
        "refund_policies) OR EXISTS(SELECT 1 FROM renewal_rollbacks) OR EXISTS(SELECT 1"
        " FROM subscription_restrictions) THEN RAISE EXCEPTION 'Refund history requires"
        " archive/recovery; downgrade is disposable-only'; END IF; END $$"
    )
    op.execute("DROP TRIGGER refund_provider_fence ON provider_operations")
    op.execute("DROP TRIGGER refund_term_fence ON subscription_terms")
    op.execute("DROP FUNCTION refund_fulfillment_fence()")
    op.execute(PREVIOUS_SUBSCRIPTION_GUARD)
    op.alter_column("order_settlements", "created_at", server_default=sa.text("now()"))
    for table, name, sql in PREVIOUS_CHECKS:
        op.drop_constraint(name, table, type_="check")
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({sql}) NOT VALID")
    op.drop_table("subscription_restrictions")
    op.drop_table("refund_payouts")
    op.drop_table("refund_effects")
    op.drop_table("refund_cards")
    op.drop_index("ix_refund_state_time", table_name="refund_cases")
    op.drop_table("refund_cases")
    op.drop_table("renewal_rollbacks")
    op.drop_table("refund_policies")
    op.execute("DROP FUNCTION guard_refund_case()")
    op.execute("DROP FUNCTION check_refund_financials()")
    op.execute("DROP FUNCTION guard_subscription_restriction()")
    op.execute("DROP FUNCTION guard_renewal_rollback()")
    op.execute("DROP TRIGGER refund_subscription_fence ON subscriptions")
    op.execute("DROP FUNCTION refund_subscription_application_fence()")


PREVIOUS_SUBSCRIPTION_GUARD = """
CREATE OR REPLACE FUNCTION protect_phase2c_record() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'Subscription/provider history must be retained';
            END IF;
            IF TG_TABLE_NAME IN ('subscription_terms', 'usage_snapshots', 'trial_grants',
                                 'subscription_events', 'provider_operation_events') THEN
                RAISE EXCEPTION 'Subscription/provider history is immutable';
            END IF;
            IF NEW.id IS DISTINCT FROM OLD.id OR NEW.created_at IS DISTINCT FROM OLD.created_at
THEN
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
                    (OLD.status = 'running' AND NEW.status IN
('succeeded','failed','uncertain')) OR
                    (OLD.status = 'uncertain' AND NEW.status IN ('succeeded','failed'))
                ) THEN
                    RAISE EXCEPTION 'Invalid provider operation transition';
                END IF;
                RETURN NEW;
            WHEN 'subscriptions' THEN
                IF NEW.user_id IS DISTINCT FROM OLD.user_id OR NEW.kind IS DISTINCT FROM
OLD.kind OR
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
        END $$"""

SUBSCRIPTION_GUARD = """
CREATE OR REPLACE FUNCTION protect_phase2c_record() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'Subscription/provider history must be retained';
            END IF;
            IF TG_TABLE_NAME IN ('subscription_terms', 'usage_snapshots', 'trial_grants',
                                 'subscription_events', 'provider_operation_events') THEN
                RAISE EXCEPTION 'Subscription/provider history is immutable';
            END IF;
            IF NEW.id IS DISTINCT FROM OLD.id OR NEW.created_at IS DISTINCT FROM OLD.created_at
THEN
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
                IF OLD.status IN ('succeeded', 'failed', 'refunded') AND NEW IS DISTINCT FROM
OLD THEN
                    RAISE EXCEPTION 'Completed provider operation is immutable';
                END IF;
                IF OLD.started_at IS NOT NULL AND
                   NEW.started_at IS DISTINCT FROM OLD.started_at THEN
                    RAISE EXCEPTION 'Operation start time is immutable';
                END IF;
                IF NEW.status IS DISTINCT FROM OLD.status AND NOT (
                    (OLD.status = 'pending' AND NEW.status = 'running') OR
                    (OLD.status = 'pending' AND NEW.status = 'refunded' AND EXISTS
                     (SELECT 1 FROM refund_cases WHERE order_id=NEW.business_key AND state IN
('BANK_PAYOUT_PENDING','COMPLETED'))) OR
                    (OLD.status = 'running' AND NEW.status IN
('succeeded','failed','uncertain')) OR
                    (OLD.status = 'uncertain' AND NEW.status IN ('succeeded','failed'))
                ) THEN
                    RAISE EXCEPTION 'Invalid provider operation transition';
                END IF;
                RETURN NEW;
            WHEN 'subscriptions' THEN
                IF NEW.confirmed_term_id IS DISTINCT FROM OLD.confirmed_term_id AND EXISTS (
                  SELECT 1 FROM renewal_rollbacks rb JOIN subscription_terms t ON
t.id=rb.term_id
                  JOIN refund_cases r ON r.order_id=t.source_ref
                  WHERE t.id=OLD.confirmed_term_id AND r.state IN
('BANK_PAYOUT_PENDING','COMPLETED')
                  AND NEW.confirmed_term_id=rb.previous_term_id AND
NEW.expiry_at=rb.previous_expiry_at
                  AND NEW.state IN (rb.previous_state,'expired')
                  AND
(to_jsonb(NEW)-ARRAY['confirmed_term_id','expiry_at','state','sync_status','updated_at'])
                    =
(to_jsonb(OLD)-ARRAY['confirmed_term_id','expiry_at','state','sync_status','updated_at'])
                ) THEN NEW.updated_at=statement_timestamp(); RETURN NEW; END IF;
                IF NEW.user_id IS DISTINCT FROM OLD.user_id OR NEW.kind IS DISTINCT FROM
OLD.kind OR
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
        END $$"""

GUARDS = """
CREATE FUNCTION guard_refund_case() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE f order_funding; o service_orders;
BEGIN
 PERFORM pg_advisory_xact_lock(830009);
 IF current_setting('transaction_isolation')!='read committed' THEN
  RAISE EXCEPTION 'Refunds require READ COMMITTED'; END IF;
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Refund history retained'; END IF;
 IF TG_OP='UPDATE' THEN
  IF (to_jsonb(NEW)-ARRAY['state','reviewer_admin_id','rejection_reason','decided_at']) IS
DISTINCT FROM
     (to_jsonb(OLD)-ARRAY['state','reviewer_admin_id','rejection_reason','decided_at'])
   THEN RAISE EXCEPTION 'Refund snapshot immutable'; END IF;
  IF NOT ((OLD.state='PENDING_REVIEW' AND NEW.state IN
('REJECTED','BANK_PAYOUT_PENDING','COMPLETED')) OR
          (OLD.state='BANK_PAYOUT_PENDING' AND NEW.state='COMPLETED'
           AND NEW.reviewer_admin_id IS NOT DISTINCT FROM OLD.reviewer_admin_id
           AND NEW.decided_at IS NOT DISTINCT FROM OLD.decided_at))
   THEN RAISE EXCEPTION 'Refund finality violation'; END IF;
 ELSE
  SELECT * INTO o FROM service_orders WHERE id=NEW.order_id FOR UPDATE;
  SELECT * INTO f FROM order_funding WHERE order_id=NEW.order_id;
  IF (o.kind='renewal' AND NEW.subscription_id IS DISTINCT FROM o.target_subscription_id) OR
     (NEW.subscription_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM subscriptions
      WHERE id=NEW.subscription_id AND user_id=o.beneficiary_user_id)) OR
     (o.kind='purchase' AND NEW.subscription_id IS NOT DISTINCT FROM NULL AND EXISTS
       (SELECT 1 FROM subscription_terms WHERE source_ref=o.id)) OR
     (o.kind='purchase' AND NEW.subscription_id IS NOT NULL AND NOT EXISTS
       (SELECT 1 FROM subscription_terms WHERE source_ref=o.id
        AND subscription_id=NEW.subscription_id))
  THEN RAISE EXCEPTION 'Refund subscription provenance invalid'; END IF;
  IF NEW.state!='PENDING_REVIEW' OR o.status!='paid' OR NEW.user_id!=o.purchaser_user_id OR
     NEW.cash_rial!=f.cash_contribution_rial OR NEW.promo_rial!=f.promotional_contribution_rial
OR
     NEW.bank_rial!=f.bank_base_remainder_rial OR (NEW.evidence->>'eligible')::boolean IS
DISTINCT FROM true
   THEN RAISE EXCEPTION 'Invalid refund snapshot'; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER refund_case_guard BEFORE INSERT OR UPDATE OR DELETE ON refund_cases
FOR EACH ROW EXECUTE FUNCTION guard_refund_case();

CREATE FUNCTION check_refund_financials() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE r refund_cases; rid uuid; k text; expected bigint; actual numeric;
BEGIN
 IF TG_TABLE_NAME='refund_cases' THEN rid:=NEW.id; ELSE rid:=NEW.refund_id; END IF;
 SELECT * INTO r FROM refund_cases WHERE id=rid;
 IF r.bank_rial>0 AND NOT EXISTS(SELECT 1 FROM refund_cards WHERE refund_id=rid) THEN
  RAISE EXCEPTION 'Claimed card required'; END IF;
 IF r.state IN ('PENDING_REVIEW','REJECTED') THEN
  IF EXISTS(SELECT 1 FROM refund_effects WHERE refund_id=rid) OR EXISTS(SELECT 1 FROM
refund_payouts WHERE refund_id=rid)
   THEN RAISE EXCEPTION 'Unapproved refund cannot move money'; END IF;
 ELSE
  FOREACH k IN ARRAY ARRAY['cash','promo','bank','discount'] LOOP
   expected:=CASE k WHEN 'cash' THEN r.cash_rial WHEN 'promo' THEN r.promo_rial WHEN 'bank' THEN
r.bank_rial
    ELSE (SELECT discount_amount_rial FROM service_orders WHERE id=r.order_id) END;
   SELECT coalesce(sum(amount_rial),0) INTO actual FROM refund_effects WHERE refund_id=rid AND
kind=k;
   IF actual!=expected THEN RAISE EXCEPTION 'Refund source conservation violated'; END IF;
  END LOOP;
  IF EXISTS(SELECT 1 FROM refund_effects e WHERE e.refund_id=rid AND
   (NOT EXISTS(SELECT 1 FROM journal_entries j WHERE j.id=e.journal_entry_id AND
j.status='posted') OR
    (SELECT count(*) FROM journal_lines WHERE entry_id=e.journal_entry_id)!=2 OR
    EXISTS(SELECT 1 FROM journal_lines WHERE entry_id=e.journal_entry_id AND
amount_rials!=e.amount_rial)))
   THEN RAISE EXCEPTION 'Refund requires exact posted journals'; END IF;
  IF EXISTS(SELECT 1 FROM refund_effects e WHERE e.refund_id=rid AND
   (NOT EXISTS(SELECT 1 FROM journal_lines l JOIN ledger_accounts a ON a.id=l.account_id
     LEFT JOIN wallet_accounts w ON w.account_id=l.account_id
     WHERE l.entry_id=e.journal_entry_id AND l.side='debit' AND
       CASE WHEN e.kind='referral_recovered' THEN w.source='cash' AND w.user_id=
         (SELECT referrer_id FROM referral_commissions WHERE order_id=r.order_id)
       WHEN e.kind='referral_unrecovered' THEN a.code='refunds.unrecovered_commission'
       ELSE a.code='orders.awaiting_fulfillment' END)
    OR NOT EXISTS(SELECT 1 FROM journal_lines l JOIN ledger_accounts a ON a.id=l.account_id
      LEFT JOIN wallet_accounts w ON w.account_id=l.account_id
      WHERE l.entry_id=e.journal_entry_id AND l.side='credit' AND
       CASE WHEN e.kind IN ('cash','promo') THEN w.user_id=r.user_id AND
         w.source=CASE e.kind WHEN 'cash' THEN 'cash' ELSE 'promotional' END
       WHEN e.kind='bank' THEN a.code='refunds.bank_payable'
       WHEN e.kind='discount' THEN a.code='orders.discounts'
       ELSE a.code='referrals.commission' END)))
   THEN RAISE EXCEPTION 'Refund account provenance invalid'; END IF;
  IF coalesce((SELECT sum(amount_rial) FROM refund_effects WHERE refund_id=rid AND
     kind IN ('referral_recovered','referral_unrecovered')),0) !=
     coalesce((SELECT amount_rial FROM referral_commissions WHERE order_id=r.order_id),0)
   THEN RAISE EXCEPTION 'Referral correction must be complete'; END IF;
  IF EXISTS(SELECT 1 FROM refund_effects e WHERE e.refund_id=rid AND e.kind='promo' AND
     NOT EXISTS(SELECT 1 FROM promotional_allocations pa JOIN wallet_holds h ON h.id=pa.hold_id
      JOIN promotional_grants original ON original.id=pa.grant_id
      JOIN promotional_grants restored ON restored.id=e.restored_grant_id
      WHERE h.order_id=r.order_id AND e.source_key='promo.'||original.id::text
      AND pa.amount_rial=e.amount_rial AND restored.amount_rial=e.amount_rial
      AND restored.journal_entry_id=e.journal_entry_id AND restored.source=original.source
      AND restored.reason=original.reason AND restored.expires_at IS NOT DISTINCT FROM
       CASE WHEN original.expires_at IS NULL THEN NULL ELSE
       r.decided_at+greatest(interval '0',original.expires_at-h.closed_at) END))
   THEN RAISE EXCEPTION 'Promotional restoration provenance invalid'; END IF;
  IF EXISTS(SELECT 1 FROM refund_payouts p WHERE p.refund_id=rid AND
    (NOT EXISTS(SELECT 1 FROM journal_lines l JOIN ledger_accounts a ON a.id=l.account_id
      WHERE l.entry_id=p.journal_entry_id AND l.side='debit' AND a.code='refunds.bank_payable')
OR
     NOT EXISTS(SELECT 1 FROM journal_lines l JOIN ledger_accounts a ON a.id=l.account_id
       JOIN order_settlements st ON st.order_id=r.order_id JOIN accepted_payments pay
       ON pay.id=st.payment_id WHERE l.entry_id=p.journal_entry_id AND l.side='credit'
       AND a.code='bank.'||replace(pay.destination_id::text,'-',''))))
   THEN RAISE EXCEPTION 'Bank payout accounts invalid'; END IF;
  IF (r.bank_rial>0 AND r.state='COMPLETED') IS DISTINCT FROM EXISTS(SELECT 1 FROM
refund_payouts WHERE refund_id=rid)
   THEN RAISE EXCEPTION 'Payout completion required'; END IF;
  IF EXISTS(SELECT 1 FROM refund_payouts p WHERE p.refund_id=rid AND
   (NOT EXISTS(SELECT 1 FROM journal_entries WHERE id=p.journal_entry_id AND status='posted') OR
    (SELECT count(*) FROM journal_lines WHERE entry_id=p.journal_entry_id)!=2 OR
    EXISTS(SELECT 1 FROM journal_lines WHERE entry_id=p.journal_entry_id AND
amount_rials!=r.bank_rial)))
   THEN RAISE EXCEPTION 'Payout must match liability'; END IF;
 END IF;
 RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER refund_financials AFTER INSERT OR UPDATE ON refund_cases
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_refund_financials();
CREATE CONSTRAINT TRIGGER refund_effect_financials AFTER INSERT ON refund_effects
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_refund_financials();
CREATE CONSTRAINT TRIGGER refund_payout_financials AFTER INSERT ON refund_payouts
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_refund_financials();

CREATE FUNCTION refund_fulfillment_fence() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE source uuid; sid uuid;
BEGIN
 PERFORM pg_advisory_xact_lock(830009);
 IF TG_TABLE_NAME='subscription_terms' THEN source:=NEW.source_ref; sid:=NEW.subscription_id;
 ELSE source:=NEW.business_key; sid:=NEW.subscription_id;
  IF NEW.status IN ('failed','refunded') THEN RETURN NEW; END IF;
 END IF;
 IF current_setting('transaction_isolation')!='read committed' THEN
  RAISE EXCEPTION 'Fulfillment requires READ COMMITTED'; END IF;
 IF EXISTS(SELECT 1 FROM refund_cases WHERE order_id=source AND state!='REJECTED') OR
    EXISTS(SELECT 1 FROM subscription_restrictions WHERE subscription_id=sid AND reason IN
('REFUND_PENDING','REFUNDED','VOLUNTARY_DELETE'))
 THEN RAISE EXCEPTION 'Refund/deletion fences fulfillment'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER refund_provider_fence BEFORE INSERT OR UPDATE ON provider_operations
FOR EACH ROW EXECUTE FUNCTION refund_fulfillment_fence();
CREATE TRIGGER refund_term_fence BEFORE INSERT ON subscription_terms
FOR EACH ROW EXECUTE FUNCTION refund_fulfillment_fence();"""

EXTRA_GUARDS = """

CREATE FUNCTION guard_subscription_restriction() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 PERFORM pg_advisory_xact_lock(830009);
 IF TG_OP!='INSERT' THEN
  IF OLD.reason IN ('REFUNDED','VOLUNTARY_DELETE') THEN
   RAISE EXCEPTION 'Permanent termination retained'; END IF;
  IF OLD.reason='REFUND_PENDING' AND EXISTS(SELECT 1 FROM refund_cases
    WHERE id=OLD.refund_id AND state='PENDING_REVIEW') THEN
   RAISE EXCEPTION 'Pending refund suspension retained'; END IF;
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 IF NEW.reason='ROLLBACK' AND NOT EXISTS(
  SELECT 1 FROM refund_cases r JOIN subscription_terms t ON t.source_ref=r.order_id
   JOIN renewal_rollbacks rb ON rb.term_id=t.id
   JOIN subscriptions sub ON sub.id=r.subscription_id
  WHERE r.subscription_id=NEW.subscription_id AND r.state IN ('COMPLETED','BANK_PAYOUT_PENDING')
   AND rb.remaining_bytes=NEW.remaining_bytes AND rb.previous_term_id=sub.confirmed_term_id
   AND rb.previous_expiry_at=sub.expiry_at)
 THEN RAISE EXCEPTION 'Rollback requires exact retained entitlement'; END IF;
 IF NEW.reason IN ('REFUND_PENDING','REFUNDED') AND NOT EXISTS
  (SELECT 1 FROM refund_cases WHERE id=NEW.refund_id AND subscription_id=NEW.subscription_id
   AND CASE NEW.reason WHEN 'REFUND_PENDING' THEN state='PENDING_REVIEW'
   ELSE state IN ('COMPLETED','BANK_PAYOUT_PENDING') END)
 THEN RAISE EXCEPTION 'Refund restriction requires matching case'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER subscription_restriction_guard BEFORE INSERT OR UPDATE OR DELETE
ON subscription_restrictions FOR EACH ROW EXECUTE FUNCTION guard_subscription_restriction();
CREATE FUNCTION guard_renewal_rollback() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NOT EXISTS(SELECT 1 FROM subscription_terms t JOIN subscriptions s ON s.id=t.subscription_id
  JOIN usage_snapshots u ON u.id=NEW.usage_snapshot_id
  WHERE t.id=NEW.term_id AND t.grant_kind='renewal' AND t.usage_snapshot_id=u.id
   AND u.subscription_id=s.id AND u.remaining_bytes=NEW.remaining_bytes
   AND NEW.previous_term_id=s.confirmed_term_id AND NEW.previous_state=s.state
   AND NEW.previous_expiry_at=s.expiry_at)
 THEN RAISE EXCEPTION 'Renewal rollback must capture actual prior entitlement'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER renewal_rollback_guard BEFORE INSERT ON renewal_rollbacks
FOR EACH ROW EXECUTE FUNCTION guard_renewal_rollback();"""

APPLICATION_FENCE = """
CREATE FUNCTION refund_subscription_application_fence() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 PERFORM pg_advisory_xact_lock(830009);
 IF (NEW.state,NEW.confirmed_term_id,NEW.expiry_at,NEW.provider_account_id) IS DISTINCT FROM
    (OLD.state,OLD.confirmed_term_id,OLD.expiry_at,OLD.provider_account_id) AND (
  EXISTS(SELECT 1 FROM subscription_terms t JOIN refund_cases r ON r.order_id=t.source_ref
   WHERE t.id=NEW.confirmed_term_id AND r.state!='REJECTED') OR
  EXISTS(SELECT 1 FROM subscription_restrictions sr LEFT JOIN refund_cases r ON r.id=sr.refund_id
   WHERE sr.subscription_id=NEW.id AND (sr.reason IN ('REFUNDED','VOLUNTARY_DELETE') OR
      (sr.reason='REFUND_PENDING' AND r.state='PENDING_REVIEW'))))
 THEN RAISE EXCEPTION 'Refund fences subscription application'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER refund_subscription_fence BEFORE UPDATE ON subscriptions
FOR EACH ROW EXECUTE FUNCTION refund_subscription_application_fence();
"""

PREVIOUS_CHECKS = [
    (
        "admin_audit_logs",
        "ck_admin_audit_target",
        (
            "target_type IN ('user', 'admin', 'role', 'admin_session', 'category', "
            "'product', 'product_version', 'provider', 'provider_group', "
            "'provider_mapping', 'trial_policy', 'trial_grant', 'subscription', 'order', "
            "'bank', 'destination', 'payment_policy', 'attempt', 'receipt', 'late_claim', "
            "'sms_device', 'sms_policy', 'sms_sender', 'sms_mapping', 'bank_parser', "
            "'payment_review', 'discount_policy', 'referral_policy', 'customer_control', "
            "'customer_config', 'broadcast')"
        ),
    ),
    (
        "admin_audit_logs",
        "ck_admin_audit_action",
        (
            "action IN ('owner.initialized', 'admin.created', 'admin.updated', "
            "'admin.roles_changed', 'role.created', 'role.permissions_changed', "
            "'user.updated', 'session.created', 'session.logged_out', 'session.revoked', "
            "'category.created', 'category.updated', 'product.created', 'product.updated', "
            "'version.published', 'version.selected', 'provider.created', "
            "'provider.updated', 'group.created', 'group.updated', 'mapping.created', "
            "'mapping.updated', 'trial_policy.created', 'trial_policy.updated', "
            "'trial.issued', 'subscription.disable_requested', 'order.created', "
            "'order.funded', 'order.cancelled', 'order.invalidated', 'bank.saved', "
            "'destination.saved', 'payment_policy.published', 'attempt.created', "
            "'attempt.expired', 'attempt.cancelled', 'receipt.submitted', "
            "'late_claim.created', 'sms.configured', 'parser.configured', 'review.decided',"
            " 'parser.suspended', 'promotion.configured', 'customer.controlled', "
            "'customer.configured', 'broadcast.created', 'order.discounted')"
        ),
    ),
    (
        "provider_operations",
        "ck_operation_status",
        "status IN ('pending', 'running', 'succeeded', 'failed', 'uncertain')",
    ),
    (
        "provider_operations",
        "ck_operation_times",
        (
            "(status = 'pending' AND started_at IS NULL AND completed_at IS NULL) OR "
            "(status IN ('running', 'uncertain') AND started_at IS NOT NULL AND "
            "completed_at IS NULL) OR (status IN ('succeeded', 'failed') AND started_at IS "
            "NOT NULL AND completed_at IS NOT NULL)"
        ),
    ),
    (
        "provider_operation_events",
        "ck_operation_event_status",
        "status IN ('pending', 'running', 'succeeded', 'failed', 'uncertain')",
    ),
]
