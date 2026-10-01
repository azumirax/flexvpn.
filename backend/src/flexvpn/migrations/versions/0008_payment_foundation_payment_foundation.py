"""payment_foundation"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0008_payment_foundation"
down_revision = "0007_orders_wallet"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "payment_policy_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("window_seconds", sa.Integer(), nullable=False),
        sa.Column("initial_uplift_rial", sa.BigInteger(), nullable=False),
        sa.Column("step_rial", sa.BigInteger(), nullable=False),
        sa.Column("max_uplift_rial", sa.BigInteger(), nullable=False),
        sa.Column("receipt_max_bytes", sa.BigInteger(), nullable=False),
        sa.Column("receipt_content_types", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("is_current", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "initial_uplift_rial >= 0 AND step_rial > 0 AND max_uplift_rial "
            ">= initial_uplift_rial AND initial_uplift_rial % 10 = 0 AND "
            "step_rial % 10 = 0 AND max_uplift_rial % 10 = 0",
            name="ck_policy_uplift",
        ),
        sa.CheckConstraint("window_seconds > 0 AND receipt_max_bytes > 0", name="ck_policy_limits"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_payment_policy_current",
        "payment_policy_versions",
        ["is_current"],
        unique=True,
        postgresql_where=sa.text("is_current"),
    )
    op.create_table(
        "banks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("icon_asset_id", sa.Uuid(), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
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
        sa.CheckConstraint("key ~ '^[a-z0-9_-]{1,64}$'", name="ck_bank_key"),
        sa.ForeignKeyConstraint(
            ["icon_asset_id"],
            ["stored_files.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("key"),
    )
    op.create_table(
        "bank_destinations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("bank_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("details_file_id", sa.Uuid(), nullable=False),
        sa.Column("transfer_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("payment_eligible", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("priority", sa.Integer(), server_default="0", nullable=False),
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
        sa.CheckConstraint("kind IN ('card','account','iban')", name="ck_destination_kind"),
        sa.CheckConstraint("priority >= 0", name="ck_destination_priority"),
        sa.ForeignKeyConstraint(
            ["bank_id"],
            ["banks.id"],
        ),
        sa.ForeignKeyConstraint(
            ["details_file_id"],
            ["stored_files.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("transfer_fingerprint", name="uq_destination_transfer"),
    )
    op.create_table(
        "payment_attempts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("destination_id", sa.Uuid(), nullable=False),
        sa.Column("policy_version_id", sa.Uuid(), nullable=False),
        sa.Column("bank_name", sa.String(length=200), nullable=False),
        sa.Column("bank_icon_asset_id", sa.Uuid(), nullable=True),
        sa.Column("destination_kind", sa.String(length=16), nullable=False),
        sa.Column("base_remainder_rial", sa.BigInteger(), nullable=False),
        sa.Column("uplift_rial", sa.BigInteger(), nullable=False),
        sa.Column("expected_amount_rial", sa.BigInteger(), nullable=False),
        sa.Column("public_token", sa.String(length=43), nullable=False),
        sa.Column(
            "status", sa.String(length=24), server_default="awaiting_evidence", nullable=False
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deadline", sa.DateTime(timezone=True), nullable=False),
        sa.Column("evidence_submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(status IN ('expired','cancelled')) = (closed_at IS NOT NULL)",
            name="ck_attempt_closed",
        ),
        sa.CheckConstraint("public_token ~ '^[A-Za-z0-9_-]{43}$'", name="ck_attempt_token"),
        sa.CheckConstraint(
            "status IN ('awaiting_evidence','evidence_submitted','expired','cancelled')",
            name="ck_attempt_status",
        ),
        sa.CheckConstraint(
            "base_remainder_rial > 0 AND uplift_rial >= 0 AND "
            "expected_amount_rial::numeric = base_remainder_rial::numeric + "
            "uplift_rial",
            name="ck_attempt_money",
        ),
        sa.CheckConstraint(
            "deadline > created_at AND closed_at >= created_at AND "
            "evidence_submitted_at >= created_at",
            name="ck_attempt_time",
        ),
        sa.ForeignKeyConstraint(
            ["bank_icon_asset_id"],
            ["stored_files.id"],
        ),
        sa.ForeignKeyConstraint(
            ["destination_id"],
            ["bank_destinations.id"],
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["order_funding.order_id"],
        ),
        sa.ForeignKeyConstraint(
            ["policy_version_id"],
            ["payment_policy_versions.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "id", "destination_id", "expected_amount_rial", name="uq_attempt_amount"
        ),
        sa.UniqueConstraint("public_token"),
    )
    op.create_index("ix_attempt_deadline", "payment_attempts", ["deadline"], unique=False)
    op.create_index(
        "uq_attempt_active_order",
        "payment_attempts",
        ["order_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('awaiting_evidence','evidence_submitted')"),
    )
    op.create_table(
        "amount_reservations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("attempt_id", sa.Uuid(), nullable=False),
        sa.Column("destination_id", sa.Uuid(), nullable=False),
        sa.Column("exact_amount_rial", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="held", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(status = 'released') = (released_at IS NOT NULL) AND released_at >= created_at",
            name="ck_reservation_release",
        ),
        sa.CheckConstraint("status IN ('held','released')", name="ck_reservation_status"),
        sa.ForeignKeyConstraint(
            ["attempt_id", "destination_id", "exact_amount_rial"],
            [
                "payment_attempts.id",
                "payment_attempts.destination_id",
                "payment_attempts.expected_amount_rial",
            ],
            name="fk_reservation_amount",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("attempt_id"),
    )
    op.create_index(
        "uq_reservation_held_amount",
        "amount_reservations",
        ["destination_id", "exact_amount_rial"],
        unique=True,
        postgresql_where=sa.text("status = 'held'"),
    )
    op.create_table(
        "late_payment_claims",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("attempt_id", sa.Uuid(), nullable=False),
        sa.Column("claimant_user_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=24), server_default="manual_review", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("status = 'manual_review'", name="ck_late_claim_status"),
        sa.ForeignKeyConstraint(
            ["attempt_id"],
            ["payment_attempts.id"],
        ),
        sa.ForeignKeyConstraint(
            ["claimant_user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("attempt_id"),
    )
    op.create_table(
        "payment_receipts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("attempt_id", sa.Uuid(), nullable=False),
        sa.Column("uploader_user_id", sa.Uuid(), nullable=False),
        sa.Column("file_id", sa.Uuid(), nullable=False),
        sa.Column("submission_type", sa.String(length=16), nullable=False),
        sa.Column("late_claim_id", sa.Uuid(), nullable=True),
        sa.Column("content_type", sa.String(length=200), nullable=False),
        sa.Column("byte_size", sa.BigInteger(), nullable=False),
        sa.Column("checksum_sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(submission_type = 'late') = (late_claim_id IS NOT NULL)", name="ck_receipt_claim"
        ),
        sa.CheckConstraint(
            "byte_size > 0 AND checksum_sha256 ~ '^[0-9a-f]{64}$'", name="ck_receipt_metadata"
        ),
        sa.CheckConstraint("submission_type IN ('normal','late')", name="ck_receipt_type"),
        sa.ForeignKeyConstraint(
            ["attempt_id"],
            ["payment_attempts.id"],
        ),
        sa.ForeignKeyConstraint(
            ["file_id"],
            ["stored_files.id"],
        ),
        sa.ForeignKeyConstraint(
            ["late_claim_id"],
            ["late_payment_claims.id"],
        ),
        sa.ForeignKeyConstraint(
            ["uploader_user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("file_id"),
    )
    _audit_checks(upgrading=True)
    op.create_check_constraint(
        "ck_destination_fingerprint",
        "bank_destinations",
        "transfer_fingerprint ~ '^[0-9a-f]{64}$'",
    )
    op.create_check_constraint(
        "ck_policy_receipt_types",
        "payment_policy_versions",
        "jsonb_typeof(receipt_content_types) = 'array' AND "
        "jsonb_array_length(receipt_content_types) > 0 AND "
        'receipt_content_types <@ \'["image/jpeg","image/png","application/pdf"]\'::jsonb',
    )
    _guards()
    op.execute("INSERT INTO permissions (key) VALUES ('payments.manage') ON CONFLICT DO NOTHING")


def downgrade() -> None:
    _drop_guards()
    _audit_checks(upgrading=False)
    op.drop_table("payment_receipts")
    op.drop_table("late_payment_claims")
    op.drop_index(
        "uq_reservation_held_amount",
        table_name="amount_reservations",
        postgresql_where=sa.text("status = 'held'"),
    )
    op.drop_table("amount_reservations")
    op.drop_index(
        "uq_attempt_active_order",
        table_name="payment_attempts",
        postgresql_where=sa.text("status IN ('awaiting_evidence','evidence_submitted')"),
    )
    op.drop_index("ix_attempt_deadline", table_name="payment_attempts")
    op.drop_table("payment_attempts")
    op.drop_table("bank_destinations")
    op.drop_table("banks")
    op.drop_index(
        "uq_payment_policy_current",
        table_name="payment_policy_versions",
        postgresql_where=sa.text("is_current"),
    )
    op.drop_table("payment_policy_versions")


def _audit_checks(*, upgrading: bool) -> None:
    checks = {
        "ck_admin_audit_target": (
            "target_type IN ('user', 'admin', 'role', 'admin_session', "
            "'category', 'product', 'product_version', 'provider', "
            "'provider_group', 'provider_mapping', 'trial_policy', "
            "'trial_grant', 'subscription', 'order', 'bank', 'destination', "
            "'payment_policy', 'attempt', 'receipt', 'late_claim')"
        ),
        "ck_audit_actor": (
            "(actor_admin_id IS NOT NULL AND actor_user_id IS NULL) OR "
            "(actor_admin_id IS NULL AND actor_user_id IS NOT NULL AND "
            "((action IN "
            "('order.created','order.funded','order.cancelled','order.invalidated') "
            "AND target_type = 'order') OR (action IN ('attempt.created','attempt.expired',"
            "'attempt.cancelled') AND target_type = 'attempt') OR "
            "(action = 'receipt.submitted' AND target_type = 'receipt') OR "
            "(action = 'late_claim.created' AND target_type = 'late_claim')))"
        ),
        "ck_admin_audit_action": (
            "action IN ('owner.initialized', 'admin.created', "
            "'admin.updated', 'admin.roles_changed', 'role.created', "
            "'role.permissions_changed', 'user.updated', 'session.created', "
            "'session.logged_out', 'session.revoked', 'category.created', "
            "'category.updated', 'product.created', 'product.updated', "
            "'version.published', 'version.selected', 'provider.created', "
            "'provider.updated', 'group.created', 'group.updated', "
            "'mapping.created', 'mapping.updated', 'trial_policy.created', "
            "'trial_policy.updated', 'trial.issued', "
            "'subscription.disable_requested', 'order.created', "
            "'order.funded', 'order.cancelled', 'order.invalidated', "
            "'bank.saved', 'destination.saved', 'payment_policy.published', "
            "'attempt.created', 'attempt.expired', 'attempt.cancelled', "
            "'receipt.submitted', 'late_claim.created')"
        ),
    }
    if not upgrading:
        checks["ck_admin_audit_action"] = (
            checks["ck_admin_audit_action"].split(", 'bank.saved'")[0] + ")"
        )
        checks["ck_admin_audit_target"] = checks["ck_admin_audit_target"].split(", 'bank'")[0] + ")"
        checks["ck_audit_actor"] = (
            "(actor_admin_id IS NOT NULL AND actor_user_id IS NULL) OR "
            "(actor_admin_id IS NULL AND actor_user_id IS NOT NULL AND "
            "action IN ('order.created','order.funded','order.cancelled','order.invalidated') "
            "AND target_type = 'order')"
        )
    for name, expression in checks.items():
        op.execute(f"ALTER TABLE admin_audit_logs DROP CONSTRAINT {name}")
        op.execute(
            f"ALTER TABLE admin_audit_logs ADD CONSTRAINT {name} CHECK ({expression})"
            + ("" if upgrading else " NOT VALID")
        )


def _guards() -> None:
    op.execute("""
CREATE FUNCTION protect_payment_history() RETURNS trigger LANGUAGE plpgsql AS $$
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

CREATE FUNCTION validate_payment_insert() RETURNS trigger LANGUAGE plpgsql AS $$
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
            IF a.status IS DISTINCT FROM 'expired' OR NEW.claimant_user_id!=o.purchaser_user_id THEN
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

CREATE FUNCTION coherent_payment_reservation() RETURNS trigger LANGUAGE plpgsql AS $$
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
""")
    for table in (
        "banks",
        "bank_destinations",
        "payment_policy_versions",
        "payment_attempts",
        "amount_reservations",
        "payment_receipts",
        "late_payment_claims",
    ):
        op.execute(
            f"CREATE TRIGGER protect_{table} BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION protect_payment_history()"
        )
    for table in (
        "payment_attempts",
        "amount_reservations",
        "payment_receipts",
        "late_payment_claims",
    ):
        op.execute(
            f"CREATE TRIGGER validate_{table} BEFORE INSERT ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION validate_payment_insert()"
        )
    for table in ("payment_attempts", "amount_reservations"):
        op.execute(
            f"CREATE CONSTRAINT TRIGGER coherent_{table} AFTER INSERT OR UPDATE ON {table} "
            "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
            "EXECUTE FUNCTION coherent_payment_reservation()"
        )


def _drop_guards() -> None:
    for table in ("payment_attempts", "amount_reservations"):
        op.execute(f"DROP TRIGGER coherent_{table} ON {table}")
    for table in (
        "payment_attempts",
        "amount_reservations",
        "payment_receipts",
        "late_payment_claims",
    ):
        op.execute(f"DROP TRIGGER validate_{table} ON {table}")
    for table in (
        "banks",
        "bank_destinations",
        "payment_policy_versions",
        "payment_attempts",
        "amount_reservations",
        "payment_receipts",
        "late_payment_claims",
    ):
        op.execute(f"DROP TRIGGER protect_{table} ON {table}")
    op.execute("DROP FUNCTION coherent_payment_reservation()")
    op.execute("DROP FUNCTION validate_payment_insert()")
    op.execute("DROP FUNCTION protect_payment_history()")
