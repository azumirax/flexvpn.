"""Exact 15-minute amount ownership, uplift ceiling, receipt exclusions, bounded matching.

Owner policy (2026-10-20): an exact amount belongs to one attempt for [created_at, deadline)
only. The reservation invariant changes from "held exactly while the attempt is open" to:
- an open attempt holds its amount until its deadline; after the deadline the amount may be
  released while a timely receipt still waits for its SMS (settlement eligibility is decided
  by bank-time evidence, not by the reservation);
- a closed attempt (paid, cancelled) may keep its amount until its deadline, never after.
Previous code stays compatible: it only releases on closure and holds while open.

Also: insert-only 1,500-toman (15,000-rial) uplift ceiling for new policies and attempts
(history untouched), first-seen times for review reasons, an append-only record of receipts an
admin explicitly excluded from a manual decision, and indexes for time-bounded matching.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0028_payment_ownership"
down_revision = "0027_p5_part3"
branch_labels = None
depends_on = None

CAP_RIAL = 15_000

COHERENT = """
CREATE OR REPLACE FUNCTION coherent_payment_reservation() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE a payment_attempts; held boolean; open boolean;
BEGIN
    IF TG_TABLE_NAME='payment_attempts' THEN
        SELECT * INTO a FROM payment_attempts WHERE id=NEW.id;
    ELSE
        SELECT * INTO a FROM payment_attempts WHERE id=NEW.attempt_id;
    END IF;
    SELECT status='held' INTO held FROM amount_reservations WHERE attempt_id=a.id;
    open := a.status IN ('awaiting_evidence','evidence_submitted');
    IF held IS NULL
       OR (held AND NOT open AND clock_timestamp() >= a.deadline)
       OR (NOT held AND open AND clock_timestamp() < a.deadline) THEN
        RAISE EXCEPTION 'Attempt must retain a coherent reservation';
    END IF;
    RETURN NULL;
END $$;
"""

COHERENT_OLD = """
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

PROTECT = """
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
                      AND status IN ('awaiting_evidence','evidence_submitted')
                      AND clock_timestamp() < deadline) THEN
            RAISE EXCEPTION 'Reservation can only release with attempt closure';
        END IF;
    END IF;
    RETURN NEW;
END $$;
"""

PROTECT_OLD = PROTECT.replace(
    "\n                      AND clock_timestamp() < deadline) THEN", ") THEN"
)

CAP = f"""
CREATE FUNCTION enforce_uplift_cap() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    -- Owner hard ceiling: the matching uplift never exceeds 1,500 toman ({CAP_RIAL} rial).
    -- Insert-only, so historic policies and attempts stay readable and closable.
    IF TG_TABLE_NAME = 'payment_policy_versions' THEN
        IF NEW.max_uplift_rial > {CAP_RIAL} THEN
            RAISE EXCEPTION 'Matching uplift ceiling exceeded' USING ERRCODE = '23514';
        END IF;
    ELSIF NEW.uplift_rial > {CAP_RIAL} THEN
        RAISE EXCEPTION 'Matching uplift ceiling exceeded' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
"""


def upgrade() -> None:
    op.execute(COHERENT)
    op.execute(PROTECT)
    op.execute(CAP)
    for table in ("payment_policy_versions", "payment_attempts"):
        op.execute(
            f"CREATE TRIGGER uplift_cap_{table} BEFORE INSERT ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION enforce_uplift_cap()"
        )
    op.add_column(
        "payment_reviews",
        sa.Column(
            "reason_seen_at",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.create_table(
        "payment_receipt_exclusions",
        sa.Column("review_id", sa.Uuid(), sa.ForeignKey("payment_reviews.id"), primary_key=True),
        sa.Column("receipt_id", sa.Uuid(), sa.ForeignKey("payment_receipts.id"), primary_key=True),
        sa.Column("actor_admin_id", sa.Uuid(), sa.ForeignKey("admins.id"), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "length(trim(reason)) BETWEEN 10 AND 2000", name="ck_receipt_exclusion_reason"
        ),
    )
    op.execute(
        "CREATE TRIGGER immutable_payment_receipt_exclusions BEFORE UPDATE OR DELETE ON "
        "payment_receipt_exclusions FOR EACH ROW EXECUTE FUNCTION flexvpn_reject_audit_mutation()"
    )
    op.create_index(
        "ix_payment_attempt_destination_amount",
        "payment_attempts",
        ["destination_id", "expected_amount_rial", "created_at"],
    )
    op.create_index(
        "ix_payment_attempt_destination_time", "payment_attempts", ["destination_id", "created_at"]
    )
    op.create_index(
        "ix_sms_processing_destination_bank_time", "sms_processing", ["destination_id", "bank_at"]
    )


def downgrade() -> None:
    op.execute(
        """DO $$ BEGIN
        IF EXISTS(SELECT 1 FROM payment_receipt_exclusions) OR EXISTS(
            SELECT 1 FROM amount_reservations r JOIN payment_attempts a ON a.id = r.attempt_id
            WHERE r.status = 'released' AND a.status IN ('awaiting_evidence','evidence_submitted'))
        THEN RAISE EXCEPTION 'Exact-ownership data exists; use forward recovery';
        END IF; END $$"""
    )
    # The previous rule releases a closed attempt's amount at closure: end the remaining holds.
    op.execute(
        """UPDATE amount_reservations r SET status = 'released', released_at = clock_timestamp()
        FROM payment_attempts a WHERE a.id = r.attempt_id AND r.status = 'held'
        AND a.status NOT IN ('awaiting_evidence','evidence_submitted')"""
    )
    op.drop_index("ix_sms_processing_destination_bank_time", table_name="sms_processing")
    op.drop_index("ix_payment_attempt_destination_time", table_name="payment_attempts")
    op.drop_index("ix_payment_attempt_destination_amount", table_name="payment_attempts")
    op.execute("DROP TRIGGER immutable_payment_receipt_exclusions ON payment_receipt_exclusions")
    op.drop_table("payment_receipt_exclusions")
    op.drop_column("payment_reviews", "reason_seen_at")
    for table in ("payment_policy_versions", "payment_attempts"):
        op.execute(f"DROP TRIGGER uplift_cap_{table} ON {table}")
    op.execute("DROP FUNCTION enforce_uplift_cap()")
    op.execute(PROTECT_OLD)
    op.execute(COHERENT_OLD)
