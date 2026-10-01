"""sms review settlement"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0009_sms_settlement"
down_revision = "0008_payment_foundation"
branch_labels = None
depends_on = None


def upgrade() -> None:

    op.create_table(
        "sms_policies",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("settings", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("is_current", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_sms_policy_current",
        "sms_policies",
        ["is_current"],
        unique=True,
        postgresql_where=sa.text("is_current"),
    )
    op.create_table(
        "sms_devices",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("external_id", sa.String(length=200), nullable=False),
        sa.Column("label", sa.String(length=200), nullable=False),
        sa.Column("signing_key_file_id", sa.Uuid(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("health", sa.String(length=16), server_default="OFFLINE", nullable=False),
        sa.Column("last_authenticated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_sms_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_app_start_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ping_status", sa.String(length=8), nullable=True),
        sa.Column("outage_id", sa.Uuid(), nullable=True),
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
            "health IN ('ONLINE','STALE','OFFLINE','DISABLED')", name="ck_sms_device_health"
        ),
        sa.ForeignKeyConstraint(
            ["signing_key_file_id"],
            ["stored_files.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("external_id"),
    )
    op.create_table(
        "bank_parsers",
        sa.Column("bank_id", sa.Uuid(), nullable=False),
        sa.Column("parser_key", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("profile", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("mode", sa.String(length=8), server_default="SHADOW", nullable=False),
        sa.Column("suspended", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("incident_id", sa.Uuid(), nullable=True),
        sa.Column(
            "activated_at",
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
        sa.CheckConstraint("mode IN ('OFF','SHADOW','AUTO')", name="ck_bank_parser_mode"),
        sa.CheckConstraint("version > 0", name="ck_bank_parser_version"),
        sa.ForeignKeyConstraint(
            ["bank_id"],
            ["banks.id"],
        ),
        sa.PrimaryKeyConstraint("bank_id"),
    )
    op.create_table(
        "sms_destination_mappings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("destination_id", sa.Uuid(), nullable=False),
        sa.Column("device_id", sa.Uuid(), nullable=False),
        sa.Column("sim_number", sa.Integer(), nullable=False),
        sa.Column("account_hash", sa.String(length=64), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.CheckConstraint(
            "sim_number > 0 AND account_hash ~ '^[0-9a-f]{64}$'", name="ck_sms_mapping"
        ),
        sa.ForeignKeyConstraint(
            ["destination_id"],
            ["bank_destinations.id"],
        ),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["sms_devices.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "destination_id", "device_id", "sim_number", "account_hash", name="uq_sms_mapping"
        ),
    )
    op.create_table(
        "sms_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("device_id", sa.Uuid(), nullable=False),
        sa.Column("gateway_event_id", sa.String(length=200), nullable=False),
        sa.Column("webhook_id", sa.String(length=200), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("message_id", sa.String(length=200), nullable=True),
        sa.Column("sender", sa.String(length=200), nullable=True),
        sa.Column("recipient", sa.String(length=200), nullable=True),
        sa.Column("sim_number", sa.Integer(), nullable=True),
        sa.Column("device_received_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("signature_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("raw_checksum", sa.String(length=64), nullable=False),
        sa.Column("raw_file_id", sa.Uuid(), nullable=False),
        sa.Column("bank_id", sa.Uuid(), nullable=True),
        sa.Column("is_test", sa.Boolean(), nullable=False),
        sa.Column("parser_key", sa.String(length=64), nullable=True),
        sa.Column("parser_version", sa.Integer(), nullable=True),
        sa.Column("parser_profile", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("mode_at_ingest", sa.String(length=8), nullable=False),
        sa.CheckConstraint(
            "event_type IN ('sms:received','system:ping','app:started')", name="ck_sms_event_type"
        ),
        sa.ForeignKeyConstraint(
            ["bank_id"],
            ["bank_parsers.bank_id"],
        ),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["sms_devices.id"],
        ),
        sa.ForeignKeyConstraint(
            ["raw_file_id"],
            ["stored_files.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("device_id", "fingerprint", name="uq_sms_fingerprint"),
        sa.UniqueConstraint("device_id", "gateway_event_id", name="uq_sms_event"),
        sa.UniqueConstraint("device_id", "message_id", name="uq_sms_message"),
        sa.UniqueConstraint("raw_file_id"),
    )
    op.create_index("ix_sms_event_time", "sms_events", ["received_at"], unique=False)
    op.create_table(
        "sms_senders",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("identity", sa.String(length=200), nullable=False),
        sa.Column("bank_id", sa.Uuid(), nullable=False),
        sa.Column("is_test", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.ForeignKeyConstraint(
            ["bank_id"],
            ["bank_parsers.bank_id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("identity"),
    )
    op.create_table(
        "sms_processing",
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("bank_id", sa.Uuid(), nullable=True),
        sa.Column("interpretation", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("category", sa.String(length=16), nullable=False),
        sa.Column("amount_rial", sa.BigInteger(), nullable=True),
        sa.Column("account_hash", sa.String(length=64), nullable=True),
        sa.Column("bank_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("destination_id", sa.Uuid(), nullable=True),
        sa.Column("outcome", sa.String(length=24), nullable=False),
        sa.Column("reasons", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("candidate_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["bank_id"],
            ["banks.id"],
        ),
        sa.ForeignKeyConstraint(
            ["destination_id"],
            ["bank_destinations.id"],
        ),
        sa.ForeignKeyConstraint(
            ["event_id"],
            ["sms_events.id"],
        ),
        sa.PrimaryKeyConstraint("event_id"),
    )
    op.create_index(
        "ix_sms_processing_bank_time", "sms_processing", ["bank_id", "created_at"], unique=False
    )
    op.create_table(
        "payment_reviews",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("attempt_id", sa.Uuid(), nullable=False),
        sa.Column("reasons", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("decision", sa.String(length=16), nullable=True),
        sa.Column("actor_admin_id", sa.Uuid(), nullable=True),
        sa.Column("note", sa.String(length=2000), nullable=True),
        sa.Column("actual_amount_rial", sa.BigInteger(), nullable=True),
        sa.Column("override_reason", sa.String(length=2000), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "decision IS NULL OR decision IN ('ACCEPT','CASH_CREDIT','REJECT','AUTO_ACCEPT')",
            name="ck_review_decision",
        ),
        sa.CheckConstraint("(decision IS NULL) = (decided_at IS NULL)", name="ck_review_final"),
        sa.ForeignKeyConstraint(
            ["actor_admin_id"],
            ["admins.id"],
        ),
        sa.ForeignKeyConstraint(
            ["attempt_id"],
            ["payment_attempts.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("attempt_id"),
    )
    op.create_table(
        "accepted_payments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("review_id", sa.Uuid(), nullable=False),
        sa.Column("sms_event_id", sa.Uuid(), nullable=True),
        sa.Column("destination_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("amount_rial", sa.BigInteger(), nullable=False),
        sa.Column("purpose", sa.String(length=16), nullable=False),
        sa.Column("provenance", sa.String(length=8), nullable=False),
        sa.Column("actor_admin_id", sa.Uuid(), nullable=True),
        sa.Column("bank_reference", sa.String(length=200), nullable=True),
        sa.Column("journal_entry_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(provenance = 'MANUAL') = (actor_admin_id IS NOT NULL)", name="ck_accepted_actor"
        ),
        sa.CheckConstraint(
            "purpose IN ('ORDER','CASH_WALLET') AND provenance IN ('AUTO','MANUAL')",
            name="ck_accepted_type",
        ),
        sa.CheckConstraint("amount_rial > 0", name="ck_accepted_amount"),
        sa.ForeignKeyConstraint(
            ["actor_admin_id"],
            ["admins.id"],
        ),
        sa.ForeignKeyConstraint(
            ["destination_id"],
            ["bank_destinations.id"],
        ),
        sa.ForeignKeyConstraint(
            ["journal_entry_id"],
            ["journal_entries.id"],
        ),
        sa.ForeignKeyConstraint(
            ["review_id"],
            ["payment_reviews.id"],
        ),
        sa.ForeignKeyConstraint(
            ["sms_event_id"],
            ["sms_events.id"],
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("destination_id", "bank_reference", name="uq_accepted_bank_reference"),
        sa.UniqueConstraint("journal_entry_id"),
        sa.UniqueConstraint("review_id"),
        sa.UniqueConstraint("sms_event_id"),
    )
    op.create_table(
        "review_sms_evidence",
        sa.Column("review_id", sa.Uuid(), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["event_id"],
            ["sms_events.id"],
        ),
        sa.ForeignKeyConstraint(
            ["review_id"],
            ["payment_reviews.id"],
        ),
        sa.PrimaryKeyConstraint("review_id", "event_id"),
    )
    op.create_table(
        "order_settlements",
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("payment_id", sa.Uuid(), nullable=True),
        sa.Column("journal_entry_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["journal_entry_id"],
            ["journal_entries.id"],
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["service_orders.id"],
        ),
        sa.ForeignKeyConstraint(
            ["payment_id"],
            ["accepted_payments.id"],
        ),
        sa.PrimaryKeyConstraint("order_id"),
        sa.UniqueConstraint("journal_entry_id"),
        sa.UniqueConstraint("payment_id"),
    )
    op.create_table(
        "payment_allocations",
        sa.Column("payment_id", sa.Uuid(), nullable=False),
        sa.Column("attempt_id", sa.Uuid(), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("bank_base_rial", sa.BigInteger(), nullable=False),
        sa.Column("uplift_rial", sa.BigInteger(), nullable=False),
        sa.CheckConstraint("bank_base_rial > 0 AND uplift_rial >= 0", name="ck_allocation_amounts"),
        sa.ForeignKeyConstraint(
            ["attempt_id"],
            ["payment_attempts.id"],
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["service_orders.id"],
        ),
        sa.ForeignKeyConstraint(
            ["payment_id"],
            ["accepted_payments.id"],
        ),
        sa.PrimaryKeyConstraint("payment_id"),
        sa.UniqueConstraint("attempt_id"),
        sa.UniqueConstraint("order_id"),
    )
    op.create_table(
        "payment_receipt_consumptions",
        sa.Column("checksum_sha256", sa.String(64), nullable=False),
        sa.UniqueConstraint("checksum_sha256"),
        sa.Column("receipt_id", sa.Uuid(), nullable=False),
        sa.Column("payment_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["payment_id"],
            ["accepted_payments.id"],
        ),
        sa.ForeignKeyConstraint(
            ["receipt_id"],
            ["payment_receipts.id"],
        ),
        sa.PrimaryKeyConstraint("receipt_id"),
    )
    op.add_column(
        "payment_policy_versions",
        sa.Column("sms_grace_seconds", sa.Integer(), server_default="900", nullable=False),
    )
    op.add_column(
        "payment_policy_versions",
        sa.Column("late_window_seconds", sa.Integer(), server_default="3600", nullable=False),
    )

    op.create_table(
        "sms_evidence_consumptions",
        sa.Column("event_id", sa.Uuid(), sa.ForeignKey("sms_events.id"), primary_key=True),
        sa.Column("payment_id", sa.Uuid(), sa.ForeignKey("accepted_payments.id"), nullable=False),
    )
    _extend_guards()


def downgrade() -> None:
    _restore_guards()
    op.drop_table("sms_evidence_consumptions")

    op.drop_column("payment_policy_versions", "late_window_seconds")
    op.drop_column("payment_policy_versions", "sms_grace_seconds")
    op.drop_table("payment_receipt_consumptions")
    op.drop_table("payment_allocations")
    op.drop_table("order_settlements")
    op.drop_table("review_sms_evidence")
    op.drop_table("accepted_payments")
    op.drop_table("payment_reviews")
    op.drop_index("ix_sms_processing_bank_time", table_name="sms_processing")
    op.drop_table("sms_processing")
    op.drop_table("sms_senders")
    op.drop_index("ix_sms_event_time", table_name="sms_events")
    op.drop_table("sms_events")
    op.drop_table("sms_destination_mappings")
    op.drop_table("bank_parsers")
    op.drop_table("sms_devices")
    op.drop_index(
        "uq_sms_policy_current", table_name="sms_policies", postgresql_where=sa.text("is_current")
    )
    op.drop_table("sms_policies")


PREVIOUS_GUARDS = """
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
                (OLD.status='reserved' AND NEW.status IN ('cancelled','invalidated'))) THEN
            RAISE EXCEPTION 'Invalid unpaid order transition';
        END IF;
        NEW.updated_at := clock_timestamp();
    END IF;
    RETURN NEW;
END $$;
CREATE OR REPLACE FUNCTION protect_wallet_hold() RETURNS trigger LANGUAGE plpgsql AS $$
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
CREATE OR REPLACE FUNCTION check_order_funding() RETURNS trigger LANGUAGE plpgsql AS $$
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
CREATE OR REPLACE FUNCTION protect_payment_history() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'Payment history cannot be deleted'; END IF;
    IF TG_TABLE_NAME IN ('payment_receipts','late_payment_claims') THEN
        RAISE EXCEPTION 'Payment evidence is immutable';
    ELSIF TG_TABLE_NAME = 'payment_policy_versions' THEN
        IF (to_jsonb(NEW)-'is_current') IS DISTINCT FROM (to_jsonb(OLD)-'is_current')
           OR NOT OLD.is_current OR NEW.is_current THEN
            RAISE EXCEPTION 'Policy versions are immutable';
        END IF;
    ELSIF TG_TABLE_NAME = 'bank_destinations' THEN
        IF (to_jsonb(NEW)-ARRAY['is_active','payment_eligible','priority','updated_at'])
            IS DISTINCT FROM
           (to_jsonb(OLD)-ARRAY['is_active','payment_eligible','priority','updated_at']) THEN
            RAISE EXCEPTION 'Receiving address identity is immutable';
        END IF;
    ELSIF TG_TABLE_NAME = 'payment_attempts' THEN
        IF (to_jsonb(NEW)-ARRAY['status','closed_at','evidence_submitted_at']) IS DISTINCT FROM
           (to_jsonb(OLD)-ARRAY['status','closed_at','evidence_submitted_at'])
           OR OLD.status IN ('expired','cancelled')
           OR NEW.status NOT IN ('evidence_submitted','expired','cancelled')
           OR (OLD.evidence_submitted_at IS NOT NULL AND
               NEW.evidence_submitted_at IS DISTINCT FROM OLD.evidence_submitted_at)
           OR (NEW.status='evidence_submitted' AND
               (NEW.evidence_submitted_at IS NULL OR clock_timestamp() >= NEW.deadline))
           OR (NEW.status='expired' AND clock_timestamp() < NEW.deadline) THEN
            RAISE EXCEPTION 'Invalid payment attempt transition';
        END IF;
    ELSIF TG_TABLE_NAME = 'amount_reservations' THEN
        IF (to_jsonb(NEW)-ARRAY['status','released_at']) IS DISTINCT FROM
           (to_jsonb(OLD)-ARRAY['status','released_at'])
           OR OLD.status != 'held' OR NEW.status != 'released'
           OR EXISTS (SELECT 1 FROM payment_attempts WHERE id=NEW.attempt_id
                      AND status IN ('awaiting_evidence','evidence_submitted')) THEN
            RAISE EXCEPTION 'Reservation can only release with attempt closure';
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE OR REPLACE FUNCTION validate_payment_insert() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE a payment_attempts; p payment_policy_versions; o service_orders; d bank_destinations;
        f stored_files; c late_payment_claims; b banks;
BEGIN
    IF TG_TABLE_NAME='payment_attempts' THEN
        SELECT * INTO o FROM service_orders WHERE id=NEW.order_id FOR UPDATE;
        SELECT * INTO p FROM payment_policy_versions WHERE id=NEW.policy_version_id;
        SELECT * INTO d FROM bank_destinations WHERE id=NEW.destination_id FOR SHARE;
        SELECT * INTO b FROM banks WHERE id=d.bank_id FOR SHARE;
        IF o.status IS DISTINCT FROM 'reserved' OR NOT d.is_active OR NOT d.payment_eligible
           OR NOT b.is_active OR NOT p.is_current OR NEW.status != 'awaiting_evidence'
           OR NEW.closed_at IS NOT NULL OR NEW.evidence_submitted_at IS NOT NULL
           OR NEW.bank_name IS DISTINCT FROM b.name
           OR NEW.bank_icon_asset_id IS DISTINCT FROM b.icon_asset_id
           OR NEW.destination_kind IS DISTINCT FROM d.kind
           OR NEW.base_remainder_rial IS DISTINCT FROM
              (SELECT bank_base_remainder_rial FROM order_funding WHERE order_id=NEW.order_id)
           OR NEW.uplift_rial < p.initial_uplift_rial OR NEW.uplift_rial > p.max_uplift_rial
           OR (NEW.uplift_rial-p.initial_uplift_rial) % p.step_rial != 0
           OR NEW.deadline IS DISTINCT FROM NEW.created_at + make_interval(secs=>p.window_seconds)
           OR NEW.deadline <= clock_timestamp() THEN
            RAISE EXCEPTION 'Invalid payment quote or policy';
        END IF;
    ELSIF TG_TABLE_NAME='amount_reservations' THEN
        SELECT * INTO a FROM payment_attempts WHERE id=NEW.attempt_id FOR UPDATE;
        IF NEW.status!='held' OR a.status NOT IN ('awaiting_evidence','evidence_submitted') THEN
            RAISE EXCEPTION 'Reservation requires an open attempt';
        END IF;
    ELSIF TG_TABLE_NAME IN ('late_payment_claims','payment_receipts') THEN
        SELECT * INTO a FROM payment_attempts WHERE id=NEW.attempt_id FOR UPDATE;
        SELECT * INTO o FROM service_orders WHERE id=a.order_id;
        IF TG_TABLE_NAME='late_payment_claims' THEN
            IF a.status IS DISTINCT FROM 'expired' OR NEW.claimant_user_id!=o.purchaser_user_id
        THEN
                RAISE EXCEPTION 'Late claim requires owned expired context';
            END IF;
        ELSE
            SELECT * INTO p FROM payment_policy_versions WHERE id=a.policy_version_id;
            SELECT * INTO f FROM stored_files WHERE id=NEW.file_id FOR SHARE;
            IF NEW.uploader_user_id!=o.purchaser_user_id OR f.status IS DISTINCT FROM 'stored'
               OR f.byte_size IS DISTINCT FROM NEW.byte_size
               OR f.checksum_sha256 IS DISTINCT FROM NEW.checksum_sha256
               OR f.content_type IS DISTINCT FROM NEW.content_type
               OR NEW.byte_size > p.receipt_max_bytes
               OR NOT p.receipt_content_types ? NEW.content_type THEN
                RAISE EXCEPTION 'Invalid receipt metadata';
            END IF;
            IF NEW.submission_type='normal' THEN
                IF clock_timestamp()>=a.deadline OR a.status NOT IN
                   ('awaiting_evidence','evidence_submitted') OR o.status!='reserved' THEN
                    RAISE EXCEPTION 'Normal window expired or closed';
                END IF;
            ELSE
                SELECT * INTO c FROM late_payment_claims WHERE id=NEW.late_claim_id;
                IF a.status IS DISTINCT FROM 'expired' OR c.attempt_id IS DISTINCT FROM a.id THEN
                    RAISE EXCEPTION 'Late evidence requires original expired claim';
                END IF;
            END IF;
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE OR REPLACE FUNCTION coherent_payment_reservation() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE a payment_attempts; held boolean;
BEGIN
    IF TG_TABLE_NAME='payment_attempts' THEN
        SELECT * INTO a FROM payment_attempts WHERE id=NEW.id;
    ELSE
        SELECT * INTO a FROM payment_attempts WHERE id=NEW.attempt_id;
    END IF;
    SELECT status='held' INTO held FROM amount_reservations WHERE attempt_id=a.id;
    IF held IS NULL OR held IS DISTINCT FROM
        (a.status IN ('awaiting_evidence','evidence_submitted')) THEN
        RAISE EXCEPTION 'Attempt must retain a coherent reservation';
    END IF;
    RETURN NULL;
END $$;
"""

EXTENDED_GUARDS = """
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
CREATE OR REPLACE FUNCTION protect_wallet_hold() RETURNS trigger LANGUAGE plpgsql AS $$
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
           OLD.status != 'active' OR NOT ((NEW.status='released' AND order_status IN
        ('cancelled','invalidated')) OR (NEW.status='consumed' AND order_status='paid')) THEN
            RAISE EXCEPTION 'Only unpaid cancellation can release a hold; settlement is deferred';
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE OR REPLACE FUNCTION check_order_funding() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE oid uuid; ord service_orders; funding order_funding; cash numeric; promo numeric;
BEGIN
    IF TG_TABLE_NAME='service_orders' THEN oid:=NEW.id; ELSE oid:=NEW.order_id; END IF;
    SELECT * INTO ord FROM service_orders WHERE id=oid;
    SELECT * INTO funding FROM order_funding WHERE order_id=oid;
    IF funding.order_id IS NULL THEN
        IF ord.status IN ('reserved','paid') OR EXISTS (SELECT 1 FROM wallet_holds WHERE
        order_id=oid) THEN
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
           status != CASE WHEN ord.status='reserved' THEN 'active' WHEN ord.status='paid' THEN
        'consumed' ELSE 'released' END) THEN
        RAISE EXCEPTION 'Funding and hold amounts/lifecycle must agree';
    END IF;
    RETURN NULL;
END $$;
CREATE OR REPLACE FUNCTION protect_payment_history() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'Payment history cannot be deleted'; END IF;
    IF TG_TABLE_NAME IN ('payment_receipts','late_payment_claims') THEN
        RAISE EXCEPTION 'Payment evidence is immutable';
    ELSIF TG_TABLE_NAME = 'payment_policy_versions' THEN
        IF (to_jsonb(NEW)-'is_current') IS DISTINCT FROM (to_jsonb(OLD)-'is_current')
           OR NOT OLD.is_current OR NEW.is_current THEN
            RAISE EXCEPTION 'Policy versions are immutable';
        END IF;
    ELSIF TG_TABLE_NAME = 'bank_destinations' THEN
        IF (to_jsonb(NEW)-ARRAY['is_active','payment_eligible','priority','updated_at'])
            IS DISTINCT FROM
           (to_jsonb(OLD)-ARRAY['is_active','payment_eligible','priority','updated_at']) THEN
            RAISE EXCEPTION 'Receiving address identity is immutable';
        END IF;
    ELSIF TG_TABLE_NAME = 'payment_attempts' THEN
        IF (to_jsonb(NEW)-ARRAY['status','closed_at','evidence_submitted_at']) IS DISTINCT FROM
           (to_jsonb(OLD)-ARRAY['status','closed_at','evidence_submitted_at'])
           OR OLD.status IN ('accepted','cancelled') OR (OLD.status='expired' AND NEW.status !=
        'accepted')
           OR NEW.status NOT IN ('evidence_submitted','expired','cancelled','accepted')
           OR (OLD.evidence_submitted_at IS NOT NULL AND
               NEW.evidence_submitted_at IS DISTINCT FROM OLD.evidence_submitted_at)
           OR (NEW.status='evidence_submitted' AND
               (NEW.evidence_submitted_at IS NULL OR clock_timestamp() >= NEW.deadline))
           OR (NEW.status='expired' AND clock_timestamp() < NEW.deadline) THEN
            RAISE EXCEPTION 'Invalid payment attempt transition';
        END IF;
    ELSIF TG_TABLE_NAME = 'amount_reservations' THEN
        IF (to_jsonb(NEW)-ARRAY['status','released_at']) IS DISTINCT FROM
           (to_jsonb(OLD)-ARRAY['status','released_at'])
           OR OLD.status != 'held' OR NEW.status != 'released'
           OR EXISTS (SELECT 1 FROM payment_attempts WHERE id=NEW.attempt_id
                      AND status IN ('awaiting_evidence','evidence_submitted')) THEN
            RAISE EXCEPTION 'Reservation can only release with attempt closure';
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE OR REPLACE FUNCTION validate_payment_insert() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE a payment_attempts; p payment_policy_versions; o service_orders; d bank_destinations;
        f stored_files; c late_payment_claims; b banks;
BEGIN
    IF TG_TABLE_NAME='payment_attempts' THEN
        SELECT * INTO o FROM service_orders WHERE id=NEW.order_id FOR UPDATE;
        SELECT * INTO p FROM payment_policy_versions WHERE id=NEW.policy_version_id;
        SELECT * INTO d FROM bank_destinations WHERE id=NEW.destination_id FOR SHARE;
        SELECT * INTO b FROM banks WHERE id=d.bank_id FOR SHARE;
        IF o.status IS DISTINCT FROM 'reserved' OR NOT d.is_active OR NOT d.payment_eligible
           OR NOT b.is_active OR NOT p.is_current OR NEW.status != 'awaiting_evidence'
           OR NEW.closed_at IS NOT NULL OR NEW.evidence_submitted_at IS NOT NULL
           OR NEW.bank_name IS DISTINCT FROM b.name
           OR NEW.bank_icon_asset_id IS DISTINCT FROM b.icon_asset_id
           OR NEW.destination_kind IS DISTINCT FROM d.kind
           OR NEW.base_remainder_rial IS DISTINCT FROM
              (SELECT bank_base_remainder_rial FROM order_funding WHERE order_id=NEW.order_id)
           OR NEW.uplift_rial < p.initial_uplift_rial OR NEW.uplift_rial > p.max_uplift_rial
           OR (NEW.uplift_rial-p.initial_uplift_rial) % p.step_rial != 0
           OR NEW.deadline IS DISTINCT FROM NEW.created_at + make_interval(secs=>p.window_seconds)
           OR NEW.deadline <= clock_timestamp() THEN
            RAISE EXCEPTION 'Invalid payment quote or policy';
        END IF;
    ELSIF TG_TABLE_NAME='amount_reservations' THEN
        SELECT * INTO a FROM payment_attempts WHERE id=NEW.attempt_id FOR UPDATE;
        IF NEW.status!='held' OR a.status NOT IN ('awaiting_evidence','evidence_submitted') THEN
            RAISE EXCEPTION 'Reservation requires an open attempt';
        END IF;
    ELSIF TG_TABLE_NAME IN ('late_payment_claims','payment_receipts') THEN
        SELECT * INTO a FROM payment_attempts WHERE id=NEW.attempt_id FOR UPDATE;
        SELECT * INTO o FROM service_orders WHERE id=a.order_id;
        IF TG_TABLE_NAME='late_payment_claims' THEN
            IF a.status IS DISTINCT FROM 'expired' OR NEW.claimant_user_id!=o.purchaser_user_id
        OR clock_timestamp() >= a.deadline + make_interval(secs=>(SELECT late_window_seconds
        FROM payment_policy_versions WHERE id=a.policy_version_id)) THEN
                RAISE EXCEPTION 'Late claim requires owned expired context';
            END IF;
        ELSE
            SELECT * INTO p FROM payment_policy_versions WHERE id=a.policy_version_id;
            SELECT * INTO f FROM stored_files WHERE id=NEW.file_id FOR SHARE;
            IF NEW.uploader_user_id!=o.purchaser_user_id OR f.status IS DISTINCT FROM 'stored'
               OR f.byte_size IS DISTINCT FROM NEW.byte_size
               OR f.checksum_sha256 IS DISTINCT FROM NEW.checksum_sha256
               OR f.content_type IS DISTINCT FROM NEW.content_type
               OR NEW.byte_size > p.receipt_max_bytes
               OR NOT p.receipt_content_types ? NEW.content_type THEN
                RAISE EXCEPTION 'Invalid receipt metadata';
            END IF;
            IF NEW.submission_type='normal' THEN
                IF clock_timestamp()>=a.deadline OR a.status NOT IN
                   ('awaiting_evidence','evidence_submitted') OR o.status!='reserved' THEN
                    RAISE EXCEPTION 'Normal window expired or closed';
                END IF;
            ELSE
                SELECT * INTO c FROM late_payment_claims WHERE id=NEW.late_claim_id;
                IF a.status IS DISTINCT FROM 'expired' OR c.attempt_id IS DISTINCT FROM a.id OR
        clock_timestamp() >= a.deadline + make_interval(secs=>p.late_window_seconds) OR EXISTS
        (SELECT 1 FROM payment_reviews WHERE attempt_id=a.id AND decision IS NOT NULL) THEN
                    RAISE EXCEPTION 'Late evidence requires original expired claim';
                END IF;
            END IF;
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE OR REPLACE FUNCTION coherent_payment_reservation() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE a payment_attempts; held boolean;
BEGIN
    IF TG_TABLE_NAME='payment_attempts' THEN
        SELECT * INTO a FROM payment_attempts WHERE id=NEW.id;
    ELSE
        SELECT * INTO a FROM payment_attempts WHERE id=NEW.attempt_id;
    END IF;
    SELECT status='held' INTO held FROM amount_reservations WHERE attempt_id=a.id;
    IF held IS NULL OR held IS DISTINCT FROM
        (a.status IN ('awaiting_evidence','evidence_submitted')) THEN
        RAISE EXCEPTION 'Attempt must retain a coherent reservation';
    END IF;
    RETURN NULL;
END $$;
"""

CHECKS = [
    (
        "service_orders",
        "ck_order_status",
        "status IN ('pending','reserved','cancelled','invalidated','paid')",
    ),
    (
        "payment_attempts",
        "ck_attempt_status",
        ("status IN ('awaiting_evidence','evidence_submitted','expired','cancelled','accepted')"),
    ),
    (
        "payment_attempts",
        "ck_attempt_closed",
        "(status IN ('expired','cancelled','accepted')) = (closed_at IS NOT NULL)",
    ),
    (
        "payment_policy_versions",
        "ck_policy_limits",
        (
            "window_seconds > 0 AND receipt_max_bytes > 0 AND sms_grace_seconds >= 0 AND late"
            "_window_seconds > 0"
        ),
    ),
    (
        "admin_audit_logs",
        "ck_admin_audit_action",
        (
            "action IN ('owner.initialized', 'admin.created', 'admin.updated', 'admin.roles_c"
            "hanged', 'role.created', 'role.permissions_changed', 'user.updated', 'session.cr"
            "eated', 'session.logged_out', 'session.revoked', 'category.created', 'category.u"
            "pdated', 'product.created', 'product.updated', 'version.published', 'version.sel"
            "ected', 'provider.created', 'provider.updated', 'group.created', 'group.updated'"
            ", 'mapping.created', 'mapping.updated', 'trial_policy.created', 'trial_policy.up"
            "dated', 'trial.issued', 'subscription.disable_requested', 'order.created', 'orde"
            "r.funded', 'order.cancelled', 'order.invalidated', 'bank.saved', 'destination.sa"
            "ved', 'payment_policy.published', 'attempt.created', 'attempt.expired', 'attempt"
            ".cancelled', 'receipt.submitted', 'late_claim.created', 'sms.configured', 'parse"
            "r.configured', 'review.decided', 'parser.suspended')"
        ),
    ),
    (
        "admin_audit_logs",
        "ck_admin_audit_target",
        (
            "target_type IN ('user', 'admin', 'role', 'admin_session', 'category', 'product',"
            " 'product_version', 'provider', 'provider_group', 'provider_mapping', 'trial_pol"
            "icy', 'trial_grant', 'subscription', 'order', 'bank', 'destination', 'payment_po"
            "licy', 'attempt', 'receipt', 'late_claim', 'sms_device', 'sms_policy', 'sms_send"
            "er', 'sms_mapping', 'bank_parser', 'payment_review')"
        ),
    ),
    (
        "admin_audit_logs",
        "ck_audit_actor",
        (
            "(actor_admin_id IS NOT NULL AND actor_user_id IS NULL) OR (actor_admin_id IS NUL"
            "L AND actor_user_id IS NOT NULL AND ((action IN ('order.created','order.funded',"
            "'order.cancelled','order.invalidated') AND target_type = 'order') OR (action IN "
            "('attempt.created','attempt.expired','attempt.cancelled') AND target_type = 'att"
            "empt') OR (action = 'receipt.submitted' AND target_type = 'receipt') OR (action "
            "= 'late_claim.created' AND target_type = 'late_claim'))) OR (actor_admin_id IS N"
            "ULL AND actor_user_id IS NULL AND action = 'parser.suspended' AND target_type = "
            "'bank_parser')"
        ),
    ),
]
PREVIOUS_CHECKS = [
    (
        "service_orders",
        "ck_order_status",
        (
            "CHECK (((status)::text = ANY ((ARRAY['pending'::character varying, 'reserved'::c"
            "haracter varying, 'cancelled'::character varying, 'invalidated'::character varyi"
            "ng])::text[])))"
        ),
    ),
    (
        "payment_attempts",
        "ck_attempt_status",
        (
            "CHECK (((status)::text = ANY ((ARRAY['awaiting_evidence'::character varying, 'ev"
            "idence_submitted'::character varying, 'expired'::character varying, 'cancelled':"
            ":character varying])::text[])))"
        ),
    ),
    (
        "payment_attempts",
        "ck_attempt_closed",
        (
            "CHECK ((((status)::text = ANY ((ARRAY['expired'::character varying, 'cancelled':"
            ":character varying])::text[])) = (closed_at IS NOT NULL)))"
        ),
    ),
    (
        "payment_policy_versions",
        "ck_policy_limits",
        "CHECK (((window_seconds > 0) AND (receipt_max_bytes > 0)))",
    ),
    (
        "admin_audit_logs",
        "ck_admin_audit_action",
        (
            "CHECK (((action)::text = ANY ((ARRAY['owner.initialized'::character varying, 'ad"
            "min.created'::character varying, 'admin.updated'::character varying, 'admin.role"
            "s_changed'::character varying, 'role.created'::character varying, 'role.permissi"
            "ons_changed'::character varying, 'user.updated'::character varying, 'session.cre"
            "ated'::character varying, 'session.logged_out'::character varying, 'session.revo"
            "ked'::character varying, 'category.created'::character varying, 'category.update"
            "d'::character varying, 'product.created'::character varying, 'product.updated'::"
            "character varying, 'version.published'::character varying, 'version.selected'::c"
            "haracter varying, 'provider.created'::character varying, 'provider.updated'::cha"
            "racter varying, 'group.created'::character varying, 'group.updated'::character v"
            "arying, 'mapping.created'::character varying, 'mapping.updated'::character varyi"
            "ng, 'trial_policy.created'::character varying, 'trial_policy.updated'::character"
            " varying, 'trial.issued'::character varying, 'subscription.disable_requested'::c"
            "haracter varying, 'order.created'::character varying, 'order.funded'::character "
            "varying, 'order.cancelled'::character varying, 'order.invalidated'::character va"
            "rying, 'bank.saved'::character varying, 'destination.saved'::character varying, "
            "'payment_policy.published'::character varying, 'attempt.created'::character vary"
            "ing, 'attempt.expired'::character varying, 'attempt.cancelled'::character varyin"
            "g, 'receipt.submitted'::character varying, 'late_claim.created'::character varyi"
            "ng])::text[])))"
        ),
    ),
    (
        "admin_audit_logs",
        "ck_admin_audit_target",
        (
            "CHECK (((target_type)::text = ANY ((ARRAY['user'::character varying, 'admin'::ch"
            "aracter varying, 'role'::character varying, 'admin_session'::character varying, "
            "'category'::character varying, 'product'::character varying, 'product_version'::"
            "character varying, 'provider'::character varying, 'provider_group'::character va"
            "rying, 'provider_mapping'::character varying, 'trial_policy'::character varying,"
            " 'trial_grant'::character varying, 'subscription'::character varying, 'order'::c"
            "haracter varying, 'bank'::character varying, 'destination'::character varying, '"
            "payment_policy'::character varying, 'attempt'::character varying, 'receipt'::cha"
            "racter varying, 'late_claim'::character varying])::text[])))"
        ),
    ),
    (
        "admin_audit_logs",
        "ck_audit_actor",
        (
            "CHECK ((((actor_admin_id IS NOT NULL) AND (actor_user_id IS NULL)) OR ((actor_ad"
            "min_id IS NULL) AND (actor_user_id IS NOT NULL) AND ((((action)::text = ANY ((AR"
            "RAY['order.created'::character varying, 'order.funded'::character varying, 'orde"
            "r.cancelled'::character varying, 'order.invalidated'::character varying])::text["
            "])) AND ((target_type)::text = 'order'::text)) OR (((action)::text = ANY ((ARRAY"
            "['attempt.created'::character varying, 'attempt.expired'::character varying, 'at"
            "tempt.cancelled'::character varying])::text[])) AND ((target_type)::text = 'atte"
            "mpt'::text)) OR (((action)::text = 'receipt.submitted'::text) AND ((target_type)"
            "::text = 'receipt'::text)) OR (((action)::text = 'late_claim.created'::text) AND"
            " ((target_type)::text = 'late_claim'::text))))))"
        ),
    ),
]


def _extend_guards() -> None:
    for table, name, expression in CHECKS:
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {name}")
        op.create_check_constraint(name, table, expression)
    op.execute(EXTENDED_GUARDS)
    op.execute(FINANCIAL_GUARDS)
    for table in (
        "sms_events",
        "review_sms_evidence",
        "sms_evidence_consumptions",
        "accepted_payments",
        "payment_allocations",
        "payment_receipt_consumptions",
        "order_settlements",
    ):
        op.execute(
            f"CREATE TRIGGER immutable_{table} BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation()"
        )
    for table in (
        "sms_evidence_consumptions",
        "accepted_payments",
        "payment_allocations",
        "payment_receipt_consumptions",
        "order_settlements",
        "payment_reviews",
        "service_orders",
        "wallet_holds",
        "payment_attempts",
    ):
        op.execute(
            f"CREATE CONSTRAINT TRIGGER financial_{table} AFTER INSERT OR UPDATE ON {table} "
            "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
            "EXECUTE FUNCTION check_payment_settlement()"
        )
    op.execute(
        "CREATE TRIGGER protect_payment_reviews BEFORE UPDATE OR DELETE ON payment_review"
        "s FOR EACH ROW EXECUTE FUNCTION protect_review_decision()"
    )
    op.execute(
        "CREATE TRIGGER protect_sms_processing BEFORE UPDATE OR DELETE ON sms_processing "
        "FOR EACH ROW EXECUTE FUNCTION protect_sms_interpretation()"
    )
    op.execute(
        "CREATE TRIGGER protect_sms_policy BEFORE UPDATE OR DELETE ON sms_policies FOR EA"
        "CH ROW EXECUTE FUNCTION protect_sms_policy()"
    )
    op.execute(
        "CREATE TRIGGER protect_payment_files BEFORE UPDATE OR DELETE ON stored_files FOR"
        " EACH ROW EXECUTE FUNCTION protect_payment_files()"
    )
    for permission in (
        "payment_review.read",
        "payment_review.accept",
        "payment_review.reject",
        "payment_review.cash_credit",
        "sms.read",
        "sms.manage",
        "parsers.manage",
    ):
        op.execute(
            sa.text(
                "INSERT INTO permissions (key) VALUES (:key) ON CONFLICT DO NOTHING"
            ).bindparams(key=permission)
        )


def _restore_guards() -> None:
    # A financial downgrade cannot truthfully represent accepted history at 0008.
    # Empty/disposable checkpoint round-trips are supported; restore an archived DB otherwise.
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM accepted_payments) OR EXISTS (SELECT 1 FROM"
        " order_settlements) THEN RAISE EXCEPTION 'Refusing downgrade with accepted finan"
        "cial history'; END IF; END $$"
    )
    for table in (
        "sms_evidence_consumptions",
        "accepted_payments",
        "payment_allocations",
        "payment_receipt_consumptions",
        "order_settlements",
        "payment_reviews",
        "service_orders",
        "wallet_holds",
        "payment_attempts",
    ):
        op.execute(f"DROP TRIGGER financial_{table} ON {table}")
    op.execute("DROP TRIGGER protect_payment_files ON stored_files")
    op.execute("DROP FUNCTION check_payment_settlement()")
    op.execute("DROP FUNCTION protect_payment_files()")
    for function, table, trigger in (
        ("protect_review_decision", "payment_reviews", "protect_payment_reviews"),
        ("protect_sms_interpretation", "sms_processing", "protect_sms_processing"),
        ("protect_sms_policy", "sms_policies", "protect_sms_policy"),
    ):
        op.execute(f"DROP TRIGGER {trigger} ON {table}")
        op.execute(f"DROP FUNCTION {function}()")
    op.execute(PREVIOUS_GUARDS)
    for table, name, definition in PREVIOUS_CHECKS:
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {name}")
        op.execute(
            f"ALTER TABLE {table} ADD CONSTRAINT {name} {definition}"
            + (" NOT VALID" if table == "admin_audit_logs" else "")
        )


FINANCIAL_GUARDS = """
CREATE FUNCTION protect_review_decision() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' OR OLD.decision IS NOT NULL OR
       NEW.attempt_id IS DISTINCT FROM OLD.attempt_id OR NEW.id != OLD.id OR
       NEW.created_at != OLD.created_at THEN
        RAISE EXCEPTION 'Review identity and final decision are immutable';
    END IF;
    IF NEW.decision IS NOT NULL AND
       ((NEW.decision='AUTO_ACCEPT' AND NEW.actor_admin_id IS NOT NULL) OR
        (NEW.decision!='AUTO_ACCEPT' AND (NEW.actor_admin_id IS NULL OR
         length(trim(coalesce(NEW.note,'')))=0))) THEN
        RAISE EXCEPTION 'Manual decisions require actor and reason';
    END IF;
    RETURN NEW;
END $$;
CREATE FUNCTION protect_sms_interpretation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' OR
        (to_jsonb(NEW)-ARRAY['destination_id','outcome','reasons','candidate_ids'])
        IS DISTINCT FROM
        (to_jsonb(OLD)-ARRAY['destination_id','outcome','reasons','candidate_ids']) THEN
        RAISE EXCEPTION 'Parser interpretation is immutable';
    END IF;
    RETURN NEW;
END $$;
CREATE FUNCTION protect_sms_policy() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' OR (to_jsonb(NEW)-'is_current') IS DISTINCT FROM
        (to_jsonb(OLD)-'is_current')
       OR NOT OLD.is_current OR NEW.is_current THEN
        RAISE EXCEPTION 'SMS policy version is immutable';
    END IF;
    RETURN NEW;
END $$;
CREATE FUNCTION protect_payment_files() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM sms_events WHERE raw_file_id=OLD.id) OR
       EXISTS (SELECT 1 FROM sms_devices WHERE signing_key_file_id=OLD.id) OR
       EXISTS (SELECT 1 FROM payment_receipts WHERE file_id=OLD.id) THEN
        RAISE EXCEPTION 'Referenced payment evidence cannot be deleted or changed';
    END IF;
    RETURN NEW;
END $$;
CREATE FUNCTION check_payment_settlement() RETURNS trigger LANGUAGE plpgsql AS $$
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
